import { useCallback, useMemo } from "react";
import { useQuery } from "@tanstack/react-query";
import { useSearchParams } from "react-router";

import { fallbackContext, type I18nContextValue } from "@/lib/i18n/context";
import { useI18n } from "@/lib/i18n/useI18n";
import { fetchCards, type KnowledgeBaseDetail, type LinkedTo, type RelationKind } from "@/pages/knowledge-base/api";
import { basePath, kindReads } from "@/pages/knowledge-base/labels";

/** Links of every kind, as one step of the condition. */
export const ANY_LINK = "*";

function toQuery(linked: LinkedTo): [string, string][] {
  return [["linked_to", linked.card_id], ...linked.kinds.map((kind): [string, string] => ["link_kind", kind]), ["link_hops", String(linked.hops)]];
}

/** The list of a base with only the cards linked to one card. */
export const linkedPath = (baseId: string, linked: LinkedTo) => `${basePath(baseId)}?${new URLSearchParams(toQuery(linked))}`;

/** The condition as the address of the page keeps it, so that the list can be sent to a colleague. */
export function useLinkedTo(): [LinkedTo | null, (linked: LinkedTo | null) => void] {
  const [params, setParams] = useSearchParams();
  const linked = useMemo(() => {
    const cardId = params.get("linked_to");
    if (!cardId) return null;
    return { card_id: cardId, kinds: params.getAll("link_kind"), hops: params.get("link_hops") === "2" ? 2 : 1 };
  }, [params]);
  const change = useCallback((next: LinkedTo | null) => setParams(next ? toQuery(next) : [], { replace: true }), [setParams]);
  return [linked, change];
}

/** One kind for every step may be named once; here each step has its own. */
export function linkSteps(linked: LinkedTo): string[] {
  return Array.from({ length: linked.hops }, (_, index) => linked.kinds[index] ?? (linked.kinds.length === 1 ? linked.kinds[0] : ANY_LINK));
}

/** Every link that can be followed, as it reads from the card it is followed from. */
export function linkChoices(kinds: readonly RelationKind[], t: I18nContextValue["t"] = fallbackContext.t) {
  return kinds.flatMap((kind) =>
    kind.reverse_name
      ? [
          { value: `${kind.kind}:out`, label: kindReads(kind, false, t) },
          { value: `${kind.kind}:in`, label: kindReads(kind, true, t) },
        ]
      : [{ value: kind.kind, label: kindReads(kind, false, t) }],
  );
}

/** The card the condition starts from, read once for the picker and for the answer that was found with it. */
export const linkedCardQuery = (baseId: string, linked: LinkedTo | null) => ({
  queryKey: ["knowledge", "base", baseId, "linked-to", linked?.card_id],
  queryFn: () => fetchCards(baseId, { linked_to: linked?.card_id ?? "", limit: "1" }),
  enabled: Boolean(linked),
  retry: false,
});

/** The condition in one line: the card, and each link that is followed from it. */
export function useLinkedText(base: KnowledgeBaseDetail | undefined, linked: LinkedTo | null): string {
  const { t } = useI18n();
  const title = useQuery({ ...linkedCardQuery(base?.id ?? "", linked), enabled: Boolean(base && linked) }).data?.linked_to?.title;
  if (!base || !linked) return "";
  const choices = new Map(linkChoices(base.relation_kinds, t).map((choice) => [choice.value, choice.label]));
  const steps = linkSteps(linked).map((step) => choices.get(step) ?? t("react.knowledge.any_link", "Any link"));
  return [`${t("react.knowledge.linked_to_card", "Only cards linked to:")} ${title ?? "…"}`, ...steps].join(" · ");
}

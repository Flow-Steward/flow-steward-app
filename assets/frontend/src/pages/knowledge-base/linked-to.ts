import { useCallback, useMemo } from "react";
import { useSearchParams } from "react-router";

import { fallbackContext, type I18nContextValue } from "@/lib/i18n/context";
import type { LinkedTo, RelationKind } from "@/pages/knowledge-base/api";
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

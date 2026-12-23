import { useCallback, useMemo, useSyncExternalStore } from "react";
import { notifyManager, useQueryClient, type QueryClient } from "@tanstack/react-query";

import type { I18nContextValue } from "@/lib/i18n/context";
import { useI18n } from "@/lib/i18n/useI18n";
import type { CardHistory, CardView, Draft, KnowledgeBaseDetail } from "@/pages/knowledge-base/api";

/** The names the header's path shows on a knowledge page; a missing one is not loaded yet. */
export type KnowledgeNames = {
  base?: string;
  /** The card, draft or type of the page. */
  item?: string;
};

function decoded(segment = ""): string {
  try {
    return decodeURIComponent(segment);
  } catch {
    return segment;
  }
}

/** What the pages of one card loaded: the card itself, its history or both, the newest first. */
function cardData(client: QueryClient, baseId: string, cardId: string): Partial<CardView & CardHistory>[] {
  return client.getQueryCache()
    .findAll({ queryKey: ["knowledge", "base", baseId, "card", cardId] })
    .sort((left, right) => right.state.dataUpdatedAt - left.state.dataUpdatedAt)
    .flatMap((query) => (query.state.data ? [query.state.data as Partial<CardView & CardHistory>] : []));
}

function draftName(draft: Draft, t: I18nContextValue["t"]): string {
  const count = draft.card_count;
  if (count === 1 && !draft.batch && !draft.gone?.length) return draft.cards[0]?.content.title || t("react.knowledge.untitled", "Untitled");
  return count === 1 ? t("react.knowledge.draft_of_one", "Draft with one card") : t("react.knowledge.draft_of", "Draft with {count} cards", { count });
}

function namesOf(client: QueryClient, pathname: string, t: I18nContextValue["t"]): KnowledgeNames {
  const [root, baseSegment, part, itemSegment] = pathname.split("/").filter(Boolean);
  if (root !== "knowledge" || !baseSegment) return {};
  const baseId = decoded(baseSegment);
  const itemId = decoded(itemSegment);
  const key = ["knowledge", "base", baseId];
  const base = client.getQueryData<KnowledgeBaseDetail>(key) ?? client.getQueryData<KnowledgeBaseDetail>([...key, "types"]);
  if (part === "cards" && itemId) {
    const cards = cardData(client, baseId, itemId);
    const current = cards.flatMap((data) => data.revisions ?? []).find((revision) => revision.current);
    return {
      base: base?.name ?? cards.find((data) => data.base_name)?.base_name,
      item: cards.find((data) => data.title)?.title ?? current?.content.title,
    };
  }
  if (part === "drafts" && itemId) {
    const draft = client.getQueryData<{ pages: Draft[] }>([...key, "draft", itemId])?.pages[0];
    return { base: base?.name ?? draft?.base_name, item: draft ? draftName(draft, t) : undefined };
  }
  return { base: base?.name, item: part === "types" ? base?.types.find((type) => type.id === itemId)?.name : undefined };
}

/** Reads the names from what the open page has loaded. It asks the server nothing itself. */
export function useKnowledgeNames(pathname: string): KnowledgeNames {
  const client = useQueryClient();
  const { t } = useI18n();
  const subscribe = useCallback((changed: () => void) => client.getQueryCache().subscribe(notifyManager.batchCalls(changed)), [client]);
  const names = useSyncExternalStore(subscribe, () => JSON.stringify(namesOf(client, pathname, t)));
  return useMemo(() => JSON.parse(names) as KnowledgeNames, [names]);
}

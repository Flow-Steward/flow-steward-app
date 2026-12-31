import { DsBadge } from "@/components/shared/design-system";
import { useI18n } from "@/lib/i18n/useI18n";
import type { CardListItem, DraftSummary } from "@/pages/knowledge-base/api";
import { stateLabel } from "@/pages/knowledge-base/labels";

const TONES = { draft: "neutral", changed: "orange", published: "green" } as const;

/** Where the card stands, and what keeps it there. */
export function CardStatus({ card, username }: Readonly<{ card: CardListItem; username: string }>) {
  const { t } = useI18n();
  const { draft, state = "published" } = card;
  return (
    <span className="fs-knowledge-badges">
      <DsBadge tone={TONES[state]}>{stateLabel(state, t)}</DsBadge>
      {draft?.incomplete ? <DsBadge tone="danger">{t("react.knowledge.card_incomplete", "Not complete")}</DsBadge> : null}
      {draft?.conflict ? <DsBadge tone="orange">{t("react.knowledge.card_conflict", "Published again since")}</DsBadge> : null}
      {draft && draft.status !== "open" ? <DraftStatus own={draft.author === username} status={draft.status} /> : null}
    </span>
  );
}

export function DraftStatus({ own, status }: Readonly<{ own: boolean; status: DraftSummary["status"] }>) {
  const { t } = useI18n();
  if (status === "submitted") return <DsBadge>{t("react.knowledge.status_submitted", "Waiting for review")}</DsBadge>;
  if (status === "returned") return <DsBadge tone="orange">{own ? t("react.knowledge.status_returned", "Returned to you") : t("react.knowledge.status_returned_author", "Returned to the author")}</DsBadge>;
  return <DsBadge>{t("react.knowledge.status_open", "Not sent")}</DsBadge>;
}

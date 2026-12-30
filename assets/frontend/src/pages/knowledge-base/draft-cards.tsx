import { useState, type ReactNode } from "react";
import { useMutation } from "@tanstack/react-query";

import { ConfirmActionDialog } from "@/components/shared/confirm-action-dialog";
import { BulkActionBar, DsAlert, DsTable, type DsBulkAction, type DsTableColumn } from "@/components/shared/design-system";
import { useI18n } from "@/lib/i18n/useI18n";
import { formatCalendarDay } from "@/lib/time/calendar-days";
import { publishDraft, removeDraftCards, type Draft, type DraftCard } from "@/pages/knowledge-base/api";
import { draftErrorText } from "@/pages/knowledge-base/labels";
import { ServerPagination } from "@/pages/knowledge-base/server-pagination";
import type { useServerPage } from "@/pages/knowledge-base/use-server-page";

/** What is asked, about the version of the draft that was on the page at that moment. */
type Asked = { what: "publish" | "remove"; cards: string[]; revision: number };

/** The cards of a draft with the actions for the selected ones. The selection is kept across
 * pages and belongs to the page, so that a look at one card does not lose it. */
export function DraftCards({ at, busy, columns, draft, header, onChanged, onFailed, onFinished, onSelect, publishable, selected }: Readonly<{
  at: ReturnType<typeof useServerPage>;
  busy: boolean;
  columns: DsTableColumn<DraftCard>[];
  draft: Draft;
  header: ReactNode;
  onChanged: () => unknown;
  onFailed: (error: unknown) => unknown;
  /** Nothing is left of the draft. */
  onFinished: () => void;
  onSelect: (cards: ReadonlySet<string>) => void;
  publishable: boolean;
  selected: ReadonlySet<string>;
}>) {
  const { t } = useI18n();
  const [asked, setAsked] = useState<Asked | null>(null);
  const older = draft.batch?.older_cards ?? 0;
  const decide = useMutation({
    mutationFn: async ({ what, cards, revision }: Asked) => {
      if (what === "remove") return (await removeDraftCards(draft.base_id, draft.id, revision, cards)).status === "discarded";
      await publishDraft(draft.base_id, draft.id, revision, older > 0, cards);
      return cards.length === draft.card_count;
    },
    onSuccess: async (finished) => {
      if (finished) {
        onFinished();
        return;
      }
      await onChanged();
      setAsked(null);
    },
    onError: onFailed,
  });
  const actions: DsBulkAction[] = [
    ...(publishable ? [{ id: "publish", label: t("react.knowledge.bulk_publish", "Publish selected") }] : []),
    ...(draft.can_remove_cards ? [{ id: "remove", label: t("react.knowledge.bulk_remove", "Remove from the draft"), variant: "danger" as const }] : []),
  ];
  const count = asked?.cards.length ?? 0;
  const all = count === draft.card_count;
  const dialog = {
    error: decide.isError ? draftErrorText(decide.error, t) : "",
    eyebrow: draft.base_name,
    onCancel: () => {
      setAsked(null);
      decide.reset();
    },
    onConfirm: () => asked && decide.mutate(asked),
    pending: decide.isPending,
  };
  return (
    <article className="fs-card fs-table-card fs-knowledge-table fs-knowledge-data">
      {header}
      <DsTable
        ariaLabel={t("react.knowledge.cards", "Cards")}
        busy={busy}
        columns={columns}
        onSelectionChange={onSelect}
        rowKey={(row) => row.card_id}
        rows={draft.cards}
        selectable={actions.length > 0}
        selectedKeys={selected}
        selectionLabel={(row) => t("react.knowledge.select", "Select {name}", { name: row.content.title || t("react.knowledge.untitled", "Untitled") })}
      />
      <ServerPagination at={at} total={draft.card_count} />
      <BulkActionBar
        actions={actions}
        busy={busy || asked !== null}
        count={selected.size}
        onAction={(id) => setAsked({ what: id === "publish" ? "publish" : "remove", cards: [...selected], revision: draft.revision })}
        onClear={() => onSelect(new Set())}
      />
      <ConfirmActionDialog
        {...dialog}
        confirmLabel={t("react.knowledge.publish", "Publish")}
        confirmTone="primary"
        consequence={all
          ? t("react.knowledge.publish_cards_consequence", "Everyone who can read this knowledge base will see them at once.")
          : t("react.knowledge.publish_part_consequence", "Everyone who can read this knowledge base will see them at once. The other cards stay in the draft.")}
        irreversible={false}
        open={asked?.what === "publish"}
        pendingLabel={t("react.knowledge.publishing", "Publishing…")}
        title={t("react.knowledge.publish_cards_question", "Publish selected cards ({count})?", { count })}
      >
        {older ? (
          <DsAlert title={t("react.knowledge.publish_older_question", "Is the older file right?")} tone="warning">
            {t("react.knowledge.publish_older_consequence", "The file is from {date}. Cards that were changed after that: {count}. They get the values of the file.", { date: formatCalendarDay(draft.batch?.exported_on ?? ""), count: older })}
          </DsAlert>
        ) : null}
      </ConfirmActionDialog>
      <ConfirmActionDialog
        {...dialog}
        confirmLabel={t("react.knowledge.bulk_remove", "Remove from the draft")}
        consequence={t("react.knowledge.remove_cards_consequence", "What is written in them here is lost, and so are the links to them in this draft. Published cards do not change.")}
        open={asked?.what === "remove"}
        pendingLabel={t("react.knowledge.removing", "Removing…")}
        title={t("react.knowledge.remove_cards_question", "Remove selected cards from the draft ({count})?", { count })}
      />
    </article>
  );
}

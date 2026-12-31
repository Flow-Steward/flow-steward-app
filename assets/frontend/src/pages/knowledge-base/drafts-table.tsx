import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";

import { ConfirmActionDialog } from "@/components/shared/confirm-action-dialog";
import { BulkActionBar, DsAlert, DsTable, type DsBulkAction, type DsTableColumn } from "@/components/shared/design-system";
import { useI18n } from "@/lib/i18n/useI18n";
import { useUserTimezone } from "@/lib/time/user-timezone";
import { discardDraft, publishDraft, type DraftSummary } from "@/pages/knowledge-base/api";
import { draftTitle, errorText } from "@/pages/knowledge-base/labels";
import { useTableRows } from "@/pages/knowledge-base/table-rows";

/** The drafts as they were listed when the question was asked: a version saved since is neither
 * published nor discarded unseen, also when the list was loaded again behind the question. */
type Asked = { what: "publish" | "discard"; drafts: DraftSummary[] };
type Failure = { id: string; title: string; reason: string };

/** Drafts with the actions for the selected ones. */
export function DraftsTable({ className = "", columns, criteria, drafts, publishable, title }: Readonly<{
  className?: string;
  columns: DsTableColumn<DraftSummary>[];
  criteria: unknown;
  drafts: DraftSummary[];
  publishable: boolean;
  title: string;
}>) {
  const { t } = useI18n();
  const timezone = useUserTimezone();
  const queryClient = useQueryClient();
  const paged = useTableRows(drafts, criteria);
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set());
  const [asked, setAsked] = useState<Asked | null>(null);
  const chosen = drafts.filter((draft) => selected.has(draft.id));
  const decide = useMutation({
    mutationFn: async ({ what, drafts: listed }: Asked) => {
      const send = what === "publish" ? publishDraft : discardDraft;
      const failed: Failure[] = [];
      for (const draft of listed) {
        try {
          await send(draft.base_id, draft.id, draft.revision);
        } catch (error) {
          failed.push({ id: draft.id, title: draftTitle(draft, t, timezone), reason: errorText(error, t) });
        }
      }
      return { what, failed };
    },
    onSuccess: async ({ failed }) => {
      setAsked(null);
      setSelected(new Set(failed.map((failure) => failure.id)));
      await queryClient.invalidateQueries({ queryKey: ["knowledge"] });
    },
  });
  const listed = asked?.drafts ?? [];
  const count = listed.length;
  const unpublished = listed.reduce((sum, draft) => sum + (draft.gone_count ?? 0), 0);
  const actions: DsBulkAction[] = [
    ...(publishable ? [{ id: "publish", label: t("react.knowledge.bulk_publish", "Publish selected") }] : []),
    { id: "discard", label: t("react.knowledge.bulk_discard", "Discard selected"), variant: "danger" },
  ];
  const dialog = {
    eyebrow: t("react.knowledge.title", "Knowledge Base"),
    objects: listed.map((draft) => draftTitle(draft, t, timezone)),
    onCancel: () => setAsked(null),
    onConfirm: () => asked && decide.mutate(asked),
    pending: decide.isPending,
  };
  return (
    <article className={`fs-card fs-table-card fs-knowledge-table fs-knowledge-data ${className}`.trim()}>
      <header className="fs-card-header"><h2 className="fs-card-title">{title}</h2></header>
      {decide.data?.failed.length ? (
        <DsAlert
          title={decide.data.what === "publish" ? t("react.knowledge.some_not_published", "Some drafts were not published") : t("react.knowledge.some_not_discarded", "Some drafts were not discarded")}
          tone="warning"
        >
          <ul>{decide.data.failed.map((failure) => <li key={failure.id}>{failure.title}: {failure.reason}</li>)}</ul>
        </DsAlert>
      ) : null}
      <DsTable
        ariaLabel={title}
        columns={columns}
        onSelectionChange={setSelected}
        rowKey={(draft) => draft.id}
        rows={paged.items}
        selectable
        selectedKeys={selected}
        selectionLabel={(draft) => t("react.knowledge.select", "Select {name}", { name: draftTitle(draft, t, timezone) })}
      />
      {paged.footerWhenLong}
      <BulkActionBar
        actions={actions}
        busy={asked !== null}
        count={chosen.length}
        onAction={(id) => setAsked({ what: id === "publish" ? "publish" : "discard", drafts: chosen })}
        onClear={() => setSelected(new Set())}
      />
      <ConfirmActionDialog
        {...dialog}
        confirmLabel={t("react.knowledge.publish", "Publish")}
        confirmTone="primary"
        consequence={t("react.knowledge.publish_selected_consequence", "Everyone who can read these knowledge bases will see the new text at once.")}
        irreversible={false}
        open={asked?.what === "publish"}
        pendingLabel={t("react.knowledge.publishing", "Publishing…")}
        title={t("react.knowledge.publish_selected_question", "Publish {count} drafts?", { count })}
      >
        {unpublished ? (
          <DsAlert title={t("react.knowledge.publish_selected_unpublishes", "Cards that this unpublishes: {count}", { count: unpublished })} tone="warning">
            {t("react.knowledge.publish_selected_unpublishes_detail", "Their records are gone from the source. If the source was only incomplete, do not publish. Open a draft to see which cards these are.")}
          </DsAlert>
        ) : null}
      </ConfirmActionDialog>
      <ConfirmActionDialog
        {...dialog}
        confirmLabel={t("react.knowledge.bulk_discard", "Discard selected")}
        consequence={t("react.knowledge.discard_selected_consequence", "What is written in these drafts is lost. Published cards do not change.")}
        open={asked?.what === "discard"}
        pendingLabel={t("react.knowledge.discarding", "Discarding…")}
        title={t("react.knowledge.discard_selected_question", "Discard selected drafts ({count})?", { count })}
      />
    </article>
  );
}

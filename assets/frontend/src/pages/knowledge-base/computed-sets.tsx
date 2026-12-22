import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router";

import { ConfirmActionDialog } from "@/components/shared/confirm-action-dialog";
import { DsAlert, DsTable, type DsTableColumn } from "@/components/shared/design-system";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n/useI18n";
import type { I18nContextValue } from "@/lib/i18n/context";
import { formatUserDateTime, useUserTimezone } from "@/lib/time/user-timezone";
import { confirmComputedSet, deleteComputedSet, type ComputedSet } from "@/pages/knowledge-base/api";
import { errorText, relationLabel } from "@/pages/knowledge-base/labels";

const between = (set: ComputedSet) => (set.base_name === set.to_base_name ? set.base_name : `${set.base_name} → ${set.to_base_name}`);

function leftOut(set: ComputedSet, t: I18nContextValue["t"]) {
  const { unknown, wrong_type: wrongType, weaker } = set.counts;
  return [
    unknown ? t("react.knowledge.counted_unknown", "unknown cards: {count}", { count: unknown }) : "",
    wrongType ? t("react.knowledge.counted_wrong_type", "cards of another type: {count}", { count: wrongType }) : "",
    weaker ? t("react.knowledge.counted_weaker", "weaker links: {count}", { count: weaker }) : "",
  ].filter(Boolean).join(", ");
}

/** Links that were counted from data, for an administrator: those in use, which can be deleted,
 * or those an assistant sent, which wait for a decision. */
export function ComputedSets({ sets, waiting = false }: Readonly<{ sets: ComputedSet[]; waiting?: boolean }>) {
  const { t } = useI18n();
  const timezone = useUserTimezone();
  const queryClient = useQueryClient();
  const [doomed, setDoomed] = useState<ComputedSet | null>(null);
  const settled = async () => {
    setDoomed(null);
    await queryClient.invalidateQueries({ queryKey: ["knowledge"] });
  };
  const confirm = useMutation({ mutationFn: (set: ComputedSet) => confirmComputedSet(set.id), onSettled: settled });
  const remove = useMutation({ mutationFn: (set: ComputedSet) => deleteComputedSet(set.id), onSettled: settled });
  const error = confirm.error ?? remove.error;
  const title = waiting
    ? t("react.knowledge.counted_waiting", "Links an assistant counted ({count})", { count: sets.length })
    : t("react.knowledge.counted_sets", "Links counted from data");
  const columns: DsTableColumn<ComputedSet>[] = [
    { key: "kind", header: t("react.knowledge.relation_kind", "How it is linked"), cell: (set) => relationLabel(set.relation, t) },
    { key: "bases", header: t("react.knowledge.base", "Knowledge base"), cell: between },
    {
      key: "links",
      header: t("react.knowledge.kind_links", "Links"),
      cell: (set) => (
        <span>
          {set.counts.links}
          {leftOut(set, t) ? <span className="fs-knowledge-meta"> · {t("react.knowledge.counted_left_out", "left out: {what}", { what: leftOut(set, t) })}</span> : null}
        </span>
      ),
    },
    ...(waiting
      ? [
          {
            key: "examples",
            header: t("react.knowledge.counted_strongest", "Strongest links"),
            cell: (set: ComputedSet) => (
              <span>
                {set.note ? <p className="fs-knowledge-note">{set.note}</p> : null}
                <ul className="fs-knowledge-names">
                  {(set.links ?? []).map((link) => (
                    <li key={`${link.source}/${link.target}`}>
                      {link.source} → {link.target}
                      <span className="fs-knowledge-meta"> · {t("react.knowledge.counted_cases", "cases: {count}", { count: link.cases })}</span>
                    </li>
                  ))}
                </ul>
              </span>
            ),
          },
        ]
      : []),
    {
      key: "source",
      header: t("react.knowledge.counted_by", "Counted by"),
      cell: (set) => {
        if (!set.workflow_id) return t("react.knowledge.author_assistant", "{name} through an assistant", { name: set.author });
        if (!set.workflow_name) return t("react.knowledge.counted_deleted_workflow", "A deleted workflow");
        return <Link className="fs-link" to={`/registry/workflows/${encodeURIComponent(set.workflow_id)}`}>{set.workflow_name}</Link>;
      },
    },
    { key: "at", header: t("react.knowledge.updated", "Updated"), cell: (set) => formatUserDateTime(set.calculated_at, timezone) },
    {
      key: "actions",
      header: "",
      ariaLabel: t("react.knowledge.actions", "Actions"),
      cell: (set) => (
        <span className="fs-knowledge-actions">
          {waiting ? <Button disabled={confirm.isPending} onClick={() => confirm.mutate(set)} size="sm" type="button">{t("react.knowledge.counted_confirm", "Confirm")}</Button> : null}
          <Button disabled={remove.isPending} onClick={() => setDoomed(set)} size="sm" type="button" variant="secondary">{t("react.knowledge.counted_delete", "Delete")}</Button>
        </span>
      ),
    },
  ];
  return (
    <article className="fs-card fs-table-card fs-knowledge-table">
      <header className="fs-card-header">
        <h2 className="fs-card-title">{title}</h2>
        <p className="fs-card-description">
          {waiting
            ? t("react.knowledge.counted_waiting_detail", "Nobody sees these links until you confirm them.")
            : t("react.knowledge.counted_sets_detail", "Nobody wrote these links: they follow from what was sold, booked or made. Each calculation replaces its previous one.")}
        </p>
      </header>
      {error ? <DsAlert title={errorText(error, t)} tone="danger" /> : null}
      <DsTable ariaLabel={title} columns={columns} rowKey={(set) => set.id} rows={sets} />
      <ConfirmActionDialog
        confirmLabel={t("react.knowledge.counted_delete", "Delete")}
        consequence={
          doomed?.workflow_name
            ? t("react.knowledge.counted_delete_workflow", "The cards stay. The next run of the workflow counts these links again.")
            : t("react.knowledge.counted_delete_detail", "The cards stay, and so do the links people wrote.")
        }
        eyebrow={t("react.knowledge.title", "Company knowledge")}
        objects={doomed ? [`${relationLabel(doomed.relation, t)}: ${between(doomed)}`] : []}
        onCancel={() => setDoomed(null)}
        onConfirm={() => doomed && remove.mutate(doomed)}
        open={Boolean(doomed)}
        pending={remove.isPending}
        pendingLabel={t("react.knowledge.counted_deleting", "Deleting…")}
        title={t("react.knowledge.counted_delete_question", "Delete these links?")}
      />
    </article>
  );
}

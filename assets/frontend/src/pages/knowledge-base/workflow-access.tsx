import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router";

import { DsAlert, DsCheckbox, DsDialog } from "@/components/shared/design-system";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n/useI18n";
import { fetchWorkflowAccess, saveWorkflowAccess, type KnowledgeBaseDetail, type WorkflowUse } from "@/pages/knowledge-base/api";
import { errorText } from "@/pages/knowledge-base/labels";

/** What workflows may do with a base: read it, keep it up to date, both or nothing. */
export function WorkflowAccessDialog({ base, onClose, onSaved }: Readonly<{ base: KnowledgeBaseDetail; onClose: () => void; onSaved: () => void }>) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const [read, setRead] = useState(Boolean(base.workflow_read));
  const [update, setUpdate] = useState(Boolean(base.workflow_update));
  const used = useQuery({ queryKey: ["knowledge", "workflow-access", base.id], queryFn: () => fetchWorkflowAccess(base.id) });
  const save = useMutation({
    mutationFn: () => saveWorkflowAccess(base.id, { read, update }),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["knowledge"] });
      onSaved();
    },
  });
  const workflows = used.data?.workflows ?? [];
  // Those that lose what they use now, so that nobody stops a workflow by accident.
  const stopped = workflows.filter((item) => (item.reads && !read && base.workflow_read) || (item.updates && !update && base.workflow_update));
  const names = (items: WorkflowUse[]) => (
    <ul className="fs-knowledge-rows">
      {items.map((item) => <li key={item.workflow_id}><Link className="fs-link" to={`/registry/workflows/${encodeURIComponent(item.workflow_id)}`}>{item.name}</Link></li>)}
    </ul>
  );
  return (
    <DsDialog
      busy={save.isPending}
      description={t("react.knowledge.workflow_access_detail", "This applies to every workflow. A workflow still uses the base only in the steps where it was chosen.")}
      eyebrow={t("react.knowledge.title", "Company knowledge")}
      footer={
        <>
          <Button disabled={save.isPending} onClick={onClose} type="button" variant="secondary">{t("react.knowledge.cancel", "Cancel")}</Button>
          <Button busy={save.isPending} busyLabel={t("react.knowledge.saving", "Saving…")} onClick={() => save.mutate()} type="button">{t("react.knowledge.save", "Save")}</Button>
        </>
      }
      onClose={onClose}
      open
      title={t("react.knowledge.workflow_access", "Use in workflows")}
    >
      <div className="fs-dialog-form">
        <DsCheckbox checked={read} onChange={setRead}>
          <span><strong>{t("react.knowledge.workflows_read", "Workflows can read it")}</strong>: {t("react.knowledge.workflows_read_detail", "search, open and list the published cards.")}</span>
        </DsCheckbox>
        {base.read_only ? null : <DsCheckbox checked={update} onChange={setUpdate}>
          <span><strong>{t("react.knowledge.workflows_update", "Workflows can update it")}</strong>: {t("react.knowledge.workflows_update_detail", "save drafts and publish cards. A workflow that may only update never sees the text of a card.")}</span>
        </DsCheckbox>}
        {base.audience === "all_employees" ? null : (
          <DsAlert title={t("react.knowledge.workflows_closed", "Only administrators see such runs in full")} tone="neutral">
            <p>{t("react.knowledge.workflows_closed_detail", "Others see the status of a run that uses this base, the outputs its workflow declares and the fields of a review. Emails, models and other systems receive what the workflow sends them.")}</p>
          </DsAlert>
        )}
        {stopped.length ? (
          <DsAlert title={t("react.knowledge.workflows_stop", "These workflows will stop working with this base")} tone="warning">{names(stopped)}</DsAlert>
        ) : null}
        {!stopped.length && workflows.length ? (
          <div className="fs-field">
            <span className="fs-field-label">{t("react.knowledge.workflows_using", "Workflows that use this base")}</span>
            {names(workflows)}
          </div>
        ) : null}
        {save.isError || used.isError ? <DsAlert title={errorText(save.error ?? used.error, t)} tone="danger" /> : null}
      </div>
    </DsDialog>
  );
}

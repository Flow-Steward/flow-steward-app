import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router";

import { DsAlert, DsCheckbox, DsDialog } from "@/components/shared/design-system";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n/useI18n";
import { fetchWorkflowAccess, saveWorkflowAccess, type KnowledgeBaseDetail, type WorkflowUse } from "@/pages/knowledge-base/api";
import { errorText } from "@/pages/knowledge-base/labels";

/** What workflows may do with a base: read it, keep it up to date, both or nothing, and whether only they change its cards. */
export function WorkflowAccessDialog({ base, onClose, onSaved }: Readonly<{ base: KnowledgeBaseDetail; onClose: () => void; onSaved: () => void }>) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const [read, setRead] = useState(Boolean(base.workflow_read));
  const [update, setUpdate] = useState(Boolean(base.workflow_update));
  const [only, setOnly] = useState(Boolean(base.workflow_only));
  const used = useQuery({ queryKey: ["knowledge", "workflow-access", base.id], queryFn: () => fetchWorkflowAccess(base.id) });
  const save = useMutation({
    mutationFn: () => saveWorkflowAccess(base.id, { read, update, only: update && only }),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["knowledge"] });
      onSaved();
    },
  });
  const workflows = used.data?.workflows ?? [];
  // Those that lose what they use now, so that nobody stops a workflow by accident.
  const stopped = workflows.filter((item) => (item.reads && !read && base.workflow_read) || (item.updates && !update && base.workflow_update));
  const people = used.data?.cards_of_people;
  // Only when it is switched on now: later there is nothing of people to bring back.
  const closing = update && only && !base.workflow_only;
  const names = (items: WorkflowUse[]) => (
    <ul className="fs-knowledge-rows">
      {items.map((item) => <li key={item.workflow_id}><Link className="fs-link" to={`/registry/workflows/${encodeURIComponent(item.workflow_id)}`}>{item.name}</Link></li>)}
    </ul>
  );
  return (
    <DsDialog
      busy={save.isPending}
      description={t("react.knowledge.workflow_access_detail", "This applies to every workflow. A workflow still uses the base only in the steps where it was chosen.")}
      eyebrow={t("react.knowledge.title", "Knowledge Base")}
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
        {base.read_only || !update ? null : <DsCheckbox checked={only} onChange={setOnly}>
          <span><strong>{t("react.knowledge.workflows_only", "Only workflows change its cards")}</strong>: {t("react.knowledge.workflows_only_detail", "for data that comes from another system, such as suppliers from a CRM. People and assistants read the cards here and change the data there.")}</span>
        </DsCheckbox>}
        {closing && people && people.corrected + people.withdrawn > 0 ? (
          <DsAlert title={t("react.knowledge.only_brings_back", "The next run brings back what the source says")} tone="warning">
            <p>{t("react.knowledge.only_brings_back_detail", "Cards last changed by people: {corrected}. Cards unpublished by people: {withdrawn}. The workflow writes them again when it reads their records.", { corrected: people.corrected, withdrawn: people.withdrawn })}</p>
          </DsAlert>
        ) : null}
        {closing && people?.own ? (
          <DsAlert title={t("react.knowledge.only_own_cards", "Cards that no workflow fills: {count}", { count: people.own })} tone="warning">
            <p>{t("react.knowledge.only_own_cards_detail", "They stay published, and nobody can correct them here any more. Keep such cards in another knowledge base.")}</p>
          </DsAlert>
        ) : null}
        {closing && used.data && !workflows.some((item) => item.updates) ? (
          <DsAlert title={t("react.knowledge.only_no_workflow", "No workflow updates this knowledge base yet")} tone="warning">
            <p>{t("react.knowledge.only_no_workflow_detail", "Until one does, nobody can add or change its cards.")}</p>
          </DsAlert>
        ) : null}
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

import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";

import { DsAlert, DsCheckbox } from "@/components/shared/design-system";
import { useI18n } from "@/lib/i18n/useI18n";
import { fetchWorkflowAccess, type Audience, type KnowledgeBase, type WorkflowUse } from "@/pages/knowledge-base/api";
import { errorText } from "@/pages/knowledge-base/labels";
import type { useWorkflowAccess } from "@/pages/knowledge-base/use-workflow-access";

/** What workflows may do with a base: read it, keep it up to date, both or nothing, and whether only they change its cards. */
export function WorkflowAccessFields({ audience, base, form }: Readonly<{
  /** Who can read the base after the form is saved. */
  audience: Audience;
  base: KnowledgeBase;
  form: ReturnType<typeof useWorkflowAccess>;
}>) {
  const { t } = useI18n();
  const { access: { read, update, only }, choose } = form;
  const used = useQuery({ queryKey: ["knowledge", "workflow-access", base.id], queryFn: () => fetchWorkflowAccess(base.id) });
  const workflows = used.data?.workflows ?? [];
  // Those that lose what they use now, so that nobody stops a workflow by accident.
  const stopped = workflows.filter((item) => (item.reads && !read && base.workflow_read) || (item.updates && !update && base.workflow_update));
  const people = used.data?.cards_of_people;
  // Only when it is switched on now: later there is nothing of people to bring back.
  const closing = only && !base.workflow_only;
  const names = (items: WorkflowUse[]) => (
    <ul className="fs-knowledge-rows">
      {items.map((item) => <li key={item.workflow_id}><Link className="fs-link" to={`/registry/workflows/${encodeURIComponent(item.workflow_id)}`}>{item.name}</Link></li>)}
    </ul>
  );
  return (
    <fieldset className="fs-field-group">
      <legend>{t("react.knowledge.workflow_access", "Use in workflows")}</legend>
      <div className="fs-dialog-form">
        <div className="fs-field-group-body fs-knowledge-rows">
          <DsCheckbox checked={read} onChange={(value) => choose({ read: value })}>
            <span><strong>{t("react.knowledge.workflows_read", "Workflows can read it")}</strong>: {t("react.knowledge.workflows_read_detail", "search, open and list the published cards.")}</span>
          </DsCheckbox>
          {/* Nobody could change the cards of a base that only workflows change and none may update. */}
          {base.read_only ? null : <DsCheckbox checked={update} onChange={(value) => choose(value ? { update: true } : { update: false, only: false })}>
            <span><strong>{t("react.knowledge.workflows_update", "Workflows can update it")}</strong>: {t("react.knowledge.workflows_update_detail", "save drafts and publish cards. A workflow that may only update never sees the text of a card.")}</span>
          </DsCheckbox>}
          {base.read_only ? null : <DsCheckbox checked={only} onChange={(value) => choose(value ? { update: true, only: true } : { only: false })}>
            <span><strong>{t("react.knowledge.workflows_only", "Only workflows change its cards")}</strong>: {t("react.knowledge.workflows_only_detail", "for data that comes from another system, such as suppliers from a CRM. People and assistants read the cards here and change the data there.")}</span>
          </DsCheckbox>}
        </div>
        <span className="fs-field-helper">{t("react.knowledge.workflow_access_detail", "This applies to every workflow. A workflow still uses the base only in the steps where it was chosen.")}</span>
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
        {audience === "all_employees" || !(read || update) ? null : (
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
        {used.isError ? <DsAlert title={errorText(used.error, t)} tone="danger" /> : null}
      </div>
    </fieldset>
  );
}

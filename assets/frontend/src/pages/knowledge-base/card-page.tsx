import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";

import { CatalogFact } from "@/components/shared/catalog-browse";
import { ConfirmActionDialog } from "@/components/shared/confirm-action-dialog";
import { DsAlert, DsBadge, DsDialog, DsPageHeader, PageContainer, RowActionMenu } from "@/components/shared/design-system";
import { PageLoadingState } from "@/components/shared/page-loading-state";
import { Button } from "@/components/ui/button";
import { useHasCapability } from "@/lib/auth/capabilities";
import { usePermissions } from "@/lib/auth/permissions";
import { useI18n } from "@/lib/i18n/useI18n";
import { formatUserDateTime, useUserTimezone } from "@/lib/time/user-timezone";
import { deleteCard, fetchBase, fetchCard, fetchHistory, publishCards, reportCard, unpublishCard, type CardView, type KnowledgeBaseDetail } from "@/pages/knowledge-base/api";
import { CardFacts, CardText, ManifestFacts } from "@/pages/knowledge-base/card-content";
import { FieldFacts } from "@/pages/knowledge-base/card-fields";
import { TrashCardDialog } from "@/pages/knowledge-base/card-table";
import { toFormValues, toInput } from "@/pages/knowledge-base/card-values";
import { LinkedCards } from "@/pages/knowledge-base/linked-cards";
import { absentLabel, basePath, cardPath, errorCode, errorText, noticeLabel, workflowName } from "@/pages/knowledge-base/labels";
import { standardType } from "@/pages/knowledge-base/standard-model";

import "@/pages/knowledge-base/knowledge-base.css";

const REPORT_FORM = "knowledge-report-form";

function ReportDialog({ card, onClose, onSent }: Readonly<{ card: CardView; onClose: () => void; onSent: () => void }>) {
  const { t } = useI18n();
  const [message, setMessage] = useState("");
  const send = useMutation({ mutationFn: () => reportCard(card.base_id, card.card_id, message), onSuccess: onSent });
  return (
    <DsDialog
      busy={send.isPending}
      description={card.title}
      eyebrow={card.base_name}
      footer={
        <>
          <Button onClick={onClose} type="button" variant="secondary">{t("react.knowledge.cancel", "Cancel")}</Button>
          <Button busy={send.isPending} busyLabel={t("react.knowledge.sending", "Sending…")} disabled={!message.trim()} form={REPORT_FORM} type="submit">{t("react.knowledge.send", "Send")}</Button>
        </>
      }
      onClose={onClose}
      open
      title={t("react.knowledge.report", "Report an error")}
    >
      <form
        className="fs-dialog-form"
        id={REPORT_FORM}
        onSubmit={(event) => {
          event.preventDefault();
          if (message.trim()) send.mutate();
        }}
      >
        <label className="fs-field">
          <span className="fs-field-label">{t("react.knowledge.what_is_wrong", "What is wrong")}</span>
          <textarea className="fs-textarea" maxLength={2000} onChange={(event) => setMessage(event.target.value)} value={message} />
        </label>
        {send.isError ? <DsAlert title={errorText(send.error, t)} tone="danger" /> : null}
      </form>
    </DsDialog>
  );
}

function CardMenu({ card, readOnly, fixed, onUnpublish, onErase }: Readonly<{ card: CardView; readOnly: boolean; fixed: boolean; onUnpublish: () => void; onErase: () => void }>) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const choose = (action: () => void) => () => {
    setOpen(false);
    action();
  };
  return (
    <RowActionMenu label={t("react.knowledge.card_actions", "Actions for this card")} onOpenChange={setOpen} open={open}>
      <div className="fs-row-menu-group">
        <Link role="menuitem" to={`${cardPath(card.base_id, card.card_id)}/history`}>{t("react.knowledge.history", "History")}</Link>
        {readOnly || fixed ? null : <button onClick={choose(onUnpublish)} role="menuitem" type="button">{t("react.knowledge.unpublish", "Unpublish")}</button>}
        {readOnly ? null : <button className="danger" onClick={choose(onErase)} role="menuitem" type="button">{t("react.knowledge.delete", "Delete")}</button>}
      </div>
    </RowActionMenu>
  );
}

/** The described system no longer has this. Its owner decides what happens to the card. */
function AbsentNotice({ card, base, onUnpublish }: Readonly<{ card: CardView; base: KnowledgeBaseDetail; onUnpublish: () => void }>) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const permissions = usePermissions();
  const keep = useMutation({
    mutationFn: async () => {
      const current = (await fetchHistory(card.base_id, card.card_id)).revisions.find((row) => row.current);
      if (!current) return;
      const input = toInput(toFormValues(current.content, base), base, current.content.type_id);
      await publishCards(card.base_id, [{ ...input, card_id: card.card_id, base_revision: current.revision, standard: { ...input.standard, absent: "kept" } }]);
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["knowledge"] }),
  });
  return (
    <DsAlert title={t("react.knowledge.absent_title", "The latest description of the system no longer has this")} tone="warning">
      <p>{t("react.knowledge.absent_detail", "Search and assistants do not use this card until somebody decides. Unpublish it, or keep it if it is still right.")}</p>
      <span className="fs-knowledge-actions">
        {permissions.has("knowledge.publish") && !base.workflow_only ? <Button busy={keep.isPending} busyLabel={t("react.knowledge.saving", "Saving…")} onClick={() => keep.mutate()} type="button" variant="secondary">{t("react.knowledge.keep_card", "Keep the card")}</Button> : null}
        {permissions.has("knowledge.manage") && !base.workflow_only ? <Button onClick={onUnpublish} type="button" variant="secondary">{t("react.knowledge.unpublish", "Unpublish")}</Button> : null}
      </span>
      {keep.isError ? <p className="fs-field-helper error">{errorText(keep.error, t)}</p> : null}
    </DsAlert>
  );
}

/** One published card. A link from an assistant names a revision, and an old one is not
 * silently replaced with the new text. */
export function KnowledgeCardPage() {
  const { t } = useI18n();
  const { baseId = "", cardId = "" } = useParams();
  const [params] = useSearchParams();
  const revision = params.get("revision") ?? "";
  const navigate = useNavigate();
  const timezone = useUserTimezone();
  const queryClient = useQueryClient();
  const permissions = usePermissions();
  const opensWorkflows = useHasCapability("read_registry");
  const [dialog, setDialog] = useState<"report" | "unpublish" | null>(null);
  // The version on the page when the question was asked, not one loaded behind it.
  const [erasing, setErasing] = useState<number | null>(null);
  const [message, setMessage] = useState("");
  const query = useQuery({
    queryKey: ["knowledge", "base", baseId, "card", cardId, revision],
    queryFn: () => fetchCard(baseId, cardId, revision),
    retry: false,
  });
  const typed = Boolean(query.data?.type_id || query.data?.standard);
  const mayEdit = permissions.has("knowledge.draft");
  const base = useQuery({ queryKey: ["knowledge", "base", baseId], queryFn: () => fetchBase(baseId), retry: false });
  const readOnly = Boolean(base.data?.read_only);
  // The data is right in the system it comes from, so it is corrected there.
  const fixed = Boolean(base.data?.workflow_only);
  const leave = async () => {
    await navigate(basePath(baseId));
    await queryClient.invalidateQueries({ queryKey: ["knowledge"] });
  };
  const unpublish = useMutation({ mutationFn: () => unpublishCard(baseId, cardId), onSuccess: leave });
  const erase = useMutation({ mutationFn: (withFiles: boolean) => deleteCard(baseId, cardId, erasing ?? 0, withFiles), onSuccess: leave });
  if (query.isPending || (typed && base.isPending)) return <PageLoadingState label={t("react.knowledge.loading_card", "Opening the card")} />;
  const card = query.data;
  if (!card || card.status === "replaced") {
    const withdrawn = errorCode(query.error) === "knowledge_card_withdrawn";
    const title = card ? t("react.knowledge.replaced", "This version of the card was replaced") : errorText(query.error, t);
    return (
      <PageContainer className="fs-page-sections" width="wide">
        <DsAlert title={title} tone={card || withdrawn ? "warning" : "danger"}>
          {card ? (
            <p>
              {t("react.knowledge.replaced_detail", "The answer you followed was based on an older text. Check the current one.")}{" "}
              <Link className="fs-link" to={cardPath(baseId, cardId)}>{t("react.knowledge.open_current", "Open the current version")}</Link>
            </p>
          ) : (
            <p>
              {withdrawn && permissions.has("knowledge.manage") ? (
                <Link className="fs-link" to={`${cardPath(baseId, cardId)}/history`}>{t("react.knowledge.history", "History")}</Link>
              ) : (
                <Link className="fs-link" to="/knowledge">{t("react.knowledge.back_to_all", "Open Knowledge Base")}</Link>
              )}
            </p>
          )}
        </DsAlert>
      </PageContainer>
    );
  }
  const described = standardType(base.data, card.standard);
  return (
    <PageContainer className="fs-page-sections" width="wide">
      <DsPageHeader
        action={
          <span className="fs-knowledge-actions">
            <Button asChild variant="secondary"><Link to={basePath(baseId)}>{t("react.knowledge.open_base", "Open the knowledge base")}</Link></Button>
            <Button onClick={() => setDialog("report")} type="button" variant="secondary">{t("react.knowledge.report", "Report an error")}</Button>
            {mayEdit && base.data && !readOnly && !fixed ? (
              <Button asChild><Link to={`${cardPath(baseId, cardId)}/edit`}>{t("react.knowledge.edit", "Edit")}</Link></Button>
            ) : null}
            {permissions.has("knowledge.manage") ? <CardMenu card={card} fixed={fixed} readOnly={readOnly} onErase={() => setErasing(card.revision)} onUnpublish={() => setDialog("unpublish")} /> : null}
          </span>
        }
        description={t("react.knowledge.published_on", "Published {date}, version {revision}", { date: formatUserDateTime(card.published_at, timezone), revision: card.revision })}
        eyebrow={card.base_name}
        title={card.title}
      />
      {message ? <DsAlert title={message} tone="success" /> : null}
      {fixed ? (
        <DsAlert
          title={card.updated_by
            ? t("react.knowledge.card_workflow_only", "The workflow “{name}” keeps this card up to date from another system", { name: card.updated_by.name })
            : t("react.knowledge.workflow_only", "The cards come from another system, and only workflows change them")}
        >
          <p>{t("react.knowledge.workflow_only_detail", "Correct the data in that system. The next run of the workflow brings it here.")}</p>
          <p>{base.data?.filled_at ? t("react.knowledge.filled_at", "Last checked by a workflow: {date}", { date: formatUserDateTime(base.data.filled_at, timezone) }) : t("react.knowledge.never_filled", "No workflow has checked it yet.")}</p>
        </DsAlert>
      ) : null}
      {card.notices.length ? (
        <span className="fs-knowledge-badges">{card.notices.map((notice) => <DsBadge key={notice} tone="orange">{noticeLabel(notice, t)}</DsBadge>)}</span>
      ) : null}
      {card.standard?.absent === "marked" && base.data ? <AbsentNotice base={base.data} card={card} onUnpublish={() => setDialog("unpublish")} /> : null}
      <div className="fs-knowledge-layout">
        <div className="fs-page-sections">
          <section className="fs-card"><div className="fs-card-body"><CardText text={card.description} /></div></section>
          {card.standard && described ? (
            <section aria-label={described.name} className="fs-card">
              <div className="fs-card-body">
                <dl className="fs-kv">
                  <FieldFacts type={described} values={card.standard.fields} />
                  {card.standard.manifest ? <ManifestFacts manifest={card.standard.manifest} /> : null}
                </dl>
              </div>
            </section>
          ) : null}
        </div>
        <CardFacts baseId={baseId} content={card}>
          {described ? <CatalogFact term={t("react.knowledge.entity_type", "Type")}>{described.name}</CatalogFact> : null}
          {card.standard?.absent === "kept" ? <CatalogFact term={t("react.knowledge.in_the_system", "In the system")}>{absentLabel("kept", t)}</CatalogFact> : null}
          <FieldFacts type={base.data?.types.find((type) => type.id === card.type_id)} values={card.fields} />
          <CatalogFact term={t("react.knowledge.owner", "Responsible person")}>{card.owner_name || "—"}</CatalogFact>
          {card.updated_by ? (
            <CatalogFact term={t("react.knowledge.updated_by_workflow", "Kept up to date by")}>
              {opensWorkflows ? <Link className="fs-link" to={`/registry/workflows/${encodeURIComponent(card.updated_by.workflow_id)}`}>{card.updated_by.name}</Link> : card.updated_by.name}
            </CatalogFact>
          ) : null}
          <LinkedCards card={card} />
          {card.workflows.map((workflow) => (
            <CatalogFact key={workflow.workflow_id} term={t("react.knowledge.about_workflow", "Workflow it explains")}>
              {workflow.missing || !opensWorkflows ? workflowName(workflow, t) : <Link className="fs-link" to={`/registry/workflows/${encodeURIComponent(workflow.workflow_id)}`}>{workflowName(workflow, t)}</Link>}
            </CatalogFact>
          ))}
        </CardFacts>
      </div>
      {dialog === "report" ? (
        <ReportDialog
          card={card}
          onClose={() => setDialog(null)}
          onSent={() => {
            setDialog(null);
            setMessage(t("react.knowledge.report_sent", "Thank you. An administrator will see your message."));
          }}
        />
      ) : null}
      <ConfirmActionDialog
        confirmLabel={t("react.knowledge.unpublish", "Unpublish")}
        consequence={t("react.knowledge.unpublish_consequence", "The card disappears from search, from lists and from old links at once. You can publish it again later.")}
        error={unpublish.isError ? errorText(unpublish.error, t) : ""}
        eyebrow={card.base_name}
        irreversible={false}
        onCancel={() => setDialog(null)}
        onConfirm={() => unpublish.mutate()}
        open={dialog === "unpublish"}
        pending={unpublish.isPending}
        pendingLabel={t("react.knowledge.saving", "Saving…")}
        title={t("react.knowledge.unpublish_question", "Unpublish “{name}”?", { name: card.title })}
      />
      <TrashCardDialog
        followed={fixed}
        error={erase.isError ? errorText(erase.error, t) : ""}
        onCancel={() => {
          setErasing(null);
          erase.reset();
        }}
        onConfirm={(withFiles) => erase.mutate(withFiles)}
        pending={erase.isPending}
        target={erasing === null ? null : { baseId, cardId }}
        title={erasing === null ? null : card.title}
      />
    </PageContainer>
  );
}

import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, Navigate, useLocation, useNavigate, useParams, useSearchParams } from "react-router";

import { DsAlert, DsBadge, DsDialog, DsPageHeader, PageContainer, type DsTableColumn } from "@/components/shared/design-system";
import { ConfirmActionDialog } from "@/components/shared/confirm-action-dialog";
import { ConfirmDialog } from "@/components/shared/confirm-dialog";
import { PageLoadingState } from "@/components/shared/page-loading-state";
import { Button } from "@/components/ui/button";
import { useAuth } from "@/lib/auth/useAuth";
import { useI18n } from "@/lib/i18n/useI18n";
import { formatCalendarDay } from "@/lib/time/calendar-days";
import { ignoreAsyncResult } from "@/lib/utils/async";
import {
  discardDraft,
  fetchDraft,
  publishDraft,
  returnDraft,
  submitDraft,
  type CardType,
  type Draft,
  type DraftCard,
  type KnowledgeBaseDetail,
} from "@/pages/knowledge-base/api";
import { CardComparison, CardFacts, CardText } from "@/pages/knowledge-base/card-content";
import { CardDecisions, type Asked } from "@/pages/knowledge-base/card-decisions";
import { CardEditor } from "@/pages/knowledge-base/card-editor";
import { DraftCards } from "@/pages/knowledge-base/draft-cards";
import { DraftFile } from "@/pages/knowledge-base/draft-file";
import { GoneCards } from "@/pages/knowledge-base/gone-cards";
import { FieldCell, FieldFacts } from "@/pages/knowledge-base/card-fields";
import { toFormValues } from "@/pages/knowledge-base/card-values";
import { authorName, basePath, draftErrorText, errorCode, errorText, noticeLabel } from "@/pages/knowledge-base/labels";
import { Proposals } from "@/pages/knowledge-base/proposals";
import { useServerPage } from "@/pages/knowledge-base/use-server-page";
import type { NewCardState } from "@/pages/knowledge-base/review";
import { useEditorBase } from "@/pages/knowledge-base/use-editor-base";

import "@/pages/knowledge-base/knowledge-base.css";

/** A key the application made up for a card nobody gave one. */
const MADE_UP_KEY = /^card-[0-9a-f]{12}$/;

const NOTHING: ReadonlySet<string> = new Set();

/** The short values of the cards, a column each, so that they are checked without opening every card. */
function valueColumns(cards: readonly DraftCard[], types: readonly CardType[]): DsTableColumn<DraftCard>[] {
  const type = types.find((item) => item.name === cards[0]?.content.entity_type);
  if (!type || cards.some((row) => row.content.entity_type !== type.name)) return [];
  return type.fields
    .filter((field) => field.column && cards.some((row) => row.content.fields[field.key] !== undefined))
    .map((field) => ({
      key: `f.${field.key}`,
      header: field.label,
      align: field.kind === "number" ? "right" as const : undefined,
      cell: (row) => <FieldCell field={field} value={row.content.fields[field.key]} />,
    }));
}

function CardState({ card }: Readonly<{ card: DraftCard }>) {
  const { t } = useI18n();
  if (card.conflict) return <DsBadge tone="orange">{t("react.knowledge.card_conflict", "Published again since")}</DsBadge>;
  if (card.errors.length) return <DsBadge tone="danger">{t("react.knowledge.card_incomplete", "Not complete")}</DsBadge>;
  if (card.content.standard?.absent === "marked") return <DsBadge tone="orange">{noticeLabel("absent_from_system", t)}</DsBadge>;
  if (card.change === "new") return <DsBadge tone="green">{t("react.knowledge.change_new", "New")}</DsBadge>;
  if (card.change === "changed") return <DsBadge>{t("react.knowledge.change_changed", "Changed")}</DsBadge>;
  return <DsBadge>{t("react.knowledge.change_none", "No changes")}</DsBadge>;
}

function ReturnDialog({ draft, revision, onClose, onFailed, onReturned }: Readonly<{ draft: Draft; revision: number; onClose: () => void; onFailed: (error: unknown) => unknown; onReturned: () => void }>) {
  const { t } = useI18n();
  const [comment, setComment] = useState("");
  const send = useMutation({ mutationFn: () => returnDraft(draft.base_id, draft.id, revision, comment), onSuccess: onReturned, onError: onFailed });
  const label = t("react.knowledge.return_comment", "What should the author change?");
  return (
    <DsDialog
      busy={send.isPending}
      description={t("react.knowledge.return_detail", "The author sees your comment and can send the draft again.")}
      eyebrow={draft.base_name}
      footer={
        <>
          <Button onClick={onClose} type="button" variant="secondary">{t("react.knowledge.cancel", "Cancel")}</Button>
          <Button busy={send.isPending} busyLabel={t("react.knowledge.sending", "Sending…")} disabled={!comment.trim()} onClick={() => send.mutate()} type="button">{t("react.knowledge.return", "Return")}</Button>
        </>
      }
      onClose={onClose}
      open
      title={t("react.knowledge.return_draft", "Return the draft to {name}", { name: draft.author })}
    >
      <label className="fs-field">
        <span className="fs-field-label">{label}</span>
        <textarea className="fs-textarea" maxLength={2000} onChange={(event) => setComment(event.target.value)} value={comment} />
      </label>
      {send.isError ? <DsAlert title={draftErrorText(send.error, t)} tone="danger" /> : null}
    </DsDialog>
  );
}

/** A card of a draft that only workflows change: what it says, and what differs from the published one. */
function FixedCard({ card, base }: Readonly<{ card: DraftCard; base: KnowledgeBaseDetail }>) {
  return (
    <div className="fs-knowledge-layout">
      <section className="fs-card">
        <div className="fs-card-body">
          {card.published ? <CardComparison after={card.content} base={base} before={card.published} /> : <CardText text={card.content.description} />}
        </div>
      </section>
      <CardFacts baseId={base.id} content={card.content}>
        <FieldFacts type={base.types.find((type) => type.id === card.content.type_id)} values={card.content.fields} />
      </CardFacts>
    </div>
  );
}

/** A draft: one card is edited in place, several are checked in a list and published together.
 * Cards that are decided about one by one are in the list of the base, and one opened from there
 * is on this page alone. */
export function KnowledgeDraftPage() {
  const { t } = useI18n();
  const { baseId = "", draftId = "" } = useParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const username = useAuth().session?.user?.username ?? "";
  const editor = useEditorBase(baseId);
  const cameWith = useLocation().state as (NewCardState & { from?: string }) | null;
  const question = cameWith?.question;
  const back = `${basePath(baseId)}${cameWith?.from ?? ""}`;
  const opened = useSearchParams()[0].get("card") ?? "";
  const [deciding, setDeciding] = useState<Asked | null>(null);
  const [editing, setEditing] = useState("");
  const [unsaved, setUnsaved] = useState(false);
  // Chosen in one version of the draft: in a newer one the person looks and chooses again.
  const [chosen, setChosen] = useState<{ cards: ReadonlySet<string>; revision: number }>({ cards: new Set(), revision: 0 });
  const [closing, setClosing] = useState(false);
  // What is asked, about the version on the page at that moment. The page may load a newer one
  // behind the question, and the answer must not be about cards nobody looked at.
  const [asking, setAsking] = useState<{ what: "return" | "discard" | "older"; revision: number } | null>(null);
  const at = useServerPage();
  const query = useQuery({
    queryKey: ["knowledge", "base", baseId, "draft", draftId, opened, at.page, at.perPage],
    queryFn: () => fetchDraft(baseId, draftId, at.page, at.perPage, opened),
    placeholderData: (previous) => (previous?.id === draftId ? previous : undefined),
    retry: false,
    gcTime: 0,
  });
  // The draft is gone, so what is typed in its form no longer keeps the person on the page.
  // The form has to know this before the page changes.
  const [finished, setFinished] = useState(false);
  const leave = () => setFinished(true);
  useEffect(() => {
    if (!finished) return;
    ignoreAsyncResult(Promise.resolve(navigate(back)).then(() => queryClient.invalidateQueries({ queryKey: ["knowledge"] })));
  }, [back, finished, navigate, queryClient]);
  const draft = query.data;
  const revision = draft?.revision ?? 0;
  // One answer publishes every page. When the next page belongs to a newer version, the person
  // starts it from the first one.
  const looked = useRef({ page: at.page, revision: 0 });
  useEffect(() => {
    if (!revision || query.isPlaceholderData) return;
    const before = looked.current;
    looked.current = { page: at.page, revision };
    if (before.revision && before.revision !== revision && before.page !== at.page) at.go({ page: 1 });
  });
  // The question stays with the reason, and the page behind it already shows the new state.
  const showNewer = (error: unknown) => (errorCode(error) === "knowledge_draft_changed" ? query.refetch() : undefined);
  const ask = (what: "return" | "discard" | "older") => setAsking({ what, revision });
  const close = () => {
    setAsking(null);
    discard.reset();
    publish.reset();
  };
  const publish = useMutation({ mutationFn: (olderConfirmed: boolean) => publishDraft(baseId, draftId, olderConfirmed ? (asking?.revision ?? revision) : revision, olderConfirmed), onSuccess: leave, onError: showNewer });
  const submit = useMutation({ mutationFn: () => submitDraft(baseId, draftId, revision), onSuccess: leave, onError: showNewer });
  const discard = useMutation({ mutationFn: () => discardDraft(baseId, draftId, asking?.revision ?? revision), onSuccess: leave, onError: showNewer });
  if (query.isPending || editor.pending) return <PageLoadingState label={t("react.knowledge.loading_draft", "Opening the draft")} />;
  if (!draft || !editor.base) {
    return <PageContainer width="wide"><DsAlert title={errorText(query.error ?? editor.error, t)} tone="danger" /></PageContainer>;
  }
  const { cards } = draft;
  const { batch } = draft;
  const count = draft.card_count;
  const goneCount = draft.gone?.length ?? 0;
  // Its data comes from another system: it is published or thrown away as it is.
  const fixed = Boolean(editor.base.workflow_only);
  const publishable = draft.can_publish && (!fixed || draft.arrived_via === "workflow");
  const single = draft.card_count === 1 && !batch && !goneCount && !fixed;
  const waits = draft.proposals.relation_kinds.length + draft.proposals.types.length > 0 || Boolean(batch?.problems.length);
  const alone = Boolean(opened) && !single;
  const card = single ? cards[0] : cards.find((row) => row.card_id === (opened || editing));
  if (!opened && !finished && editor.base.status === "active" && count > 1 && draft.whole === false && draft.status === "open" && !batch && !waits) {
    return <Navigate replace to={`${basePath(baseId)}?upload=${encodeURIComponent(draftId)}`} />;
  }
  const untitled = t("react.knowledge.untitled", "Untitled");
  const columns: DsTableColumn<DraftCard>[] = [
    {
      key: "title",
      header: t("react.knowledge.card", "Card"),
      cell: (row) => (
        <>
          <button className="fs-link" onClick={() => setEditing(row.card_id)} type="button">{row.content.title || untitled}</button>
          {MADE_UP_KEY.test(row.card_key) ? null : <div className="fs-knowledge-meta">{row.card_key}</div>}
        </>
      ),
    },
    { key: "state", header: t("react.knowledge.status", "Status"), cell: (row) => <CardState card={row} /> },
    ...valueColumns(cards, editor.base.types),
    { key: "text", header: t("react.knowledge.card_text", "Text"), truncate: "28rem", tooltip: (row) => row.content.description, cell: (row) => row.content.description },
  ];
  const decide = (what: Asked["what"]) => card && setDeciding({ what, cards: [{ card_id: card.card_id, title: card.content.title, draft_id: draft.id, draft_revision: draft.revision }] });
  const failure = publish.error ?? submit.error;
  const pack = count === 1 ? t("react.knowledge.draft_of_one", "Draft with one card") : t("react.knowledge.draft_of", "Draft with {count} cards", { count });
  const title = card ? card.content.title || untitled : pack;
  const origins: Record<string, string> = {
    mcp: t("react.knowledge.draft_by_assistant", "Prepared by an assistant for {name}. Check every number before you publish.", { name: draft.author }),
    import: t("react.knowledge.draft_imported", "Imported by {name} from the folder of a system description. It is published as a whole.", { name: draft.author }),
  };
  return (
    <PageContainer className="fs-page-sections" width="wide">
      <DsPageHeader
        action={
          <span className="fs-knowledge-actions">
            <Button asChild variant="secondary"><Link to={basePath(baseId)}>{t("react.knowledge.open_base", "Open the knowledge base")}</Link></Button>
            {alone ? null : <Button onClick={() => ask("discard")} type="button" variant="ghost-danger">{t("react.knowledge.discard", "Discard draft")}</Button>}
            {alone && card && draft.can_remove_cards ? <Button onClick={() => decide("discard")} type="button" variant="ghost-danger">{t("react.knowledge.discard_card", "Discard card")}</Button> : null}
            {alone && card && !draft.whole ? (
              // What is typed and not saved would not be published.
              <Button disabled={unsaved || waits} onClick={() => decide(draft.can_publish ? "publish" : "submit")} type="button">{draft.can_publish ? t("react.knowledge.publish", "Publish") : t("react.knowledge.submit", "Send for review")}</Button>
            ) : null}
            {!alone && publishable && !fixed && draft.status === "submitted" && draft.author !== username && draft.arrived_via !== "workflow" ? (
              <Button onClick={() => ask("return")} type="button" variant="secondary">{t("react.knowledge.return", "Return")}</Button>
            ) : null}
            {!single && !alone && !card && publishable ? (
              <Button busy={publish.isPending} busyLabel={t("react.knowledge.publishing", "Publishing…")} disabled={waits || query.isPlaceholderData || !(draft.card_count || goneCount)} onClick={() => (batch?.older_cards ? ask("older") : publish.mutate(false))} type="button">
                {goneCount || draft.card_count === 1 ? t("react.knowledge.publish", "Publish") : t("react.knowledge.publish_all", "Publish {count} cards", { count: draft.card_count })}
              </Button>
            ) : null}
            {!single && !alone && !card && !fixed && !draft.can_publish ? (
              <Button busy={submit.isPending} busyLabel={t("react.knowledge.sending", "Sending…")} disabled={draft.status === "submitted"} onClick={() => submit.mutate()} type="button">{t("react.knowledge.submit", "Send for review")}</Button>
            ) : null}
          </span>
        }
        description={origins[draft.arrived_via] ?? t("react.knowledge.draft_by", "Draft by {name}", { name: authorName(draft.author, t) })}
        eyebrow={draft.base_name}
        title={title}
      />
      {draft.comment ? <DsAlert title={t("react.knowledge.returned_with", "The administrator returned this draft")} tone="warning">{draft.comment}</DsAlert> : null}
      {failure ? <DsAlert title={draftErrorText(failure, t)} tone="danger" /> : null}
      {fixed ? (
        <DsAlert
          title={draft.arrived_via === "workflow"
            ? t("react.knowledge.draft_fixed", "This comes from another system, so it can be published or discarded, but not corrected here")
            : t("react.knowledge.draft_too_late", "Only workflows change the cards of this knowledge base now, so this draft can only be discarded")}
        />
      ) : null}
      <CardDecisions asked={deciding} baseId={baseId} baseName={draft.base_name} onClose={() => setDeciding(null)} onDone={(_left, failed) => (failed ? undefined : leave())} />
      {alone && !card ? <DsAlert title={t("react.knowledge.card_left_draft", "This card is not in the draft any more")} /> : null}
      {alone ? null : <GoneCards draft={draft} />}
      <Proposals base={editor.base} draft={draft} onDecided={() => query.refetch()} unsaved={unsaved} />
      {card && fixed ? (
        <>
          <div><Button onClick={() => setEditing("")} type="button" variant="ghost">{t("react.knowledge.back_to_draft", "Back to all cards of the draft")}</Button></div>
          <FixedCard base={editor.base} card={card} />
        </>
      ) : null}
      {card && !fixed ? (
        <>
          {alone ? <div><Button asChild variant="ghost"><Link to={back}>{t("react.knowledge.back_to_list", "Back to the list of cards")}</Link></Button></div> : null}
          {single || alone ? null : <div><Button onClick={() => (unsaved ? setClosing(true) : setEditing(""))} type="button" variant="ghost">{t("react.knowledge.back_to_draft", "Back to all cards of the draft")}</Button></div>}
          <CardEditor
            base={editor.base}
            cardId={card.card_id}
            conflict={card.conflict}
            draft={{ id: draft.id, revision: draft.revision }}
            finished={finished}
            initial={toFormValues(card.content, editor.base, card.owner_user_id)}
            key={`${card.card_id}:${draft.revision}`}
            onSaved={async (action) => {
              if (action !== "draft") return;
              if (alone) {
                leave();
                return;
              }
              await query.refetch();
              setEditing("");
            }}
            onUnsaved={setUnsaved}
            partOfDraft={!single}
            people={editor.people}
            published={card.published ? { revision: card.published_revision, content: card.published } : null}
            question={question}
          />
        </>
      ) : null}
      {card || alone ? null : (
        <>
          {batch ? <DraftFile batch={batch} draft={draft} onChanged={() => query.refetch()} types={editor.base.types} /> : null}
          <DraftCards
            at={at}
            busy={query.isPlaceholderData}
            columns={columns}
            draft={draft}
            header={batch ? (
              <header className="fs-card-header">
                <h2 className="fs-card-title">{t("react.knowledge.file_counts", "New: {new}. Changed: {changed}. Without changes: {same}.", { new: draft.counts.new, changed: draft.counts.changed, same: draft.counts.unchanged + batch.unchanged })}</h2>
              </header>
            ) : null}
            onChanged={() => query.refetch()}
            onFailed={showNewer}
            onFinished={leave}
            onSelect={(selected) => setChosen({ cards: selected, revision })}
            publishable={Boolean(draft.can_publish_part) && !waits}
            selected={chosen.revision === revision ? chosen.cards : NOTHING}
          />
        </>
      )}
      <ConfirmActionDialog
        confirmLabel={t("react.knowledge.publish_older", "Publish older data")}
        confirmTone="primary"
        consequence={t("react.knowledge.publish_older_consequence", "The file is from {date}. Cards that were changed after that: {count}. They get the values of the file.", { date: batch ? formatCalendarDay(batch.exported_on) : "", count: batch?.older_cards ?? 0 })}
        error={publish.isError ? draftErrorText(publish.error, t) : ""}
        eyebrow={draft.base_name}
        irreversible={false}
        onCancel={close}
        onConfirm={() => publish.mutate(true)}
        open={asking?.what === "older"}
        pending={publish.isPending}
        pendingLabel={t("react.knowledge.publishing", "Publishing…")}
        title={t("react.knowledge.publish_older_question", "Is the older file right?")}
      />
      <ConfirmDialog
        body={t("react.knowledge.leave_body", "What you changed in this card will be lost.")}
        cancelLabel={t("react.workflows.leave_builder_stay", "Stay")}
        confirmLabel={t("react.workflows.leave_and_discard", "Leave and discard")}
        onCancel={() => setClosing(false)}
        onConfirm={() => {
          setClosing(false);
          setEditing("");
        }}
        open={closing}
        title={t("react.knowledge.leave_title", "Leave without saving?")}
      />
      {asking?.what === "return" ? <ReturnDialog draft={draft} onClose={close} onFailed={showNewer} onReturned={leave} revision={asking.revision} /> : null}
      <ConfirmActionDialog
        confirmLabel={t("react.knowledge.discard", "Discard draft")}
        consequence={t("react.knowledge.discard_consequence", "What is written in this draft is lost. Published cards do not change.")}
        error={discard.isError ? draftErrorText(discard.error, t) : ""}
        eyebrow={draft.base_name}
        onCancel={close}
        onConfirm={() => discard.mutate()}
        open={asking?.what === "discard"}
        pending={discard.isPending}
        pendingLabel={t("react.knowledge.discarding", "Discarding…")}
        title={t("react.knowledge.discard_question", "Discard this draft?")}
      />
    </PageContainer>
  );
}

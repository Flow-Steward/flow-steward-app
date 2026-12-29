import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useLocation, useNavigate, useParams } from "react-router";

import { ConfirmDialog } from "@/components/shared/confirm-dialog";
import { DsAlert, DsPageHeader, PageContainer } from "@/components/shared/design-system";
import { PageLoadingState } from "@/components/shared/page-loading-state";
import { Button } from "@/components/ui/button";
import { usePermissions } from "@/lib/auth/permissions";
import { useI18n } from "@/lib/i18n/useI18n";
import { ignoreAsyncResult } from "@/lib/utils/async";
import { randomKey } from "@/lib/utils/random-key";
import {
  fetchHistory,
  forgetQuestion,
  publishCards,
  saveDraft,
  submitDraft,
  type CardContent,
  type CardInput,
  type DraftRef,
  type KnowledgeBaseDetail,
  type Person,
} from "@/pages/knowledge-base/api";
import { CardComparison } from "@/pages/knowledge-base/card-content";
import { CardForm } from "@/pages/knowledge-base/card-form";
import { EMPTY_CARD, toContent, toFormValues, toInput, type CardFormValues } from "@/pages/knowledge-base/card-values";
import { basePath, cardPath, draftPath, errorCode, errorText, fieldProblems } from "@/pages/knowledge-base/labels";
import type { NewCardState } from "@/pages/knowledge-base/review";
import { useEditorBase } from "@/pages/knowledge-base/use-editor-base";
import { useWorkflowLeaveGuard } from "@/pages/workflows/detail/detail-leave-guard";

import "@/pages/knowledge-base/knowledge-base.css";

type Published = { revision: number; content: CardContent } | null;
type Action = "publish" | "draft" | "submit";

/**
 * Edits one card. "Publish" saves and publishes exactly what is on the screen; whoever may
 * not publish sends it for review instead. A card that is one of several in a draft is only
 * saved: the draft is published as a whole.
 */
export function CardEditor({
  base,
  people,
  initial,
  cardId,
  published,
  conflict = false,
  draft,
  partOfDraft = false,
  question,
  finished = false,
  onSaved,
  onUnsaved,
}: Readonly<{
  base: KnowledgeBaseDetail;
  people: Person[];
  initial: CardFormValues;
  cardId?: string;
  /** What readers see now, for the comparison and to notice someone else's publication. */
  published: Published;
  conflict?: boolean;
  draft?: { id: string; revision: number };
  partOfDraft?: boolean;
  /** The question without an answer that this card answers. */
  question?: NewCardState["question"];
  /** The draft of this form was discarded or sent back, so there is nothing left to save. */
  finished?: boolean;
  /** Tells the page whether the form has text that is not saved. */
  onUnsaved?: (unsaved: boolean) => void;
  /** Runs instead of opening the next page. */
  onSaved?: (action: Action, ids: { draftId?: string; cardId?: string }) => Promise<void> | void;
}>) {
  const { t } = useI18n();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const publisher = usePermissions().has("knowledge.publish");
  const [values, setValues] = useState(initial);
  // What the server keeps for this card now: its draft, or else what is published.
  const savedType = cardId || draft ? initial.type_id : "";
  const [seen, setSeen] = useState<Published>(published);
  const [conflicted, setConflicted] = useState(conflict);
  const [comparing, setComparing] = useState(conflict);
  const [next, setNext] = useState("");
  // A new card keeps one key, so pressing "Publish" again after a lost answer is noticed.
  const [newKey] = useState(() => `card-${randomKey().replaceAll("-", "").slice(0, 12)}`);
  const attempt = useRef({ card: "", key: "" });
  const unsent = useRef<DraftRef | null>(null);
  const dirty = !next && !finished && JSON.stringify(values) !== JSON.stringify(initial);
  const guard = useWorkflowLeaveGuard(dirty, {
    title: t("react.knowledge.leave_title", "Leave without saving?"),
    body: t("react.knowledge.leave_body", "What you changed in this card will be lost."),
  });
  useEffect(() => {
    onUnsaved?.(dirty);
    return () => onUnsaved?.(false);
  }, [dirty, onUnsaved]);
  // The guard has to see the saved state before the page changes. A saved draft takes its
  // question along, because only a published card answers it.
  useEffect(() => {
    if (next) ignoreAsyncResult(navigate(next, { state: question ? { question } : null }));
  }, [navigate, next, question]);

  const save = useMutation({
    mutationFn: async (action: Action) => {
      const card: CardInput = { ...toInput(values, base, savedType), ...(cardId ? { card_id: cardId } : { card_key: newKey }), base_revision: seen?.revision ?? 0 };
      // The draft a failed "Send for review" has already saved is continued, not repeated.
      const target = unsent.current ?? { draftId: draft?.id, expectedRevision: draft?.revision };
      if (action === "publish") {
        const done = await publishCards(base.id, [card], target);
        return { action, cardId: cardId ?? done.cards[0]?.card_id };
      }
      const text = JSON.stringify(card);
      if (attempt.current.card !== text) attempt.current = { card: text, key: randomKey() };
      const saved = await saveDraft(base.id, [card], target, attempt.current.key);
      if (action === "submit") {
        unsent.current = { draftId: saved.draft_id, expectedRevision: saved.revision };
        await submitDraft(base.id, saved.draft_id, saved.revision);
        unsent.current = null;
      }
      return { action, draftId: saved.draft_id };
    },
    onSuccess: async ({ action, ...ids }: { action: Action; draftId?: string; cardId?: string }) => {
      if (action === "publish" && question) await forgetQuestion(question.id).catch(() => undefined);
      await onSaved?.(action, ids);
      await queryClient.invalidateQueries({ queryKey: ["knowledge"], refetchType: "none" });
      if (partOfDraft) return;
      if (action === "publish" && ids.cardId) setNext(cardPath(base.id, ids.cardId));
      else if (action === "draft" && ids.draftId) setNext(draftPath(base.id, ids.draftId));
      else setNext(basePath(base.id));
    },
    onError: async (error) => {
      if (errorCode(error) !== "knowledge_card_conflict" || !cardId) return;
      const history = await fetchHistory(base.id, cardId).catch(() => null);
      const current = history?.revisions.find((row) => row.current);
      setSeen(current ? { revision: current.revision, content: current.content } : null);
      setConflicted(true);
      setComparing(true);
    },
  });
  // What is wrong can be far above the button that was pressed.
  const form = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!save.error) return;
    const wrong = form.current?.querySelector<HTMLElement>('[aria-invalid="true"]')
      ?? form.current?.querySelector(".fs-field-helper.error")?.closest(".fs-field")?.querySelector<HTMLElement>("input, textarea, button");
    wrong?.focus({ preventScroll: true });
    wrong?.scrollIntoView?.({ block: "center" });
  }, [save.error]);
  const incomplete = save.isError && errorCode(save.error) === "knowledge_card_incomplete";
  const busy = (action: Action) => save.isPending && save.variables === action;
  const button = (action: Action, label: string, busyLabel: string, variant: "primary" | "secondary") => (
    <Button busy={busy(action)} busyLabel={busyLabel} disabled={save.isPending && !busy(action)} onClick={() => save.mutate(action)} type="button" variant={variant}>
      {label}
    </Button>
  );
  const savingLabel = t("react.knowledge.saving", "Saving…");
  return (
    <section className="fs-card">
      <div className="fs-card-body" ref={form}>
        {conflicted ? (
          <DsAlert title={t("react.knowledge.conflict_title", "This card was published again after you started")} tone="warning">
            {t("react.knowledge.conflict_detail", "Below is what your version changes in the published text. Take over what is missing, then save or publish again.")}
          </DsAlert>
        ) : null}
        <CardForm base={base} cardId={cardId} onChange={setValues} people={people} problems={save.isError ? fieldProblems(save.error) : []} values={values} />
        {seen ? (
          <details className="fs-settings-section" onToggle={(event) => setComparing(event.currentTarget.open)} open={comparing}>
            <summary>{t("react.knowledge.compare", "Compare with the published version")}</summary>
            <div className="fs-settings-section-body"><CardComparison after={toContent(values, base)} base={base} before={seen.content} /></div>
          </details>
        ) : null}
        {save.isError && !(conflicted && errorCode(save.error) === "knowledge_card_conflict") ? <DsAlert title={incomplete ? t("react.knowledge.error_incomplete_card", "Fill in the marked fields to publish this card.") : errorText(save.error, t)} tone="danger" /> : null}
      </div>
      <footer className="fs-card-footer fs-knowledge-actions">
        {partOfDraft ? button("draft", t("react.knowledge.save_card", "Save card"), savingLabel, "primary") : null}
        {partOfDraft || draft ? null : (
          <Button asChild variant="secondary"><Link to={cardId ? cardPath(base.id, cardId) : basePath(base.id)}>{t("react.knowledge.cancel", "Cancel")}</Link></Button>
        )}
        {!partOfDraft && publisher ? (
          <>
            {button("draft", t("react.knowledge.save_draft", "Save draft"), savingLabel, "secondary")}
            {button("publish", t("react.knowledge.publish", "Publish"), t("react.knowledge.publishing", "Publishing…"), "primary")}
          </>
        ) : null}
        {!partOfDraft && !publisher ? button("submit", t("react.knowledge.submit", "Send for review"), t("react.knowledge.sending", "Sending…"), "primary") : null}
      </footer>
      <ConfirmDialog {...guard} />
    </section>
  );
}

/** Where there is one type, a new card has it, so its fields and taxonomies are there at once. */
const newCard = ({ types }: KnowledgeBaseDetail) => ({ ...EMPTY_CARD, type_id: types.length === 1 ? types[0].id : "" });

/** A new card, or a correction of a published one. */
export function KnowledgeCardEditorPage() {
  const { t } = useI18n();
  const { baseId = "", cardId } = useParams();
  const question = (useLocation().state as NewCardState | null)?.question;
  const editor = useEditorBase(baseId);
  const history = useQuery({
    queryKey: ["knowledge", "base", baseId, "card", cardId, "history"],
    queryFn: () => fetchHistory(baseId, cardId ?? ""),
    enabled: Boolean(cardId),
    retry: false,
    // The form starts from the newest version, never from a remembered one.
    gcTime: 0,
  });
  if (editor.pending || (cardId && history.isPending)) return <PageLoadingState label={t("react.knowledge.loading_card", "Opening the card")} />;
  const current = history.data?.revisions.find((row) => row.current);
  if (!editor.base || (cardId && !current)) {
    return (
      <PageContainer width="wide">
        <DsAlert title={editor.error || history.error ? errorText(editor.error ?? history.error, t) : t("react.knowledge.error_withdrawn", "This card was withdrawn and is no longer published.")} tone="danger" />
      </PageContainer>
    );
  }
  if (editor.base.workflow_only) {
    return (
      <PageContainer className="fs-page-sections" width="wide">
        <DsAlert title={t("react.knowledge.error_workflow_only", "Only workflows change the cards of this knowledge base. Change the data in the system it comes from.")} tone="warning" />
        <div><Button asChild variant="secondary"><Link to={cardId ? cardPath(baseId, cardId) : basePath(baseId)}>{cardId ? t("react.knowledge.open_card", "Open the card") : t("react.knowledge.open_base", "Open the knowledge base")}</Link></Button></div>
      </PageContainer>
    );
  }
  const hint = current?.content.standard
    ? t("react.knowledge.editor_described", "This card comes from a system description. The next import may replace what you change here.")
    : history.data?.updated_by
      ? t("react.knowledge.editor_synced", "The workflow “{name}” keeps this card up to date. When its source changes, it may replace what you change here.", { name: history.data.updated_by.name })
      : t("react.knowledge.editor_detail", "One price, service or rule per card is easiest to find.");
  return (
    <PageContainer className="fs-page-sections" width="wide">
      <DsPageHeader
        description={question ? t("react.knowledge.answers_question", "Answers the question: {question}", { question: question.text }) : hint}
        eyebrow={editor.base.name}
        title={current ? current.content.title : t("react.knowledge.new_card", "New card")}
      />
      <CardEditor
        base={editor.base}
        cardId={cardId}
        initial={toFormValues(current?.content ?? newCard(editor.base), editor.base, history.data?.owner_user_id)}
        people={editor.people}
        published={current ? { revision: current.revision, content: current.content } : null}
        question={question}
      />
    </PageContainer>
  );
}

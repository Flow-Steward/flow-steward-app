import { useEffect, useId, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate, useParams } from "react-router";

import { ConfirmActionDialog } from "@/components/shared/confirm-action-dialog";
import { ConfirmDialog } from "@/components/shared/confirm-dialog";
import { DsAlert, DsCheckbox, DsPageHeader, MultiCombobox, PageContainer, RequiredLabel } from "@/components/shared/design-system";
import { PageLoadingState } from "@/components/shared/page-loading-state";
import { Button } from "@/components/ui/button";
import type { I18nContextValue } from "@/lib/i18n/context";
import { useI18n } from "@/lib/i18n/useI18n";
import { ignoreAsyncResult } from "@/lib/utils/async";
import {
  createRelationKind,
  deleteRelationKind,
  fetchRelationKinds,
  updateRelationKind,
  type FieldProblem,
  type KindType,
  type RelationKind,
  type RelationKindInput,
} from "@/pages/knowledge-base/api";
import { errorText, fieldProblems, relationKindsPath } from "@/pages/knowledge-base/labels";
import { useWorkflowLeaveGuard } from "@/pages/workflows/detail/detail-leave-guard";

import "@/pages/knowledge-base/knowledge-base.css";

function kindProblemText(problem: FieldProblem, t: I18nContextValue["t"]): string {
  if (problem.code === "duplicate") return t("react.knowledge.problem_duplicate", "This name is already used.");
  if (problem.path === "meaning" && problem.code === "required") return t("react.knowledge.problem_meaning", "Say what the link means.");
  if (problem.code === "required") return t("react.knowledge.problem_name", "Enter a name.");
  return problem.message;
}

function toInput(kind?: RelationKind): RelationKindInput {
  return {
    name: kind?.name ?? "",
    reverse_name: kind?.reverse_name ?? "",
    meaning: kind?.meaning ?? "",
    from_types: kind?.from_types.map((type) => type.id) ?? [],
    to_types: kind?.to_types.map((type) => type.id) ?? [],
    hidden: kind?.hidden ?? false,
  };
}

function Field({ label, helper, path, problems, required = false, children }: Readonly<{ label: string; helper: string; path: string; problems: FieldProblem[]; required?: boolean; children: (id: string) => ReactNode }>) {
  const { t } = useI18n();
  const id = useId();
  const problem = problems.find((item) => item.path === path);
  return (
    <div className="fs-field">
      <label className="fs-field-label" htmlFor={id}>{required ? <RequiredLabel>{label}</RequiredLabel> : label}</label>
      {children(id)}
      <span className="fs-field-helper">{helper}</span>
      {problem ? <span className="fs-field-helper error">{kindProblemText(problem, t)}</span> : null}
    </div>
  );
}

function KindEditor({ kind, types }: Readonly<{ kind?: RelationKind; types: KindType[] }>) {
  const { t } = useI18n();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [initial] = useState(() => toInput(kind));
  // The revision the draft was made from: a newer one is somebody else's change.
  const [revision] = useState(kind?.revision ?? 0);
  const [draft, setDraft] = useState(initial);
  const [done, setDone] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const set = (patch: Partial<RelationKindInput>) => setDraft((current) => ({ ...current, ...patch }));
  const guard = useWorkflowLeaveGuard(!done && JSON.stringify(draft) !== JSON.stringify(initial), {
    title: t("react.knowledge.leave_title", "Leave without saving?"),
    body: t("react.knowledge.leave_kind_body", "What you changed in this kind of link will be lost."),
  });
  // The guard has to see the saved state before the page changes.
  useEffect(() => {
    if (done) ignoreAsyncResult(navigate(relationKindsPath));
  }, [done, navigate]);
  const finish = async () => {
    await queryClient.invalidateQueries({ queryKey: ["knowledge"] });
    setDone(true);
  };
  const save = useMutation({
    mutationFn: () => (kind ? updateRelationKind(kind.kind, { ...draft, revision }) : createRelationKind(draft)),
    onSuccess: finish,
  });
  const remove = useMutation({ mutationFn: () => deleteRelationKind(kind?.kind ?? ""), onSuccess: finish });
  const problems = save.isError ? fieldProblems(save.error) : [];
  const options = types.map((type) => ({ value: type.id, label: type.name, description: type.base_name }));
  const title = t("react.knowledge.relation_kinds", "Kinds of links");
  const ends = [
    { name: "from_types" as const, label: t("react.knowledge.kind_from", "Cards that have the link") },
    { name: "to_types" as const, label: t("react.knowledge.kind_to", "Cards it leads to") },
  ];
  return (
    <PageContainer className="fs-page-sections" width="wide">
      <DsPageHeader
        action={kind && !kind.link_count ? <Button onClick={() => setDeleting(true)} type="button" variant="ghost-danger">{t("react.knowledge.delete_kind", "Delete kind")}</Button> : undefined}
        description={t("react.knowledge.kind_detail", "Say how the link reads from both cards and what it means.")}
        eyebrow={title}
        title={kind ? kind.name : t("react.knowledge.new_relation_kind", "New kind of link")}
      />
      <section className="fs-card">
        <div className="fs-card-body fs-dialog-form">
          <div className="fs-form-grid">
            <Field helper={t("react.knowledge.kind_name_helper", "As it reads on the card that has the link: this board is usually fixed with this screw.")} label={t("react.knowledge.base_name", "Name")} path="name" problems={problems} required>
              {(id) => <input className="fs-input" id={id} maxLength={200} onChange={(event) => set({ name: event.target.value })} placeholder={t("react.knowledge.kind_name_example", "Usually fixed with")} value={draft.name} />}
            </Field>
            <Field helper={t("react.knowledge.kind_reverse_helper", "As it reads on the other card. Leave it empty if it is the same.")} label={t("react.knowledge.kind_reverse", "From the other card")} path="reverse_name" problems={problems}>
              {(id) => <input className="fs-input" id={id} maxLength={200} onChange={(event) => set({ reverse_name: event.target.value })} placeholder={t("react.knowledge.kind_reverse_example", "Used to fix")} value={draft.reverse_name} />}
            </Field>
          </div>
          <Field helper={t("react.knowledge.kind_meaning_helper", "ChatGPT and Claude read this before they answer from a link or suggest a new one.")} label={t("react.knowledge.kind_meaning", "What it means")} path="meaning" problems={problems} required>
            {(id) => <textarea className="fs-textarea" id={id} maxLength={2000} onChange={(event) => set({ meaning: event.target.value })} placeholder={t("react.knowledge.kind_meaning_example", "The screw we take most often for this board. Others can fit too.")} rows={3} value={draft.meaning} />}
          </Field>
        </div>
      </section>
      {types.length ? (
        <section aria-label={t("react.knowledge.kind_which_cards", "Which cards it connects")} className="fs-card">
          <header className="fs-card-header">
            <h2 className="fs-card-title">{t("react.knowledge.kind_which_cards", "Which cards it connects")}</h2>
            <p className="fs-card-description">{t("react.knowledge.kind_which_cards_detail", "Choose card types, and only fitting cards are offered for a link. Leave it empty to allow any card.")}</p>
          </header>
          <div className="fs-card-body fs-form-grid">
            {ends.map((end) => (
              <div className="fs-field" key={end.name}>
                <span className="fs-field-label">{end.label}</span>
                <MultiCombobox ariaLabel={end.label} onChange={(ids) => set({ [end.name]: ids })} options={options} placeholder={t("react.knowledge.any_card", "Any card")} selected={draft[end.name]} />
              </div>
            ))}
          </div>
        </section>
      ) : null}
      {kind ? (
        <section className="fs-card">
          <div className="fs-card-body fs-field">
            <DsCheckbox checked={draft.hidden} onChange={(hidden) => set({ hidden })}>{t("react.knowledge.hide_kind", "Do not offer this kind for new links")}</DsCheckbox>
            <span className="fs-field-helper">{t("react.knowledge.hide_kind_helper", "Links that already have it stay. Links now: {count}", { count: kind.link_count ?? 0 })}</span>
          </div>
        </section>
      ) : null}
      {save.isError ? <DsAlert title={errorText(save.error, t)} tone="danger" /> : null}
      <div className="fs-knowledge-actions">
        <Button busy={save.isPending} busyLabel={t("react.knowledge.saving", "Saving…")} disabled={!draft.name.trim()} onClick={() => save.mutate()} type="button">{t("react.knowledge.save_kind", "Save kind")}</Button>
      </div>
      <ConfirmActionDialog
        confirmLabel={t("react.knowledge.delete_kind", "Delete kind")}
        consequence={t("react.knowledge.delete_kind_consequence", "No card has a link of this kind now. You can create it again later.")}
        error={remove.isError ? errorText(remove.error, t) : ""}
        eyebrow={title}
        onCancel={() => setDeleting(false)}
        onConfirm={() => remove.mutate()}
        open={deleting}
        pending={remove.isPending}
        pendingLabel={t("react.knowledge.deleting", "Deleting…")}
        title={t("react.knowledge.delete_kind_question", "Delete the kind “{name}”?", { name: kind?.name ?? "" })}
      />
      <ConfirmDialog {...guard} />
    </PageContainer>
  );
}

/** A new kind of link, or the settings of an existing one. */
export function KnowledgeRelationKindEditorPage() {
  const { t } = useI18n();
  const { kindId } = useParams();
  // The form starts from the newest definition, never from a remembered one.
  const query = useQuery({ queryKey: ["knowledge", "relation-kinds", "edit"], queryFn: fetchRelationKinds, retry: false, gcTime: 0 });
  if (query.isPending) return <PageLoadingState label={t("react.knowledge.loading_bases", "Opening Knowledge Base")} />;
  const kind = query.data?.kinds.find((item) => item.kind === kindId && !item.built_in);
  if (!query.data || (kindId && !kind)) {
    return <PageContainer width="wide"><DsAlert title={query.error ? errorText(query.error, t) : t("react.knowledge.error_kind", "This kind of link does not exist.")} tone="danger" /></PageContainer>;
  }
  return <KindEditor key={kindId ?? "new"} kind={kind} types={query.data.types ?? []} />;
}

import { useState, type ReactNode } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";

import { CatalogFact } from "@/components/shared/catalog-browse";
import { DsAlert, DsSelect } from "@/components/shared/design-system";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n/useI18n";
import { decideProposedKind, decideProposedType, type Draft, type KnowledgeBaseDetail, type ProposedKind, type ProposedType } from "@/pages/knowledge-base/api";
import { errorText, fieldKindLabel, kindMeaning, kindReads } from "@/pages/knowledge-base/labels";

type Known = { value: string; label: string; name: string };
type OfDraft<T> = Readonly<{ base: KnowledgeBaseDetail; draft: Draft; proposed: T; unsaved: boolean; onDecided: () => Promise<unknown> }>;

type ProposalProps = Readonly<{
  draft: Draft;
  title: string;
  detail: string;
  /** What is proposed, as facts. */
  children: ReactNode;
  confirm: string;
  /** What the base has already, one of which can be used instead. */
  known: Known[];
  name: string;
  choose: string;
  /** What choosing this one means. */
  hint: (chosen: string) => string;
  decide: (replaceWith: string) => Promise<unknown>;
  /** The open card has text that is not saved; a decision opens the changed card anew. */
  unsaved: boolean;
  onDecided: () => Promise<unknown>;
}>;

function Proposal({ draft, title, detail, children, confirm, known, name, choose, hint, decide, unsaved, onDecided }: ProposalProps) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  // Another draft may have brought the same one, and it is confirmed already.
  const [instead, setInstead] = useState(() => known.find((item) => item.name.toLowerCase() === name.toLowerCase())?.value ?? "");
  const decision = useMutation({
    mutationFn: decide,
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["knowledge", "base", draft.base_id] });
      await onDecided();
    },
  });
  const other = t("react.knowledge.use_existing_kind", "Or use one you have");
  const said = instead ? hint(instead) : "";
  return (
    <section aria-label={title} className="fs-card">
      <header className="fs-card-header">
        <h2 className="fs-card-title">{title}</h2>
        <p className="fs-card-description">{detail}</p>
      </header>
      <div className="fs-card-body fs-dialog-form">
        <dl className="fs-kv">{children}</dl>
        {draft.can_publish ? (
          <>
            <div><Button disabled={unsaved || decision.isPending} onClick={() => decision.mutate("")} type="button">{confirm}</Button></div>
            {unsaved ? <span className="fs-field-helper">{t("react.knowledge.save_before_deciding", "Save the open card first: this decision changes the draft, and text that is not saved would be lost.")}</span> : null}
            {known.length ? (
              <div className="fs-field">
                <span className="fs-field-label">{other}</span>
                <span className="fs-knowledge-actions">
                  <DsSelect ariaLabel={other} onChange={setInstead} options={known} placeholder={choose} value={instead} />
                  <Button disabled={!instead || unsaved || decision.isPending} onClick={() => decision.mutate(instead)} type="button" variant="secondary">{t("react.knowledge.use_kind", "Use it instead")}</Button>
                </span>
                {said ? <span className="fs-field-helper">{said}</span> : null}
              </div>
            ) : null}
          </>
        ) : null}
        {decision.isError ? <DsAlert title={errorText(decision.error, t)} tone="danger" /> : null}
      </div>
    </section>
  );
}

function KindProposal({ base, draft, proposed, unsaved, onDecided }: OfDraft<ProposedKind>) {
  const { t } = useI18n();
  const known = base.relation_kinds.filter((item) => !item.hidden);
  return (
    <Proposal
      choose={t("react.knowledge.choose_kind", "Choose a kind")}
      confirm={t("react.knowledge.confirm_kind", "Add this kind")}
      decide={(replaceWith) => decideProposedKind(draft.base_id, draft.id, draft.revision, proposed.kind, replaceWith)}
      detail={draft.can_publish
        ? t("react.knowledge.proposed_kind_detail", "None of your kinds of links fitted, so this one is proposed. Decide before you publish. Links in this draft: {count}", { count: proposed.link_count })
        : t("react.knowledge.proposed_kind_waits", "An administrator decides about it when they check this draft. Links in this draft: {count}", { count: proposed.link_count })}
      draft={draft}
      hint={(chosen) => kindMeaning(known.filter((item) => item.kind === chosen)[0], t)}
      known={known.map((item) => ({ value: item.kind, label: kindReads(item, false, t), name: item.name }))}
      name={proposed.name}
      onDecided={onDecided}
      unsaved={unsaved}
      title={t("react.knowledge.proposed_kind", "New kind of link: {name}", { name: proposed.name })}
    >
      <CatalogFact term={t("react.knowledge.kind_meaning", "What it means")}>{proposed.meaning}</CatalogFact>
      <CatalogFact term={t("react.knowledge.kind_reverse", "From the other card")}>{proposed.reverse_name || proposed.name}</CatalogFact>
    </Proposal>
  );
}

function TypeProposal({ base, draft, proposed, unsaved, onDecided }: OfDraft<ProposedType>) {
  const { t } = useI18n();
  const hint = (chosen: string) => {
    const fields = base.types.find((item) => item.id === chosen)?.fields ?? [];
    const has = new Set(fields.flatMap((field) => [field.key, field.label.toLowerCase()]));
    const lost = proposed.fields.filter((field) => !has.has(field.key) && !has.has(field.label.toLowerCase()));
    return lost.length ? t("react.knowledge.type_loses", "It has no such fields, so their values are left out: {names}", { names: lost.map((field) => field.label).join(", ") }) : "";
  };
  return (
    <Proposal
      choose={t("react.knowledge.choose_type", "Choose a type")}
      confirm={t("react.knowledge.confirm_type", "Add this type")}
      decide={(replaceWith) => decideProposedType(draft.base_id, draft.id, draft.revision, proposed.type_id, replaceWith)}
      detail={draft.can_publish
        ? t("react.knowledge.proposed_type_detail", "No card type of this base fitted, so this one is proposed. Decide before you publish. You can change it later. Cards in this draft: {count}", { count: proposed.card_count })
        : t("react.knowledge.proposed_type_waits", "An administrator decides about it when they check this draft. Cards in this draft: {count}", { count: proposed.card_count })}
      draft={draft}
      hint={hint}
      known={base.types.map((item) => ({ value: item.id, label: item.name, name: item.name }))}
      name={proposed.name}
      onDecided={onDecided}
      unsaved={unsaved}
      title={t("react.knowledge.proposed_type", "New card type: {name}", { name: proposed.name })}
    >
      {proposed.fields.map((field) => (
        <CatalogFact key={field.key} term={field.label}>
          {[
            fieldKindLabel(field.kind, t),
            field.required ? t("react.knowledge.field_is_required", "required") : "",
            field.filter ? t("react.knowledge.field_is_filter", "filter in the list") : "",
            field.options.join(", "),
          ].filter(Boolean).join(" · ")}
        </CatalogFact>
      ))}
    </Proposal>
  );
}

/** What an assistant proposed with the draft. Until it is decided about, the cards wait. */
export function Proposals({ base, draft, unsaved, onDecided }: Readonly<{ base: KnowledgeBaseDetail; draft: Draft; unsaved: boolean; onDecided: () => Promise<unknown> }>) {
  return (
    <>
      {draft.proposals.types.map((item) => <TypeProposal base={base} draft={draft} key={item.type_id} onDecided={onDecided} proposed={item} unsaved={unsaved} />)}
      {draft.proposals.relation_kinds.map((item) => <KindProposal base={base} draft={draft} key={item.kind} onDecided={onDecided} proposed={item} unsaved={unsaved} />)}
    </>
  );
}

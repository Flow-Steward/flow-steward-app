import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";

import { CatalogFact } from "@/components/shared/catalog-browse";
import { DsAlert, DsSelect } from "@/components/shared/design-system";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n/useI18n";
import { decideProposedKind, type Draft, type KnowledgeBaseDetail, type ProposedKind } from "@/pages/knowledge-base/api";
import { errorText, kindMeaning, kindReads } from "@/pages/knowledge-base/labels";

function Proposal({ base, draft, kind, onDecided }: Readonly<{ base: KnowledgeBaseDetail; draft: Draft; kind: ProposedKind; onDecided: () => Promise<unknown> }>) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const known = base.relation_kinds.filter((item) => !item.hidden);
  // Another draft may have brought the same kind, and it is confirmed already.
  const [instead, setInstead] = useState(() => known.find((item) => item.name.toLowerCase() === kind.name.toLowerCase())?.kind ?? "");
  const decide = useMutation({
    mutationFn: (replaceWith: string) => decideProposedKind(draft.base_id, draft.id, draft.revision, kind.kind, replaceWith),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["knowledge", "base", draft.base_id] });
      await onDecided();
    },
  });
  const chosen = known.find((item) => item.kind === instead);
  const title = t("react.knowledge.proposed_kind", "New kind of link: {name}", { name: kind.name });
  const other = t("react.knowledge.use_existing_kind", "Or use one you have");
  return (
    <section aria-label={title} className="fs-card">
      <header className="fs-card-header">
        <h2 className="fs-card-title">{title}</h2>
        <p className="fs-card-description">
          {draft.can_publish
            ? t("react.knowledge.proposed_kind_detail", "None of your kinds of links fitted, so this one is proposed. Decide before you publish. Links in this draft: {count}", { count: kind.link_count })
            : t("react.knowledge.proposed_kind_waits", "An administrator decides about it when they check this draft. Links in this draft: {count}", { count: kind.link_count })}
        </p>
      </header>
      <div className="fs-card-body fs-dialog-form">
        <dl className="fs-kv">
          <CatalogFact term={t("react.knowledge.kind_meaning", "What it means")}>{kind.meaning}</CatalogFact>
          <CatalogFact term={t("react.knowledge.kind_reverse", "From the other card")}>{kind.reverse_name || kind.name}</CatalogFact>
        </dl>
        {draft.can_publish ? (
          <>
            <div><Button disabled={decide.isPending} onClick={() => decide.mutate("")} type="button">{t("react.knowledge.confirm_kind", "Add this kind")}</Button></div>
            <div className="fs-field">
              <span className="fs-field-label">{other}</span>
              <span className="fs-knowledge-actions">
                <DsSelect ariaLabel={other} onChange={setInstead} options={known.map((item) => ({ value: item.kind, label: kindReads(item, false, t) }))} placeholder={t("react.knowledge.choose_kind", "Choose a kind")} value={instead} />
                <Button disabled={!instead || decide.isPending} onClick={() => decide.mutate(instead)} type="button" variant="secondary">{t("react.knowledge.use_kind", "Use it instead")}</Button>
              </span>
              {chosen ? <span className="fs-field-helper">{kindMeaning(chosen, t)}</span> : null}
            </div>
          </>
        ) : null}
        {decide.isError ? <DsAlert title={errorText(decide.error, t)} tone="danger" /> : null}
      </div>
    </section>
  );
}

/** Kinds of links an assistant proposed with the draft. Until they are decided about, the cards wait. */
export function ProposedKinds({ base, draft, onDecided }: Readonly<{ base: KnowledgeBaseDetail; draft: Draft; onDecided: () => Promise<unknown> }>) {
  return <>{draft.proposals.relation_kinds.map((kind) => <Proposal base={base} draft={draft} key={kind.kind} kind={kind} onDecided={onDecided} />)}</>;
}

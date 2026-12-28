import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router";

import { ConfirmActionDialog } from "@/components/shared/confirm-action-dialog";
import { AdvancedTableFilters, BulkActionBar, Pagination, DsAlert, DsBadge, DsDialog, DsSelect, DsTable, type DsTableColumn } from "@/components/shared/design-system";
import { PageLoadingState } from "@/components/shared/page-loading-state";
import { Button } from "@/components/ui/button";
import { DsSearchInput } from "@/components/ui/search-input";
import type { I18nContextValue } from "@/lib/i18n/context";
import { useI18n } from "@/lib/i18n/useI18n";
import { formatUserDateTime, useUserTimezone } from "@/lib/time/user-timezone";
import { ignoreAsyncResult } from "@/lib/utils/async";
import {
  dismissQuestions,
  fetchReview,
  fetchUnanswered,
  forgetQuestion,
  publishDraft,
  resolveReports,
  type CardReport,
  type DraftSummary,
  type KnowledgeBase,
  type Question,
} from "@/pages/knowledge-base/api";
import { ComputedSets } from "@/pages/knowledge-base/computed-sets";
import { authorName, basePath, cardPath, draftPath, errorText } from "@/pages/knowledge-base/labels";
import { useTableRows } from "@/pages/knowledge-base/table-rows";

/** What opens the editor for a question the base could not answer. */
export type NewCardState = { question?: { id: string; text: string } };

function draftTitle(draft: DraftSummary, t: I18nContextValue["t"]): string {
  if (draft.card_count > 1) return t("react.knowledge.first_and_more", "{title} and {count} more", { title: draft.first_title, count: draft.card_count - 1 });
  if (draft.first_title) return draft.first_title;
  return draft.gone_count && !draft.card_count
    ? t("react.knowledge.gone_in_source", "Gone from the source ({count})", { count: draft.gone_count })
    : t("react.knowledge.untitled", "Untitled");
}

/** Drafts sent for review. It is on the page only while something waits. */
function WaitingDrafts({ drafts }: Readonly<{ drafts: DraftSummary[] }>) {
  const { t } = useI18n();
  const timezone = useUserTimezone();
  const queryClient = useQueryClient();
  const paged = useTableRows(drafts, null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  // The drafts as they were listed when the question was asked: a version saved since is not
  // published unseen, also when the list was loaded again behind the question.
  const [asked, setAsked] = useState<DraftSummary[] | null>(null);
  const chosen = asked ?? drafts.filter((draft) => selected.has(draft.id));
  const unpublished = chosen.reduce((sum, draft) => sum + (draft.gone_count ?? 0), 0);
  const publish = useMutation({
    mutationFn: async () => {
      const failed: { title: string; reason: string }[] = [];
      for (const draft of chosen) {
        try {
          await publishDraft(draft.base_id, draft.id, draft.revision);
        } catch (error) {
          failed.push({ title: draftTitle(draft, t), reason: errorText(error, t) });
        }
      }
      return failed;
    },
    onSettled: async () => {
      setAsked(null);
      setSelected(new Set());
      await queryClient.invalidateQueries({ queryKey: ["knowledge"] });
    },
  });
  const columns: DsTableColumn<DraftSummary>[] = [
    {
      key: "title",
      header: t("react.knowledge.draft", "Draft"),
      cell: (draft) => (
        <span className="fs-knowledge-badges">
          <Link className="fs-link" to={draftPath(draft.base_id, draft.id)}>{draftTitle(draft, t)}</Link>
          {draft.gone_count ? <DsBadge tone="orange">{t("react.knowledge.unpublishes", "Unpublishes cards: {count}", { count: draft.gone_count })}</DsBadge> : null}
        </span>
      ),
    },
    { key: "base", header: t("react.knowledge.base", "Knowledge base"), cell: (draft) => draft.base_name },
    {
      key: "author",
      header: t("react.knowledge.author", "Author"),
      cell: (draft) => (draft.arrived_via === "mcp" ? t("react.knowledge.author_assistant", "{name} through an assistant", { name: draft.author }) : authorName(draft.author, t)),
    },
    { key: "updated", header: t("react.knowledge.updated", "Updated"), cell: (draft) => formatUserDateTime(draft.updated_at, timezone) },
  ];
  const title = t("react.knowledge.waiting", "Waiting for review ({count})", { count: drafts.length });
  return (
    <article className="fs-card fs-table-card fs-knowledge-table">
      <header className="fs-card-header"><h2 className="fs-card-title">{title}</h2></header>
      <DsTable
        ariaLabel={title}
        columns={columns}
        onSelectionChange={setSelected}
        rowKey={(draft) => draft.id}
        rows={paged.items}
        selectable
        selectedKeys={selected}
        selectionLabel={(draft) => t("react.knowledge.select", "Select {name}", { name: draftTitle(draft, t) })}
      />
      {paged.footerWhenLong}
      {chosen.length ? (
        <footer className="fs-card-footer">
          <Button onClick={() => setAsked(chosen)} type="button">{t("react.knowledge.publish_selected", "Publish selected ({count})", { count: chosen.length })}</Button>
        </footer>
      ) : null}
      {publish.data?.length ? (
        <DsAlert title={t("react.knowledge.some_not_published", "Some drafts were not published")} tone="warning">
          <ul>{publish.data.map((failure) => <li key={failure.title}>{failure.title}: {failure.reason}</li>)}</ul>
        </DsAlert>
      ) : null}
      <ConfirmActionDialog
        confirmLabel={t("react.knowledge.publish", "Publish")}
        confirmTone="primary"
        consequence={t("react.knowledge.publish_selected_consequence", "Everyone who can read these knowledge bases will see the new text at once.")}
        eyebrow={t("react.knowledge.title", "Knowledge Base")}
        irreversible={false}
        objects={chosen.map((draft) => draftTitle(draft, t))}
        onCancel={() => setAsked(null)}
        onConfirm={() => publish.mutate()}
        open={asked !== null}
        pending={publish.isPending}
        pendingLabel={t("react.knowledge.publishing", "Publishing…")}
        title={t("react.knowledge.publish_selected_question", "Publish {count} drafts?", { count: chosen.length })}
      >
        {unpublished ? (
          <DsAlert title={t("react.knowledge.publish_selected_unpublishes", "Cards that this unpublishes: {count}", { count: unpublished })} tone="warning">
            {t("react.knowledge.publish_selected_unpublishes_detail", "Their records are gone from the source. If the source was only incomplete, do not publish. Open a draft to see which cards these are.")}
          </DsAlert>
        ) : null}
      </ConfirmActionDialog>
    </article>
  );
}

function ReportedErrors({ reports }: Readonly<{ reports: CardReport[] }>) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const resolve = useMutation({
    mutationFn: (seen: CardReport[]) => resolveReports(seen[0].base_id, seen[0].card_id, seen.map((report) => report.id)),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["knowledge"] }),
  });
  const title = t("react.knowledge.reports", "Reported errors ({count})", { count: reports.length });
  // "Resolved" closes every report of a card, so all of them are in one row.
  const byCard = new Map<string, CardReport[]>();
  reports.forEach((report) => byCard.set(report.card_id, [...(byCard.get(report.card_id) ?? []), report]));
  const paged = useTableRows([...byCard.values()], null);
  const columns: DsTableColumn<CardReport[]>[] = [
    { key: "card", header: t("react.knowledge.card", "Card"), cell: ([report]) => <Link className="fs-link" to={cardPath(report.base_id, report.card_id)}>{report.title}</Link> },
    { key: "message", header: t("react.knowledge.what_is_wrong", "What is wrong"), cell: (row) => row.map((report) => <div key={report.id}>{report.message}</div>) },
    { key: "by", header: t("react.knowledge.reported_by", "Reported by"), cell: (row) => [...new Set(row.map((report) => report.reported_by))].join(", ") },
    {
      key: "actions",
      header: "",
      ariaLabel: t("react.knowledge.actions", "Actions"),
      cell: (row) => (
        <Button disabled={resolve.isPending} onClick={() => resolve.mutate(row)} size="sm" type="button" variant="secondary">
          {t("react.knowledge.resolved", "Resolved")}
        </Button>
      ),
    },
  ];
  return (
    <article className="fs-card fs-table-card fs-knowledge-table">
      <header className="fs-card-header"><h2 className="fs-card-title">{title}</h2></header>
      <DsTable ariaLabel={title} columns={columns} rowKey={([report]) => report.card_id} rows={paged.items} />
      {paged.footerWhenLong}
      {resolve.isError ? <DsAlert title={errorText(resolve.error, t)} tone="danger" /> : null}
    </article>
  );
}

export function UnansweredQuestions({ bases: available }: Readonly<{ bases: KnowledgeBase[] }>) {
  const { t } = useI18n();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [choosing, setChoosing] = useState<Question | null>(null);
  const [baseId, setBaseId] = useState("");
  const timezone = useUserTimezone();
  const [search, setSearch] = useState("");
  const [frequency, setFrequency] = useState("");
  const bases = available.filter(base => base.status === "active" && !base.read_only);
  const [page, setPage] = useState(1);
  const [perPage, setPerPage] = useState(20);
  const [selected, setSelected] = useState(new Set<string>());
  const [confirming, setConfirming] = useState<string[] | null>(null);
  const [term, setTerm] = useState("");
  useEffect(() => {
    const timer = globalThis.setTimeout(() => setTerm(search.trim()), 250);
    return () => globalThis.clearTimeout(timer);
  }, [search]);
  const query = useQuery({
    queryKey: ["knowledge", "unanswered", page, perPage, term, frequency],
    queryFn: () => fetchUnanswered(page, perPage, term, frequency),
    enabled: term === search.trim(),
  });
  const total = query.data?.total ?? 0;
  const shown = term === search.trim() ? query.data?.questions ?? [] : [];
  const visibleIds = shown.filter(row => selected.has(row.id)).map(row => row.id);
  const reset = (next = 1) => { setSelected(new Set()); setPage(next); };
  if (query.data && page > 1 && (page - 1) * perPage >= total) {
    reset(Math.max(1, Math.ceil(total / perPage)));
  }
  const label = t("react.knowledge.search_question", "Search questions");
  const fields = [{ key: "frequency", label: t("react.knowledge.asked", "Asked"), options: [
    { value: "once", label: t("react.knowledge.once", "Once") },
    { value: "repeated", label: t("react.knowledge.repeated", "More than once") },
  ] }];
  const refresh = async () => {
    setSelected(new Set());
    setConfirming(null);
    await Promise.all(["unanswered", "queue-counts"].map(key => queryClient.invalidateQueries({ queryKey: ["knowledge", key] })));
  };
  const forget = useMutation({ mutationFn: forgetQuestion, onSuccess: refresh });
  const bulk = useMutation({ mutationFn: dismissQuestions, onSuccess: refresh });
  const busy = forget.isPending || bulk.isPending || query.isFetching || term !== search.trim();
  const bulkLabel = t("react.knowledge.bulk_dismiss", "Dismiss selected");
  const create = (question: Question, target: string) => {
    // The question travels in the page's state, not in its address.
    const state: NewCardState = { question: { id: question.id, text: question.question } };
    ignoreAsyncResult(navigate(`${basePath(target)}/cards/new`, { state }));
  };
  const title = t("react.knowledge.unanswered", "Questions without an answer ({count})", { count: total });
  const columns: DsTableColumn<Question>[] = [
    { key: "question", header: t("react.knowledge.question", "Question"), cell: (row) => row.question },
    { key: "times", header: t("react.knowledge.asked", "Asked"), align: "right", cell: (row) => row.times },
    { key: "last", header: t("react.knowledge.last_asked", "Last asked"), cell: row => formatUserDateTime(row.last_asked_at, timezone) },
    {
      key: "actions",
      header: "",
      ariaLabel: t("react.knowledge.actions", "Actions"),
      cell: (row) => (
        <span className="fs-knowledge-actions">
          <Button
            disabled={!bases.length}
            onClick={() => {
              if (bases.length === 1) create(row, bases[0].id);
              else setChoosing(row);
            }}
            size="sm"
            type="button"
            variant="secondary"
          >
            {t("react.knowledge.create_card", "Create card")}
          </Button>
          <Button disabled={busy} onClick={() => forget.mutate(row.id)} size="sm" type="button" variant="ghost">
            {t("react.knowledge.dismiss", "Dismiss")}
          </Button>
        </span>
      ),
    },
  ];
  return (
    <article className="fs-card fs-table-card fs-knowledge-table fs-knowledge-data">
      <div className="fs-table-toolbar">
        <AdvancedTableFilters fields={fields} onChange={(_, value) => { reset(); setFrequency(value); }} onClear={() => { reset(); setFrequency(""); }} values={{ frequency }} />
        <DsSearchInput aria-label={label} maxLength={500} onValueChange={value => { reset(); setSearch(value); }} placeholder={label} value={search} />
      </div>
      {forget.isError && <DsAlert title={errorText(forget.error, t)} tone="danger" />}
      <DsTable ariaLabel={title} busy={busy} columns={columns} rowKey={row => row.id} rows={shown}
        selectable selectedKeys={selected} onSelectionChange={setSelected}
        selectionLabel={row => t("react.knowledge.select", "Select {name}", { name: row.question })}
        state={query.isError ? <DsAlert title={errorText(query.error, t)} tone="danger" /> : shown.length || busy ? null : <div className="fs-table-state"><strong>{term || frequency ? t("react.knowledge.no_rows", "No matching entries") : t("react.knowledge.unanswered_empty", "No unanswered questions")}</strong></div>} />
      <Pagination onPageChange={reset} onPerPageChange={value => { reset(); setPerPage(value); }} page={page} perPage={perPage} total={total} />
      <BulkActionBar actions={[{ id: "dismiss", label: bulkLabel, variant: "danger" }]} busy={busy || Boolean(confirming)}
        count={visibleIds.length} onAction={() => setConfirming(visibleIds)} onClear={() => setSelected(new Set())} />
      <ConfirmActionDialog
        irreversible={false} open={Boolean(confirming)} eyebrow={t("react.knowledge.unanswered_title", "Unanswered questions")}
        title={t("react.knowledge.dismiss_count", "Dismiss selected questions ({count})?", { count: confirming?.length ?? 0 })}
        consequence={t("react.knowledge.dismiss_detail", "Only the selected questions will be removed. This cannot be undone.")}
        confirmLabel={bulkLabel} pending={bulk.isPending} pendingLabel={t("react.knowledge.deleting", "Deleting…")}
        onCancel={() => { setConfirming(null); bulk.reset(); }} onConfirm={() => { if (confirming) bulk.mutate(confirming); }}
        error={bulk.isError ? errorText(bulk.error, t) : ""} />
      <DsDialog
        description={choosing?.question ?? ""}
        eyebrow={t("react.knowledge.title", "Knowledge Base")}
        footer={
          <>
            <Button onClick={() => setChoosing(null)} type="button" variant="secondary">{t("react.knowledge.cancel", "Cancel")}</Button>
            <Button disabled={!baseId} onClick={() => choosing && create(choosing, baseId)} type="button">{t("react.knowledge.create_card", "Create card")}</Button>
          </>
        }
        onClose={() => setChoosing(null)}
        open={Boolean(choosing)}
        title={t("react.knowledge.choose_base", "Where should the card go?")}
      >
        <DsSelect
          ariaLabel={t("react.knowledge.base", "Knowledge base")}
          onChange={setBaseId}
          options={bases.map((base) => ({ value: base.id, label: base.name }))}
          placeholder={t("react.knowledge.base", "Knowledge base")}
          value={baseId}
        />
      </DsDialog>
    </article>
  );
}

/** What waits for an administrator's decision. Each part is shown only while it has rows. */
export function AdministratorQueue() {
  const { t } = useI18n();
  const review = useQuery({ queryKey: ["knowledge", "review"], queryFn: fetchReview });
  if (review.isPending) return <PageLoadingState label={t("react.knowledge.loading_bases", "Opening Knowledge Base")} />;
  const failed = review.isError ? <DsAlert title={errorText(review.error, t)} tone="danger" /> : null;
  if (!review.data) return failed;
  if (!failed && !review.data.drafts.length && !review.data.reports.length && !review.data.computed_links?.length) return <DsAlert title={t("react.knowledge.review_empty", "Nothing is waiting for review")} />;
  return (
    <>
      {failed}
      {review.data?.drafts.length ? <WaitingDrafts drafts={review.data.drafts} /> : null}
      {review.data?.computed_links?.length ? <ComputedSets sets={review.data.computed_links} waiting /> : null}
      {review.data?.reports.length ? <ReportedErrors reports={review.data.reports} /> : null}
    </>
  );
}

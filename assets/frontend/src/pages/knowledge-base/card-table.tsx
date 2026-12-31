import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useLocation, useSearchParams } from "react-router";

import { ConfirmActionDialog } from "@/components/shared/confirm-action-dialog";
import {
  AdvancedTableFilters,
  BulkActionBar,
  DsAlert,
  DsBadge,
  DsCheckbox,
  DsSelect,
  DsTable,
  type DsBulkAction,
  type DsTableColumn,
  type DsTableSort,
} from "@/components/shared/design-system";
import { Button } from "@/components/ui/button";
import { DsSearchInput } from "@/components/ui/search-input";
import { usePermissions } from "@/lib/auth/permissions";
import { useAuth } from "@/lib/auth/useAuth";
import { stringFiltersSchema } from "@/lib/filters/filter-schemas";
import { useFilterState } from "@/lib/filters/use-filter-state";
import { useI18n } from "@/lib/i18n/useI18n";
import { formatCalendarDay } from "@/lib/time/calendar-days";
import { formatUserDateTime, useUserTimezone } from "@/lib/time/user-timezone";
import {
  deleteCard,
  fetchCardFiles,
  fetchCards,
  fetchWaitingCards,
  fetchWithdrawn,
  restoreCard,
  type CardListItem,
  type CardType,
  type DraftSummary,
  type KnowledgeBaseDetail,
  type LinkedTo,
  type Person,
  type WaitingCard,
} from "@/pages/knowledge-base/api";
import { CardDecisions, type Asked } from "@/pages/knowledge-base/card-decisions";
import { CardStatus } from "@/pages/knowledge-base/card-status";
import { FieldCell } from "@/pages/knowledge-base/card-fields";
import { GENERAL_FILTERS, filterFields, filterRequest, typeOptions, useTagHints, withType } from "@/pages/knowledge-base/card-filters";
import { cardPath, draftAuthor, draftPath, errorText, noticeLabel, stateLabel, uploadName } from "@/pages/knowledge-base/labels";
import { ServerPagination } from "@/pages/knowledge-base/server-pagination";
import { useTableRows } from "@/pages/knowledge-base/table-rows";
import { useServerPage } from "@/pages/knowledge-base/use-server-page";

const STATES = ["draft", "changed", "published"] as const;
const NOTHING: ReadonlyMap<string, WaitingCard> = new Map();

const GENERAL_COLUMNS = ["categories", "owner", "review_by", "updated"];

const sortOf = (text: string): DsTableSort => (text.startsWith("-") ? { key: text.slice(1), direction: "desc" } : { key: text, direction: "asc" });

/** Two people may have a draft of the same card, so a waiting card is named with its draft. */
const rowKey = (card: CardListItem) => (card.draft ? `${card.draft.id}:${card.card_id}` : card.card_id);

function useCardColumns(base: KnowledgeBaseDetail, type: CardType | undefined, { status, senders }: { status: boolean; senders: boolean }): DsTableColumn<CardListItem>[] {
  const { t } = useI18n();
  const timezone = useUserTimezone();
  const username = useAuth().session?.user?.username ?? "";
  // The way back from a waiting card leads to the same page of the list.
  const from = useLocation().search;
  const title: DsTableColumn<CardListItem> = {
    key: "title",
    header: t("react.knowledge.card", "Card"),
    sortable: true,
    cell: (card) => (
      <span className="fs-knowledge-badges">
        {card.draft
          ? <Link className="fs-link" state={{ from }} to={`${draftPath(base.id, card.draft.id)}?card=${encodeURIComponent(card.card_id)}`}>{card.title || t("react.knowledge.untitled", "Untitled")}</Link>
          : <Link className="fs-link" to={cardPath(base.id, card.card_id)}>{card.title}</Link>}
        {card.notices.map((notice) => <DsBadge key={notice} tone="orange">{noticeLabel(notice, t)}</DsBadge>)}
      </span>
    ),
  };
  const common: Record<string, DsTableColumn<CardListItem>> = {
    categories: { key: "categories", header: t("react.knowledge.category", "Category"), cell: (card) => card.categories.join(", ") || "—" },
    tags: { key: "tags", header: t("react.knowledge.tags", "Tags"), cell: (card) => card.tags.join(", ") || "—" },
    owner: { key: "owner", header: t("react.knowledge.owner", "Responsible person"), cell: (card) => card.owner_name || "—" },
    review_by: { key: "review_by", header: t("react.knowledge.review_by", "Check by"), sortable: true, cell: (card) => (card.review_by ? formatCalendarDay(card.review_by) : "—") },
    updated: { key: "updated", header: t("react.knowledge.updated", "Updated"), sortable: true, cell: (card) => formatUserDateTime(card.published_at, timezone) },
  };
  const typed: DsTableColumn<CardListItem> = { key: "entity_type", header: t("react.knowledge.entity_type", "Type"), cell: (card) => [card.standard?.name, card.entity_type].filter(Boolean).join(", ") || "—" };
  const own = new Map((type?.fields ?? []).map((field): [string, DsTableColumn<CardListItem>] => [
    `f.${field.key}`,
    { key: `f.${field.key}`, header: field.label, sortable: field.sort, align: field.kind === "number" ? "right" : undefined, cell: (card) => <FieldCell field={field} value={card.fields[field.key]} /> },
  ]));
  const first: DsTableColumn<CardListItem>[] = [
    title,
    ...(status ? [{ key: "state", header: t("react.knowledge.status", "Status"), cell: (card: CardListItem) => <CardStatus card={card} username={username} /> }] : []),
    ...(senders ? [{ key: "sender", header: t("react.knowledge.sent_by", "Sent by"), cell: (card: CardListItem) => (card.draft ? draftAuthor(card.draft, t) : "—") }] : []),
  ];
  if (!type) return [...first, ...(typeOptions(base).length ? [typed] : []), ...GENERAL_COLUMNS.map((name) => common[name])];
  return [...first, ...type.list.columns.map((name) => common[name] ?? own.get(name)).filter((column) => column !== undefined)];
}

/** Every card of the base, filtered and sorted on the server: the published ones and, for a
 * person who works on them, those that wait in drafts. Each type has its own columns and filters. */
export function CardTable({ base, linked, people, uploads, working }: Readonly<{
  base: KnowledgeBaseDetail;
  linked: LinkedTo | null;
  /** Only an administrator has them. */
  people: Person[];
  /** Drafts whose cards are decided about one by one; nothing until they are known. */
  uploads: DraftSummary[] | undefined;
  /** The person may write drafts, so the state of a card means something to them. */
  working: boolean;
}>) {
  const { t } = useI18n();
  const timezone = useUserTimezone();
  const publisher = usePermissions().has("knowledge.publish");
  const [params] = useSearchParams();
  const waiting = uploads ?? [];
  const upload = waiting.find((draft) => draft.id === params.get("upload"))?.id ?? "";
  const [arrivedFor] = useState(() => Boolean(params.get("upload")));
  const [selected, setSelected] = useState(NOTHING);
  const [asked, setAsked] = useState<Asked | null>(null);
  // Filters kept from another day would hide the linked cards someone just asked for.
  const location = useLocation();
  const requested = base.types.find(item => item.id === location.state?.cardType);
  const scope = linked ? "/linked" : requested ? "/by-type" : arrivedFor ? "/upload" : "";
  const [filters, setFilters] = useFilterState(`knowledge/cards/${base.id}${scope}`, stringFiltersSchema, requested ? { entity_type: requested.id } : {}, Boolean(scope));
  const type = base.types.find((item) => item.id === filters.entity_type);
  const types = typeOptions(base);
  const chosenType = types.some((item) => item.value === filters.entity_type) ? filters.entity_type : "";
  const [chosenSort, setSort] = useState<DsTableSort | null>(null);
  const sort = chosenSort ?? sortOf(type?.list.sort ?? "title");
  const columns = useCardColumns(base, type, { status: working, senders: waiting.length > 1 });
  const hints = useTagHints(base);
  const fields = filterFields(hints.base, type, type?.list.filters ?? GENERAL_FILTERS, people, t, hints.onSearch);
  const state = STATES.find((item) => item === filters.state) ?? "all";
  const request = { ...filterRequest(fields, filters), entity_type: chosenType, text: filters.text ?? "", ...(linked ? { linked_to: linked.card_id, link_kind: linked.kinds, link_hops: String(linked.hops) } : {}), ...(waiting.length ? { state, upload } : {}), sort: `${sort.direction === "desc" ? "-" : ""}${sort.key}` };
  const at = useServerPage();
  const query = useQuery({
    queryKey: ["knowledge", "base", base.id, "cards", request, at.page, at.perPage],
    queryFn: () => fetchCards(base.id, { ...request, limit: String(at.perPage), page: String(at.page) }),
    // Typing in the search and turning the page keep the last rows until the new ones arrive.
    placeholderData: (previous) => previous,
    enabled: uploads !== undefined,
  });
  const selectAll = useMutation({
    mutationFn: () => fetchWaitingCards(base.id, request),
    onSuccess: ({ cards }) => setSelected(new Map(cards.map((card) => [`${card.draft_id}:${card.card_id}`, card]))),
  });
  const rows = query.data?.cards ?? [];
  const total = query.data?.total ?? 0;
  // Other cards or another order start from the first page. What was chosen among the cards of
  // before is not decided about unseen.
  const change = (next: Parameters<typeof setFilters>[0]) => {
    setFilters(next);
    setSelected(NOTHING);
    at.go({ page: 1 });
  };
  const set = (key: string, value: string) => change((current) => ({ ...current, [key]: value }));
  const select = (keys: ReadonlySet<string>) => {
    const listed = new Map(rows.flatMap((card) => (card.draft ? [[rowKey(card), { card_id: card.card_id, title: card.title, draft_id: card.draft.id, draft_revision: card.draft.revision }] as const] : [])));
    setSelected(new Map([...keys].flatMap((key) => {
      const card = selected.get(key) ?? listed.get(key);
      return card ? [[key, card] as const] : [];
    })));
  };
  const all = query.data?.waiting ?? 0;
  const actions: DsBulkAction[] = [
    ...(all > selected.size ? [{ id: "all", label: t("react.knowledge.select_all", "Select all that wait ({count})", { count: all }) }] : []),
    publisher
      ? { id: "publish", label: t("react.knowledge.bulk_publish", "Publish selected") }
      : { id: "submit", label: t("react.knowledge.bulk_submit", "Send for review") },
    { id: "discard", label: t("react.knowledge.bulk_discard", "Discard selected"), variant: "danger" },
  ];
  return (
    <article className="fs-card fs-table-card fs-knowledge-table fs-knowledge-data">
      <header className="fs-card-header">
        <h2 className="fs-card-title">{t("react.knowledge.card_list", "List of cards")}</h2>
        <p className="fs-card-description">{waiting.length
          ? t("react.knowledge.card_list_waiting", "Cards that are not published yet are here too, and only people who may edit see them. Select them to decide about them.")
          : t("react.knowledge.card_list_detail", "Shows every card that fits the filters below. A question you ask above does not change it.")}</p>
      </header>
      <CardDecisions
        asked={asked}
        baseId={base.id}
        baseName={base.name}
        onClose={() => setAsked(null)}
        onDone={(left) => setSelected(new Map(left.map((card) => [`${card.draft_id}:${card.card_id}`, card])))}
      />
      <div className="fs-table-toolbar">
        {waiting.length ? (
          <DsSelect
            ariaLabel={t("react.knowledge.which_state", "Which status to show")}
            className="fs-knowledge-type-select"
            onChange={(value) => set("state", value)}
            options={[{ value: "all", label: t("react.knowledge.all_states", "All statuses") }, ...STATES.map((item) => ({ value: item, label: stateLabel(item, t) }))]}
            value={state}
          />
        ) : null}
        {waiting.length > 1 || upload ? (
          <DsSelect
            ariaLabel={t("react.knowledge.which_upload", "Who sent the cards and when")}
            className="fs-knowledge-type-select"
            onChange={(id) => {
              setSelected(NOTHING);
              at.go({ page: 1 }, { upload: id });
            }}
            options={[{ value: "", label: t("react.knowledge.all_uploads", "From everyone") }, ...waiting.map((draft) => ({ value: draft.id, label: uploadName(draft, t, timezone) }))]}
            value={upload}
          />
        ) : null}
        {types.length ? (
          <DsSelect
            ariaLabel={t("react.knowledge.which_cards", "Which cards to show")}
            className="fs-knowledge-type-select"
            onChange={(id) => {
              setSort(null);
              change((current) => withType(current, id));
            }}
            options={[{ value: "", label: t("react.knowledge.all_types", "All types") }, ...types]}
            value={chosenType}
          />
        ) : null}
        <AdvancedTableFilters fields={fields} onChange={set} onClear={() => change({ ...withType({}, chosenType), state })} values={filters} />
        <DsSearchInput
          aria-label={t("react.knowledge.filter_cards", "Filter cards by words in the title or text")}
          onValueChange={(value) => set("text", value)}
          placeholder={t("react.knowledge.filter_placeholder", "Words in the title or text")}
          value={filters.text ?? ""}
        />
        <span aria-live="polite" className="fs-knowledge-meta">{t("react.knowledge.card_total", "Cards: {count}", { count: total })}</span>
      </div>
      <DsTable
        ariaLabel={t("react.knowledge.cards", "Cards")}
        busy={query.isPending || query.isPlaceholderData}
        columns={columns}
        onSortChange={(next) => {
          setSort(next);
          at.go({ page: 1 });
        }}
        onSelectionChange={select}
        rowKey={rowKey}
        rows={rows}
        rowSelectable={(card) => Boolean(card.draft)}
        selectable={waiting.length > 0}
        selectedKeys={new Set(selected.keys())}
        selectionLabel={(card) => t("react.knowledge.select", "Select {name}", { name: card.title || t("react.knowledge.untitled", "Untitled") })}
        sort={sort}
        state={query.isSuccess && !rows.length ? <div className="fs-table-state"><strong>{t("react.knowledge.no_match", "No cards match")}</strong></div> : null}
      />
      {query.data ? <ServerPagination at={at} total={total} /> : null}
      {selectAll.isError ? <DsAlert title={errorText(selectAll.error, t)} tone="danger" /> : null}
      <BulkActionBar
        actions={actions}
        busy={asked !== null || selectAll.isPending}
        count={selected.size}
        onAction={(id) => (id === "all" ? selectAll.mutate() : setAsked({ what: id as Asked["what"], cards: [...selected.values()] }))}
        onClear={() => setSelected(NOTHING)}
      />
      {query.isError ? <DsAlert title={errorText(query.error, t)} tone="danger" /> : null}
    </article>
  );
}

type Withdrawn = { card_id: string; title: string; revision: number };

/** Unpublished cards. They can come back, or go for good. */
export function WithdrawnCards({ baseId, restorable }: Readonly<{ baseId: string; restorable: boolean }>) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const query = useQuery({ queryKey: ["knowledge", "base", baseId, "withdrawn"], queryFn: () => fetchWithdrawn(baseId) });
  const [erasing, setErasing] = useState<Withdrawn | null>(null);
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["knowledge"] });
  const restore = useMutation({ mutationFn: (card: Withdrawn) => restoreCard(baseId, card.card_id), onSuccess: refresh });
  const erase = useMutation({
    mutationFn: ({ card, withFiles }: { card: Withdrawn; withFiles: boolean }) => deleteCard(baseId, card.card_id, card.revision, withFiles),
    onSuccess: async () => {
      setErasing(null);
      await refresh();
    },
  });
  const cards = query.data?.cards ?? [];
  const paged = useTableRows(cards, baseId);
  if (!cards.length) return null;
  const title = t("react.knowledge.withdrawn", "Unpublished cards ({count})", { count: cards.length });
  const columns: DsTableColumn<Withdrawn>[] = [
    { key: "title", header: t("react.knowledge.card", "Card"), cell: (card) => <Link className="fs-link" to={`${cardPath(baseId, card.card_id)}/history`}>{card.title}</Link> },
    {
      key: "actions",
      header: "",
      ariaLabel: t("react.knowledge.actions", "Actions"),
      cell: (card) => (
        <span className="fs-knowledge-actions">
          {restorable ? <Button disabled={restore.isPending} onClick={() => restore.mutate(card)} size="sm" type="button" variant="secondary">{t("react.knowledge.publish_again", "Publish again")}</Button> : null}
          <Button onClick={() => setErasing(card)} size="sm" type="button" variant="ghost-danger">{t("react.knowledge.delete", "Delete")}</Button>
        </span>
      ),
    },
  ];
  return (
    <article className="fs-card fs-table-card fs-knowledge-table">
      <header className="fs-card-header"><h2 className="fs-card-title">{title}</h2></header>
      <DsTable ariaLabel={title} columns={columns} rowKey={(card) => card.card_id} rows={paged.items} />
      {paged.footerWhenLong}
      {restore.isError ? <DsAlert title={errorText(restore.error, t)} tone="danger" /> : null}
      <TrashCardDialog followed={!restorable} error={erase.isError ? errorText(erase.error, t) : ""} onCancel={() => setErasing(null)} onConfirm={(withFiles) => erasing && erase.mutate({ card: erasing, withFiles })} pending={erase.isPending} target={erasing ? { baseId, cardId: erasing.card_id } : null} title={erasing?.title ?? null} />
    </article>
  );
}

export function TrashCardDialog({
  title,
  pending,
  error,
  onCancel,
  onConfirm,
  target,
  followed = false,
}: Readonly<{ title: string | null; pending: boolean; error: string; onCancel: () => void; onConfirm: (withFiles: boolean) => void; target: { baseId: string; cardId: string } | null; followed?: boolean }>) {
  const { t } = useI18n();
  const [withFiles, setWithFiles] = useState(false);
  const query = useQuery({
    queryKey: ["knowledge", "base", target?.baseId, "card", target?.cardId, "files"],
    queryFn: () => fetchCardFiles(target?.baseId ?? "", target?.cardId ?? ""),
    enabled: Boolean(target),
  });
  const files = query.data?.files ?? [];
  const own = files.filter((file) => !file.other_cards);
  const shared = files.filter((file) => file.other_cards);
  return (
    <ConfirmActionDialog
      confirmLabel={t("react.knowledge.move_to_trash", "Move to Trash")}
      consequence={t("react.knowledge.trash_card_consequence", "The card goes to Trash with its history. It disappears from search, from lists and from old links at once.")}
      error={error}
      eyebrow={t("react.knowledge.title", "Knowledge Base")}
      irreversible={false}
      onCancel={onCancel}
      onConfirm={() => onConfirm(withFiles && own.length > 0)}
      open={title !== null}
      pending={pending}
      pendingLabel={t("react.knowledge.deleting", "Deleting…")}
      title={t("react.knowledge.delete_card_question", "Delete “{name}”?", { name: title ?? "" })}
    >
      {followed ? <p>{t("react.knowledge.trash_card_source", "While it is in Trash, the workflow leaves it alone. Once it is erased, the next run makes the card again, unless its record is deleted in the source too.")}</p> : null}
      <p>{t("react.knowledge.trash_detail", "An administrator can restore it from Trash as it was, or erase it for good. What stays in Trash too long is erased by itself.")}</p>
      {own.length ? (
        <DsCheckbox checked={withFiles} onChange={setWithFiles}>
          {t("react.knowledge.trash_card_files", "When it is erased, erase its documents too, they can hold the same personal data: {names}", { names: own.map((file) => file.name).join(", ") })}
        </DsCheckbox>
      ) : null}
      {shared.length ? (
        <p className="fs-field-helper">
          {t("react.knowledge.delete_card_shared", "These documents stay, because other cards need them: {names}", { names: shared.map((file) => `${file.name} (${file.other_cards})`).join(", ") })}
        </p>
      ) : null}
    </ConfirmActionDialog>
  );
}

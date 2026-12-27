import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Link } from "react-router";

import { appliedFilters } from "@/components/shared/applied-filters";
import { AdvancedTableFilters, DsAlert, DsBadge } from "@/components/shared/design-system";
import { Button } from "@/components/ui/button";
import { DsSearchInput } from "@/components/ui/search-input";
import { useI18n } from "@/lib/i18n/useI18n";
import { fetchBases, searchKnowledge, type KnowledgeBaseDetail, type LinkedTo, type SearchAnswer, type SearchHit } from "@/pages/knowledge-base/api";
import { FieldCell } from "@/pages/knowledge-base/card-fields";
import { filterRequest, searchFilterFields, useTagHints, withType, type FilterValues } from "@/pages/knowledge-base/card-filters";
import { errorText, noticeLabel } from "@/pages/knowledge-base/labels";
import "@/pages/knowledge-base/knowledge-base.css";
import { useLinkedText } from "@/pages/knowledge-base/linked-to";

/** What was asked and where, kept with its answer: the filters on the page may change afterwards. */
type Asked = { text: string; request: ReturnType<typeof filterRequest>; linked: LinkedTo | null; filters: string[] };

function Hit({ hit, showBase, onOpen }: Readonly<{ hit: SearchHit; showBase: boolean; onOpen?: () => void }>) {
  const { t } = useI18n();
  return (
    <li className="fs-knowledge-result">
      <span className="fs-knowledge-badges">
        <Link className="fs-link" onClick={onOpen} to={hit.path}>{hit.title}</Link>
        {hit.notices.map((notice) => <DsBadge key={notice} tone="orange">{noticeLabel(notice, t)}</DsBadge>)}
      </span>
      {showBase ? <span className="fs-knowledge-meta">{hit.base_name}</span> : null}
      {hit.columns.length ? (
        <span className="fs-knowledge-badges">
          {hit.columns.map((field) => <span className="fs-knowledge-meta" key={field.key}>{field.label}: <FieldCell field={field} value={field.value} /></span>)}
        </span>
      ) : null}
      <p>{hit.passage.text}</p>
    </li>
  );
}

/** What the results below answer, and which filters they were found with. */
function AnswerHeading({ asked, base }: Readonly<{ asked: Asked; base?: KnowledgeBaseDetail }>) {
  const { t } = useI18n();
  const linked = useLinkedText(base, asked.linked);
  const filters = [linked, ...asked.filters].filter(Boolean);
  return (
    <div className="fs-knowledge-result">
      <h3 className="text-sm font-semibold fs-ink-primary">{t("react.knowledge.answer_to", "Answer to “{question}”", { question: asked.text })}</h3>
      {base ? (
        <div aria-label={t("react.knowledge.answer_filters", "Filters of this answer:")} className="fs-knowledge-badges" role="group">
          <span className="fs-knowledge-meta">
            {filters.length ? t("react.knowledge.answer_filters", "Filters of this answer:") : t("react.knowledge.answer_no_filters", "This answer used no filters.")}
          </span>
          {filters.map((filter) => <DsBadge key={filter}>{filter}</DsBadge>)}
        </div>
      ) : null}
    </div>
  );
}

/** The same search ChatGPT and Claude use. It runs on Enter, not on every letter: a question
 * without an answer is kept for the administrator. Inside one base it can be narrowed. */
export function KnowledgeSearch({ base, linked = null }: Readonly<{ base?: KnowledgeBaseDetail; linked?: LinkedTo | null }>) {
  const { t } = useI18n();
  const [expanded, setExpanded] = useState(false);
  return (
    <div>
      <Button aria-expanded={expanded} onClick={() => setExpanded(!expanded)} size="sm" type="button" variant="secondary">
        {t("react.knowledge.search_label", "Ask the knowledge base")}
      </Button>
      {expanded && <SearchPanel base={base} linked={linked} />}
    </div>
  );
}

export function GlobalKnowledgeSearch({ initial, onOpen }: Readonly<{ initial: string; onOpen: () => void }>) {
  const { t } = useI18n();
  const [scope, setScope] = useState<string | null>(null);
  const [question, setQuestion] = useState(initial);
  const bases = useQuery({ queryKey: ["knowledge", "bases", false], queryFn: () => fetchBases() });
  return (
    <div className="fs-knowledge-global">
      <select aria-label={t("react.knowledge.base", "Knowledge base")} className="fs-input" onChange={(event) => setScope(event.target.value)} value={scope ?? ""}>
        <option value="">{t("react.knowledge.all_bases", "All bases")}</option>
        {bases.data?.bases.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
      </select>
      {bases.isError ? <DsAlert title={errorText(bases.error, t)} tone="danger" /> : null}
      {/* Another base starts a new search, and leaves the person in the list of bases. */}
      <SearchPanel focused={scope === null} initial={question} key={scope ?? ""} onOpen={onOpen} onQuery={setQuestion} scope={scope ?? ""} />
    </div>
  );
}

function SearchPanel({ base, linked = null, initial = "", focused = true, onOpen, onQuery, scope }: Readonly<{ focused?: boolean; base?: KnowledgeBaseDetail; linked?: LinkedTo | null; initial?: string; scope?: string; onQuery?: (value: string) => void; onOpen?: () => void }>) {
  const { t } = useI18n();
  const [query, setQuery] = useState(initial);
  const panel = useRef<HTMLElement>(null);
  const [focusing] = useState(focused);
  useEffect(() => { if (focusing) panel.current?.querySelector("input")?.focus(); }, [focusing]);
  const [filters, setFilters] = useState<FilterValues>({});
  const hints = useTagHints(base);
  const fields = base && hints.base ? searchFilterFields(hints.base, base.types.find((type) => type.id === filters.entity_type), t, hints.onSearch) : [];
  const search = useMutation<SearchAnswer, Error, Asked>({ mutationFn: (asked) => searchKnowledge(asked.text, base?.id ?? (scope || undefined), asked.request, asked.linked) });
  const ask = (text: string) => search.mutate({
    text,
    request: filterRequest(fields, filters),
    linked,
    filters: appliedFilters(fields, filters).map(({ item, labels }) => `${item.label} · ${labels.join(", ")}`),
  });
  const answer = search.data;
  const warned = (code: string) => answer?.warnings.some((warning) => warning.code === code);
  return (
    <section className="fs-card" ref={panel}>
      {base ? (
        <header className="fs-card-header">
          <h2 className="fs-card-title">{t("react.knowledge.search_label", "Ask the knowledge base")}</h2>
          <p className="fs-card-description">{t("react.knowledge.search_detail", "Finds the cards that answer your question.")}</p>
        </header>
      ) : null}
      <div className="fs-card-body">
        <form
          className="fs-knowledge-search"
          onSubmit={(event) => {
            event.preventDefault();
            if (query.trim()) ask(query.trim());
          }}
          role="search"
        >
          <DsSearchInput
            aria-label={t("react.knowledge.search_label", "Ask the knowledge base")}
            maxLength={500}
            onValueChange={(value) => {
              setQuery(value);
              onQuery?.(value);
              if (!value) search.reset();
            }}
            placeholder={t("react.knowledge.search_placeholder", "For example: can guests bring a dog?")}
            value={query}
          />
          <Button busy={search.isPending} busyLabel={t("react.knowledge.searching", "Searching…")} type="submit" variant="secondary">
            {t("react.knowledge.search", "Search")}
          </Button>
        </form>
        {fields.length ? (
          <div aria-label={t("react.knowledge.search_inside", "Search only inside")} className="fs-knowledge-badges" role="group">
            <span className="fs-knowledge-meta">{t("react.knowledge.search_inside", "Search only inside")}</span>
            <AdvancedTableFilters
              fields={fields}
              onChange={(key, value) => setFilters((current) => (key === "entity_type" ? withType(current, value) : { ...current, [key]: value }))}
              onClear={() => setFilters({})}
              values={filters}
            />
          </div>
        ) : null}
        {search.isError ? <DsAlert title={errorText(search.error, t)} tone="danger" /> : null}
        {answer && search.variables ? <AnswerHeading asked={search.variables} base={base} /> : null}
        {answer?.status === "not_found" && answer.narrowed ? (
          <DsAlert title={t("react.knowledge.nothing_found", "Nothing found")}>
            {t("react.knowledge.nothing_found_inside", "There is nothing about this in the part you chose. Remove the filters to search the whole knowledge base.")}
          </DsAlert>
        ) : null}
        {answer?.status === "not_found" && !answer.narrowed ? (
          <DsAlert title={t("react.knowledge.nothing_found", "Nothing found")}>
            {t("react.knowledge.nothing_found_detail", "The knowledge base has no answer yet. Administrators see this question and can add a card.")}
          </DsAlert>
        ) : null}
        {answer?.results.length ? (
          <ul aria-label={t("react.knowledge.results", "Search results")} className="fs-knowledge-results">
            {answer.results.map((hit) => <Hit hit={hit} key={hit.card_id} onOpen={onOpen} showBase={!base} />)}
          </ul>
        ) : null}
        {warned("semantic_unavailable") ? (
          <DsAlert title={t("react.knowledge.semantic_unavailable", "Search by meaning does not work now")} tone="warning">
            {t("react.knowledge.search_unavailable_detail", "Cards were found by words and links. An administrator can check the provider and its key in Settings, Chat Models.")}
          </DsAlert>
        ) : null}
        {warned("semantic_off") || warned("semantic_indexing") ? (
          <p className="fs-field-helper">{t("react.knowledge.words_only", "Search by meaning is not available for every card now, so cards were also found by words only.")}</p>
        ) : null}
      </div>
    </section>
  );
}

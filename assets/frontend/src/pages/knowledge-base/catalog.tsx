import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { Link, useNavigate } from "react-router";

import {
  AdvancedTableFilters,
  DsAlert,
  DsBadge,
  DsCheckbox,
  DsPageHeader,
  DsTable,
  PageContainer,
  type DsTableColumn,
} from "@/components/shared/design-system";
import { PageLoadingState } from "@/components/shared/page-loading-state";
import { Button } from "@/components/ui/button";
import { booleanFilterSchema, stringFiltersSchema } from "@/lib/filters/filter-schemas";
import { useFilterState } from "@/lib/filters/use-filter-state";
import { useTableRows } from "@/pages/knowledge-base/table-rows";
import { useI18n } from "@/lib/i18n/useI18n";
import { formatUserDateTime, useUserTimezone } from "@/lib/time/user-timezone";
import { ignoreAsyncResult } from "@/lib/utils/async";
import { fetchBases, type KnowledgeBase, type SearchState } from "@/pages/knowledge-base/api";
import { BaseFormDialog } from "@/pages/knowledge-base/base-form-dialog";
import { BASE_KINDS, audienceLabel, baseKindLabel, basePath, errorText, placeLabel, relationKindsPath, sitesPath } from "@/pages/knowledge-base/labels";
import { NameSearch } from "@/pages/knowledge-base/name-search";
import { matchesName } from "@/pages/knowledge-base/management-table";
import { KnowledgeSearch } from "@/pages/knowledge-base/search";

import "@/pages/knowledge-base/knowledge-base.css";

function ProviderSettingsLink() {
  const { t } = useI18n();
  return <Link className="fs-link" to="/settings/providers">{t("react.knowledge.open_provider_settings", "Open Chat Models")}</Link>;
}

function SearchStateNotice({ search }: Readonly<{ search: SearchState }>) {
  const { t } = useI18n();
  if (search.state === "off") {
    return (
      <DsAlert title={t("react.knowledge.semantic_off", "Search by meaning is off")}>
        {t("react.knowledge.semantic_off_detail", "Cards are found by words and links. To also find them by meaning, choose a provider for semantic search.")} <ProviderSettingsLink />
      </DsAlert>
    );
  }
  if (search.state === "unavailable") {
    return (
      <DsAlert title={t("react.knowledge.semantic_unavailable", "Search by meaning does not work now")} tone="warning">
        {t("react.knowledge.semantic_unavailable_detail", "Check the provider and its key. Until then cards are found by words and links.")} <ProviderSettingsLink />
      </DsAlert>
    );
  }
  return search.waiting ? <DsAlert title={t("react.knowledge.semantic_indexing", "New cards are being prepared for search by meaning.")} /> : null;
}

/** All knowledge bases the person can read, one search over them, and what waits for an administrator. */
export function KnowledgeCatalogPage() {
  const { t } = useI18n();
  const navigate = useNavigate();
  const timezone = useUserTimezone();
  const [archived, setArchived] = useFilterState("knowledge/archived", booleanFilterSchema, false);
  const [filters, setFilters] = useFilterState("knowledge/bases", stringFiltersSchema, {});
  const [search, setSearch] = useState("");
  const [creating, setCreating] = useState(false);
  const query = useQuery({ queryKey: ["knowledge", "bases", archived], queryFn: () => fetchBases(archived) });
  const manager = query.data?.search.can_manage ?? false;
  const bases = query.data?.bases ?? [];
  const placeKey = (base: KnowledgeBase) => `${base.belongs_to}:${base.place_id ?? ""}`;
  const placeNames = new Map(bases.map((base) => [placeKey(base), placeLabel(base, t)]));
  const fields = [
    { key: "kind", label: t("react.knowledge.what_it_holds", "What it holds"), options: BASE_KINDS.map((kind) => ({ value: kind, label: baseKindLabel(kind, t) })) },
    { key: "place", label: t("react.knowledge.belongs_to", "What it belongs to"), options: [...placeNames].map(([value, label]) => ({ value, label })) },
  ];
  // A place that no base has any more cannot be chosen, so it does not hide them all.
  const place = placeNames.has(filters.place ?? "") ? filters.place : "";
  const shown = bases.filter((base) => matchesName(base.name, search) && (!filters.kind || base.kind === filters.kind) && (!place || placeKey(base) === place));
  const paged = useTableRows(shown, [filters, search, archived]);
  if (query.isPending) return <PageLoadingState label={t("react.knowledge.loading_bases", "Opening Knowledge Base")} />;
  const columns: DsTableColumn<KnowledgeBase>[] = [
    {
      key: "name",
      header: t("react.knowledge.base_name", "Name"),
      cell: (base) => (
        <span className="fs-knowledge-badges">
          <Link className="fs-link" to={basePath(base.id)}>{base.name}</Link>
          {base.status === "archived" ? <DsBadge>{t("react.knowledge.archived", "Archived")}</DsBadge> : null}
          {base.read_only ? <DsBadge>{t("react.knowledge.from_extension", "From an extension")}</DsBadge> : null}
          {base.workflow_only ? <DsBadge>{t("react.knowledge.from_workflows", "Filled by workflows")}</DsBadge> : null}
          {base.warnings?.length ? <DsBadge tone="orange">{t("react.knowledge.needs_attention", "Needs attention")}</DsBadge> : null}
        </span>
      ),
    },
    { key: "kind", header: t("react.knowledge.what_it_holds", "What it holds"), cell: (base) => baseKindLabel(base.kind, t) },
    { key: "place", header: t("react.knowledge.belongs_to", "What it belongs to"), cell: (base) => placeLabel(base, t) },
    { key: "audience", header: t("react.knowledge.who_reads", "Who can read"), cell: (base) => audienceLabel(base.audience, t) },
    { key: "cards", header: t("react.knowledge.cards", "Cards"), align: "right", cell: (base) => base.card_count },
    { key: "owner", header: t("react.knowledge.owner", "Responsible person"), cell: (base) => base.owner_name || base.publisher || "—" },
    { key: "updated", header: t("react.knowledge.updated", "Updated"), cell: (base) => formatUserDateTime(base.updated_at, timezone) },
  ];
  const noMatch = <div className="fs-table-state"><strong>{t("react.knowledge.no_base_match", "No knowledge bases match")}</strong></div>;
  const empty = (
    <div className="fs-table-state">
      <strong>{t("react.knowledge.no_bases", "No knowledge bases yet")}</strong>
      <span>
        {manager
          ? t("react.knowledge.no_bases_admin", "Create one for prices, services or rules, and fill it with cards.")
          : t("react.knowledge.no_bases_reader", "An administrator has not opened a knowledge base for you yet.")}
      </span>
    </div>
  );
  return (
    <PageContainer className="fs-page-sections" width="wide">
      <DsPageHeader
        action={
          manager ? (
            <span className="fs-knowledge-actions">
              <Button asChild variant="secondary"><Link to={relationKindsPath}>{t("react.knowledge.relation_kinds", "Kinds of links")}</Link></Button>
              <Button asChild variant="secondary"><Link to={sitesPath}>{t("react.knowledge.sites", "API access")}</Link></Button>
              <Button onClick={() => setCreating(true)} type="button">
                <Plus aria-hidden="true" />
                {t("react.knowledge.new_base", "New knowledge base")}
              </Button>
            </span>
          ) : undefined
        }
        description={t("react.knowledge.description", "Prices, services and rules of your company in one place. ChatGPT, Claude and the workflow builder read the same cards.")}
        eyebrow={t("shell.nav.main", "Main")}
        title={t("react.knowledge.title", "Knowledge Base")}
      />
      {query.isError ? <DsAlert title={errorText(query.error, t)} tone="danger" /> : null}
      {manager && query.data ? <SearchStateNotice search={query.data.search} /> : null}
      {bases.length ? <KnowledgeSearch /> : null}
      <article className="fs-card fs-table-card fs-knowledge-table fs-knowledge-data">
        {manager || bases.length ? (
          <div className="fs-table-toolbar">
            {bases.length ? <AdvancedTableFilters fields={fields} onChange={(key, value) => setFilters((current) => ({ ...current, [key]: value }))} onClear={() => setFilters({})} values={{ ...filters, place }} /> : null}
            {manager ? <DsCheckbox checked={archived} onChange={setArchived}>{t("react.knowledge.show_archived", "Show archived")}</DsCheckbox> : null}
            <NameSearch onChange={setSearch} value={search} />
          </div>
        ) : null}
        <DsTable
          ariaLabel={t("react.knowledge.bases", "Knowledge bases")}
          columns={columns}
          rowKey={(base) => base.id}
          rows={paged.items}
          state={shown.length || query.isError ? null : bases.length ? noMatch : empty}
        />
        {paged.footer}
      </article>
      {creating && query.data ? (
        <BaseFormDialog
          onClose={() => setCreating(false)}
          onSaved={(base) => ignoreAsyncResult(navigate(basePath(base.id)))}
          people={query.data.people}
          places={query.data.places}
          search={query.data.search}
        />
      ) : null}
    </PageContainer>
  );
}

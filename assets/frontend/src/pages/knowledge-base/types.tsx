import { Plus } from "lucide-react";
import { Link, useNavigate } from "react-router";

import { DsPageHeader, DsTable, PageContainer, type DsTableColumn } from "@/components/shared/design-system";
import { Button } from "@/components/ui/button";
import { useTableRows } from "@/pages/knowledge-base/table-rows";
import { useI18n } from "@/lib/i18n/useI18n";
import { ignoreAsyncResult } from "@/lib/utils/async";
import type { ManagementBase } from "@/pages/knowledge-base/api";
import { DeleteTypeAction } from "@/pages/knowledge-base/delete-type-action";
import { basePath, typePath, typesPath } from "@/pages/knowledge-base/labels";
import { matchesName, useStructureTable } from "@/pages/knowledge-base/management-table";
import { allTaxonomies, taxonomyName, usesTaxonomy } from "@/pages/knowledge-base/taxonomy-scope";

type TypeRow = ManagementBase["types"][number] & { base: ManagementBase };

export function KnowledgeTypesPage({ bases }: Readonly<{ bases: ManagementBase[] }>) {
  const { t } = useI18n();
  const navigate = useNavigate();
  const table = useStructureTable(bases, "types");
  const title = t("react.knowledge.types", "Entity types");
  const rows = table.visible.flatMap(base => base.types.filter(type => matchesName(type.name, table.search)).map(type => ({ ...type, base })));
  const taxonomies = allTaxonomies(bases);
  const paged = useTableRows(rows, [table.baseId, table.filters, table.search]);
  const scoped = table.baseId ? table.visible[0] : undefined;
  const empty = scoped && !scoped.types.length ? <div className="fs-table-state">
    <strong>{t("react.knowledge.empty_types_base", "No entity types in {name} yet", { name: scoped.name })}</strong>
    <p>{t("react.knowledge.empty_types_detail", "Cards can use the standard fields without a type. Create a type for custom fields or specific taxonomies.")}</p>
    <Link className="fs-link" to={basePath(scoped.id) + "/taxonomies"}>{t("react.knowledge.taxonomies", "Taxonomies")}</Link>
  </div> : table.empty;
  const columns: DsTableColumn<TypeRow>[] = [
    { key: "name", header: t("react.knowledge.base_name", "Name"), cell: (type) => type.base.read_only ? type.name : <Link className="fs-link" to={typePath(type.base.id, type.id)}>{type.name}</Link> },
    { key: "base", header: t("react.knowledge.base", "Knowledge base"), cell: ({ base }) => <Link className="fs-link" to={basePath(base.id)}>{base.name}</Link> },
    { key: "fields", header: t("react.knowledge.fields", "Fields"), cell: (type) => type.fields.map((field) => field.label).join(", ") || "—" },
    { key: "taxonomies", header: t("react.knowledge.taxonomies", "Taxonomies"), cell: (type) => taxonomies
      .filter((item) => usesTaxonomy(item, type.base.id, type.id))
      .map(({ group }) => taxonomyName(group, t)).join(", ") || "—" },
    { key: "cards", header: t("react.knowledge.cards", "Cards"), align: "right", cell: (type) => type.card_count },
    { key: "actions", header: "", ariaLabel: t("react.knowledge.actions", "Actions"), align: "right", cell: type => type.base.read_only ? null : <DeleteTypeAction base={type.base} compact linked={taxonomies.some(({ group }) => group.type_ids.includes(type.id))} type={type} /> },
  ];
  return (
    <PageContainer className="fs-page-sections" width="wide">
      <DsPageHeader
        action={<Button disabled={!table.canCreate} onClick={() => table.create(base => ignoreAsyncResult(navigate(`${typesPath(base.id)}/new`)))} type="button"><Plus aria-hidden="true" />{t("react.knowledge.new_type", "New type")}</Button>}
        description={t("react.knowledge.types_detail", "A type gives its cards their own fields and their own list. For example, a supplier has a city and a contract end date, and a product has a price.")}
        eyebrow={scoped?.name ?? t("react.knowledge.title", "Knowledge Base")}
        title={title}
      />
      <article className="fs-card fs-table-card fs-knowledge-table fs-knowledge-data">
        {table.toolbar}
        <DsTable ariaLabel={title} columns={columns} rowKey={(type) => type.id} rows={paged.items} state={rows.length ? null : empty} />
        {paged.footer}
      </article>
      {table.chooser}
    </PageContainer>
  );
}

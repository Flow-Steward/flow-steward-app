import { useState } from "react";
import { ArrowLeft, CornerDownRight, Plus, Trash2 } from "lucide-react";
import { Link, useLocation } from "react-router";

import { DsPageHeader, DsTable, PageContainer, type DsTableColumn } from "@/components/shared/design-system";
import { Button } from "@/components/ui/button";
import { IconButton } from "@/components/ui/icon-button";
import { useI18n } from "@/lib/i18n/useI18n";
import type { ManagementBase, Taxonomy, TermChange } from "@/pages/knowledge-base/api";
import { matchesName } from "@/pages/knowledge-base/management-table";
import { NameSearch } from "@/pages/knowledge-base/name-search";
import { useTableRows } from "@/pages/knowledge-base/table-rows";

type Props = {
  base: ManagementBase;
  group?: Taxonomy;
  name: string;
  terms: string[];
  typeNames: string;
  onEdit: () => void;
  onChange: (change: TermChange) => void;
};

// Compare path segments so siblings stay together even when another root shares a prefix.
function comparePaths(a: string, b: string) {
  const left = a.split(" / ");
  const right = b.split(" / ");
  for (let i = 0; i < Math.min(left.length, right.length); i++) {
    const order = left[i].localeCompare(right[i]);
    if (order) return order;
  }
  return left.length - right.length;
}

export function TaxonomyEntries({ base, group, name, terms, typeNames, onEdit, onChange }: Readonly<Props>) {
  const { t } = useI18n();
  const { pathname } = useLocation();
  const [search, setSearch] = useState("");
  const kind = group ? "category" : "tag";
  const entries = terms.filter(term => matchesName(term, search))
    .sort(group ? comparePaths : (a, b) => a.localeCompare(b));
  const paged = useTableRows(entries, search);
  const title = group ? t("react.knowledge.new_category", "New category") : t("react.knowledge.new_tag", "New tag");
  const add = (parent = "") => onChange({ kind, group_id: group?.id, name: parent ? parent + " / " : "" });
  const columns: DsTableColumn<string>[] = [
    { key: "name", header: t("react.knowledge.base_name", "Name"), cell: term => {
      const parts = group ? term.split(" / ") : [term];
      const label = parts.at(-1);
      return <span className="fs-knowledge-badges">
        {parts.length > 1 && <CornerDownRight aria-hidden="true" size={14} />}
        {base.read_only ? label : <button className="fs-link" type="button" aria-label={t("react.knowledge.rename_term", "Rename {name}", { name: term })}
          onClick={() => onChange({ kind, group_id: group?.id, name: term, old: term })}>{label}</button>}
      </span>;
    } },
  ];
  if (group) columns.push({ key: "parent", header: t("react.knowledge.parent", "Parent category"),
    cell: term => term.split(" / ").slice(0, -1).join(" / ") || "—" });
  if (!base.read_only) columns.push({
    key: "actions", header: "", ariaLabel: t("react.knowledge.actions", "Actions"), align: "right",
    cell: term => <>
      {group && <IconButton tooltipInViewport icon={Plus} size="small"
        label={t("react.knowledge.add_child", "Add subcategory under {name}", { name: term })} onClick={() => add(term)} />}
      <IconButton tooltipInViewport icon={Trash2} label={t("react.knowledge.delete_named_term", "Delete {name}", { name: term })}
        onClick={() => onChange({ kind, group_id: group?.id, name: term, operation: "delete" })} size="small" />
    </>,
  });
  const empty = terms.length ? t("react.knowledge.no_rows", "No matching entries") : group
    ? t("react.knowledge.empty_tree", "No categories yet") : t("react.knowledge.empty_tags", "No tags yet");
  return <PageContainer className="fs-page-sections" width="wide">
    <Link className="fs-link fs-knowledge-badges" to={pathname}><ArrowLeft aria-hidden="true" size={14} />{t("react.knowledge.taxonomies", "Taxonomies")}</Link>
    <DsPageHeader eyebrow={base.name} title={name}
      description={group ? t("react.knowledge.taxonomy_applies", "Entity types for this taxonomy: {types}", { types: typeNames })
        : t("react.knowledge.shared_tags_hint", "Cards of any type in this knowledge base can have multiple tags.")}
      action={!base.read_only && <span className="fs-knowledge-actions">
        {group && <Button onClick={onEdit} type="button" variant="secondary">{t("react.knowledge.edit_taxonomy", "Edit taxonomy")}</Button>}
        <Button onClick={() => add()} type="button"><Plus aria-hidden="true" />{title}</Button>
      </span>}
    />
    <article className="fs-card fs-table-card fs-knowledge-table fs-knowledge-data">
      <div className="fs-table-toolbar">
        <strong>{group ? t("react.knowledge.categories", "Categories") : t("react.knowledge.tags", "Tags")}</strong>
        <NameSearch value={search} onChange={setSearch} />
      </div>
      <DsTable ariaLabel={name} columns={columns} rowKey={term => term} rows={paged.items}
        state={entries.length ? null : <div className="fs-table-state"><strong>{empty}</strong></div>} />
      {paged.footer}
    </article>
  </PageContainer>;
}

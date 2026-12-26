import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { Link, useParams } from "react-router";

import { DsAlert, DsDialog, DsPageHeader, DsSelect, DsTable, MultiCombobox, PageContainer, type DsTableColumn } from "@/components/shared/design-system";
import { Button } from "@/components/ui/button";
import { useTableRows } from "@/pages/knowledge-base/table-rows";
import { useI18n } from "@/lib/i18n/useI18n";
import { changeTaxonomy, type ManagementBase, type Taxonomy, type TermChange } from "@/pages/knowledge-base/api";
import { categoryTypes } from "@/pages/knowledge-base/card-filters";
import { basePath, errorText } from "@/pages/knowledge-base/labels";

import { matchesName, useStructureTable } from "@/pages/knowledge-base/management-table";

type Edit = TermChange & { revision: number };

function TermDialog({ base, edit, close }: Readonly<{ base: ManagementBase; edit: Edit; close: () => void }>) {
  const { t } = useI18n();
  const client = useQueryClient();
  const category = edit.kind === "category";
  const group = edit.kind === "group";
  const parts = category ? edit.name.split(" / ") : [edit.name];
  const [name, setName] = useState(parts.at(-1) ?? "");
  const [parent, setParent] = useState(parts.slice(0, -1).join(" / "));
  const [types, setTypes] = useState(edit.type_ids ?? []);
  const [groupId, setGroupId] = useState(edit.group_id);
  const terms = base.taxonomy.groups.find((item) => item.id === groupId)?.terms ?? [];
  const save = useMutation({
    mutationFn: () => {
      const { revision, ...change } = edit;
      return changeTaxonomy(base.id, revision, { ...change, group_id: groupId, name: [parent, name.trim()].filter(Boolean).join(" / "), ...(group ? { type_ids: types } : {}) });
    },
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ["knowledge"] });
      close();
    },
  });
  const title = group ? t("react.knowledge.taxonomy", "Taxonomy") : category ? t("react.knowledge.category", "Category") : t("react.knowledge.tag", "Tag");
  const all = t("react.knowledge.all_types", "All types");
  const invalid = !name.trim() || (category && name.includes("/")) || (parent ? parent.length + 3 : 0) + name.trim().length > 200;
  return (
    <DsDialog
      description=""
      eyebrow={base.name}
      footer={<>
        <Button disabled={save.isPending} onClick={close} type="button" variant="secondary">{t("react.knowledge.cancel", "Cancel")}</Button>
        <Button disabled={invalid || save.isPending} form="knowledge-term" type="submit">{t("react.knowledge.save_term", "Save")}</Button>
      </>}
      onClose={() => { if (!save.isPending) close(); }}
      open
      title={title}
    >
      <form className="fs-dialog-form" id="knowledge-term" onSubmit={(event) => { event.preventDefault(); if (!invalid && !save.isPending) save.mutate(); }}>
        {save.isError ? <DsAlert title={errorText(save.error, t)} tone="danger" /> : null}
        {category && !edit.old && base.taxonomy.groups.length > 1 && <div className="fs-field">
          <span className="fs-field-label">{t("react.knowledge.taxonomy", "Taxonomy")}</span>
          <DsSelect ariaLabel={t("react.knowledge.taxonomy", "Taxonomy")} onChange={id => { setGroupId(id); setParent(""); }}
            options={base.taxonomy.groups.map(item => ({ value: item.id, label: item.name || t("react.knowledge.categories", "Categories") }))} value={groupId ?? ""} />
        </div>}
        <label className="fs-field">
          <span className="fs-field-label">{t("react.knowledge.base_name", "Name")}</span>
          <input className="fs-input" maxLength={200} onChange={(event) => setName(event.target.value)} required value={name} />
        </label>
        {category && <div className="fs-field">
          <span className="fs-field-label">{t("react.knowledge.parent", "Parent category")}</span>
          <DsSelect ariaLabel={t("react.knowledge.parent", "Parent category")} onChange={setParent} options={[
            { value: "", label: t("react.knowledge.no_parent", "Top level") },
            ...terms.filter((term) => !edit.old || (term !== edit.old && !term.startsWith(edit.old + " / "))).map((term) => ({ label: term, value: term })),
          ]} value={parent} />
          {name.includes("/") && <span className="fs-field-helper">{t("react.knowledge.parent_hint", "Choose the parent above and enter just one name.")}</span>}
        </div>}
        {group && <div className="fs-field">
          <span className="fs-field-label">{t("react.knowledge.types", "Entity types")}</span>
          <MultiCombobox ariaLabel={t("react.knowledge.types", "Entity types")} onChange={setTypes} options={base.types.map((type) => ({ value: type.id, label: type.name }))} placeholder={all} selected={types} />
          <span className="fs-field-helper">{t("react.knowledge.types_hint", "Leave empty for all types, including future types and cards without a type.")}</span>
        </div>}
        {edit.old && <p className="fs-field-helper">{t("react.knowledge.rename_hint", "This updates the term on all current cards and drafts in this base. Earlier revisions keep the old name.")}</p>}
      </form>
    </DsDialog>
  );
}

type TermRow = { base: ManagementBase; group?: Taxonomy; name: string; kind: "category" | "tag"; ids: string[]; empty?: boolean };

function rowsFor(base: ManagementBase): TermRow[] {
  const rows: TermRow[] = [];
  for (const group of base.taxonomy.groups) {
    // Named taxonomies must be editable even before their first category is added.
    if (!group.terms.length && (group.name || group.type_ids.length)) rows.push({ base, group, kind: "category", name: group.name, ids: group.type_ids, empty: true });
    for (const name of [...group.terms].sort((a,b) => a.localeCompare(b))) rows.push({ base, group, kind: "category", name, ids: categoryTypes(group, name) });
  }
  for (const name of [...base.taxonomy.tags].sort((a,b) => a.localeCompare(b))) rows.push({ base, kind: "tag", name, ids: [] });
  return rows;
}

export function TaxonomiesPage({ bases }: Readonly<{ bases: ManagementBase[] }>) {
  const { t } = useI18n();
  const [editing, setEditing] = useState<{ base: ManagementBase; edit: Edit } | null>(null);
  const title = t("react.knowledge.taxonomies", "Taxonomies");
  const labels = { category: t("react.knowledge.category", "Category"), tag: t("react.knowledge.tag", "Tag") };
  const groupName = (group: Taxonomy) => group.name || t("react.knowledge.categories", "Categories");
  const types = t("react.knowledge.types", "Entity types");
  const kindLabel = t("react.knowledge.entity_type", "Type");
  const { baseId } = useParams();
  const noType = t("react.knowledge.no_type", "No type");
  const scope = bases.filter(base => !baseId || base.id === baseId);
  const options = scope.flatMap(base => base.types.map(type => ({ label: type.name, description: base.name, value: type.id })));
  const table = useStructureTable(bases, "taxonomies", [
    { key: "kind", label: kindLabel, options: Object.entries(labels).map(([value,label]) => ({ value, label })) },
    { key: "type", label: types, options: [...options, { label: noType, value: "untyped" }] },
  ]);
  const { kind, type } = table.filters;
  const rows = table.visible.flatMap(rowsFor).filter(row => {
    if (kind && row.kind !== kind) return false;
    if (type && type !== "untyped" && !row.base.types.some(item => item.id === type)) return false;
    if (type && row.ids.length && !row.ids.includes(type === "untyped" ? "" : type)) return false;
    return matchesName(row.name, table.search) || (row.group && matchesName(groupName(row.group), table.search));
  });
  const edit = (base: ManagementBase, change: TermChange) => setEditing({ base, edit: { ...change, revision: base.taxonomy.revision } });
  const editGroup = (base: ManagementBase, group: Taxonomy) => edit(base, { kind: "group", group_id: group.id, name: groupName(group), type_ids: group.type_ids });
  const paged = useTableRows(rows, [table.baseId, table.filters, table.search]);
  const columns: DsTableColumn<TermRow>[] = [
    { key: "name", header: t("react.knowledge.base_name", "Name"), cell: ({ base, group, name, kind: termKind, empty }) =>
      empty ? <span className="fs-knowledge-meta">{t("react.knowledge.empty_tree", "No categories yet")}</span> : base.read_only ? name : (
        <button aria-label={t("react.knowledge.rename_term", "Rename {name}", { name })} className="fs-link" onClick={() => edit(base, { kind: termKind, name, old: name, group_id: group?.id })} type="button">{name}</button>
      ) },
    { key: "kind", header: kindLabel, cell: row => labels[row.kind] },
    { key: "taxonomy", header: t("react.knowledge.taxonomy", "Taxonomy"), cell: ({ base, group }) => {
      if (!group) return t("react.knowledge.tags", "Tags");
      return base.read_only ? groupName(group) : <button className="fs-link" onClick={() => editGroup(base, group)} title={t("react.knowledge.edit_taxonomy", "Edit taxonomy")} type="button">{groupName(group)}</button>;
    } },
    { key: "types", header: types, cell: ({ base, group, ids }) => {
      if (!ids.length) return t("react.knowledge.all_types", "All types");
      const names = ids.map(id => id ? base.types.find(item => item.id === id)?.name ?? "—" : noType).join(", ");
      return group?.type_ids.length ? names : <span>{names} <span className="fs-knowledge-meta">({t("react.knowledge.from_cards", "from cards")})</span></span>;
    } },
    { key: "base", header: t("react.knowledge.base", "Knowledge base"), cell: ({ base }) => <Link className="fs-link" to={basePath(base.id)}>{base.name}</Link> },
  ];
  const add = (termKind: TermChange["kind"]) => table.create(base => edit(base, {
    kind: termKind, name: "", group_id: termKind === "category" ? base.taxonomy.groups[0]?.id : undefined,
  }));
  return (
    <PageContainer className="fs-page-sections" width="wide">
      <DsPageHeader
        action={<span className="fs-knowledge-actions">
          <Button disabled={!table.canCreate} onClick={() => add("group")} type="button" variant="secondary"><Plus aria-hidden="true" />{t("react.knowledge.new_taxonomy", "New taxonomy")}</Button>
          <Button disabled={!table.canCreate} onClick={() => add("tag")} type="button" variant="secondary"><Plus aria-hidden="true" />{t("react.knowledge.new_tag", "New tag")}</Button>
          <Button disabled={!table.canCreate} onClick={() => add("category")} type="button"><Plus aria-hidden="true" />{t("react.knowledge.new_category", "New category")}</Button>
        </span>}
        description={t("react.knowledge.taxonomy_hint", "Categories form trees. Tags are shared across the base. “From cards” shows usage in published cards until you assign types to the taxonomy.")}
        eyebrow={t("react.knowledge.title", "Knowledge Base")}
        title={title}
      />
      <article className="fs-card fs-table-card fs-knowledge-table fs-knowledge-data">
        {table.toolbar}
        <DsTable ariaLabel={title} columns={columns} rowKey={row => JSON.stringify([row.base.id, row.group?.id, row.kind, row.name, row.empty])} rows={paged.items} state={rows.length ? null : table.empty} />
        {paged.footer}
      </article>
      {table.chooser}
      {editing && <TermDialog base={editing.base} close={() => setEditing(null)} edit={editing.edit} />}
    </PageContainer>
  );
}

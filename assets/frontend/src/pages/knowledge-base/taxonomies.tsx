import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Pencil, Plus, Trash2 } from "lucide-react";
import { Link, useParams, useSearchParams } from "react-router";

import { DsAlert, DsDialog, DsPageHeader, DsSelect, DsTable, MultiCombobox, PageContainer, type DsTableColumn } from "@/components/shared/design-system";
import { Button } from "@/components/ui/button";
import { useTableRows } from "@/pages/knowledge-base/table-rows";
import { useI18n } from "@/lib/i18n/useI18n";
import { changeTaxonomy, createType, type CardType, type ManagementBase, type Taxonomy, type TermChange } from "@/pages/knowledge-base/api";
import { IconButton } from "@/components/ui/icon-button";
import { ConfirmActionDialog } from "@/components/shared/confirm-action-dialog";
import { basePath, errorText, fieldProblems } from "@/pages/knowledge-base/labels";

import { TaxonomyEntries } from "@/pages/knowledge-base/taxonomy-entries";
import { matchesName, useStructureTable } from "@/pages/knowledge-base/management-table";

type Edit = TermChange & { revision: number };

function CreateTaxonomyType({ base, onCancel, onCreated }: Readonly<{
  base: ManagementBase;
  onCancel: () => void;
  onCreated: (type: CardType) => void;
}>) {
  const { t } = useI18n();
  const client = useQueryClient();
  const [name, setName] = useState("");
  const create = useMutation({
    mutationFn: () => createType(base.id, { name: name.trim(), fields: [], list: null }),
    onSuccess: async type => {
      await client.invalidateQueries({ queryKey: ["knowledge"] });
      onCreated(type);
    },
  });
  const problem = fieldProblems(create.error)[0];
  const error = problem?.code === "duplicate" ? t("react.knowledge.problem_duplicate", "This name is already used.")
    : problem?.message || errorText(create.error, t);
  return <DsDialog open busy={create.isPending} onClose={onCancel} eyebrow={base.name}
    title={t("react.knowledge.new_type", "New type")}
    description={t("react.knowledge.quick_type_hint", "Creating a type saves it in this knowledge base even if you cancel the taxonomy. You can add fields later in Entity types.")}
    footer={<>
      <Button disabled={create.isPending} type="button" variant="secondary" onClick={onCancel}>{t("react.knowledge.cancel", "Cancel")}</Button>
      <Button busy={create.isPending} busyLabel={t("react.knowledge.saving", "Saving…")} disabled={!name.trim()} form="knowledge-new-type" type="submit">
        {t("react.knowledge.create_select_type", "Create and select")}
      </Button>
    </>}>
    <form className="fs-dialog-form" id="knowledge-new-type" onSubmit={event => {
      event.preventDefault();
      if (name.trim() && !create.isPending) create.mutate();
    }}>
      <label className="fs-field">
        <span className="fs-field-label">{t("react.knowledge.type_name", "Type name")}</span>
        <input className="fs-input" maxLength={200} required value={name} disabled={create.isPending}
          onChange={event => { setName(event.target.value); if (create.isError) create.reset(); }} />
      </label>
      {create.isError && <DsAlert title={error} tone="danger" />}
    </form>
  </DsDialog>;
}

function TermDialog({ base, edit, close, onCreated }: Readonly<{ base: ManagementBase; edit: Edit; close: () => void; onCreated: (id: string) => void }>) {
  const { t } = useI18n();
  const client = useQueryClient();
  const category = edit.kind === "category";
  const group = edit.kind === "group";
  const parts = category ? edit.name.split(" / ") : [edit.name];
  const [name, setName] = useState(parts.at(-1) ?? "");
  const [parent, setParent] = useState(parts.slice(0, -1).join(" / "));
  const [types, setTypes] = useState(edit.type_ids ?? []);
  const [addingType, setAddingType] = useState(false);
  const [availableTypes, setAvailableTypes] = useState(base.types);
  const [groupId, setGroupId] = useState(edit.group_id);
  const selectedGroup = base.taxonomy.groups.find((item) => item.id === groupId);
  const terms = selectedGroup?.terms ?? [];
  const [deleting, setDeleting] = useState(edit.operation === "delete");
  const save = useMutation({
    mutationFn: () => {
      const { revision, ...change } = edit;
      if (deleting) return changeTaxonomy(base.id, revision, {
        kind: edit.kind, group_id: edit.group_id, name: edit.name, operation: "delete",
      });
      const move = category && edit.old && groupId !== edit.group_id;
      return changeTaxonomy(base.id, revision, {
        ...change, ...(move ? { target_group_id: groupId } : { group_id: groupId }),
        name: [parent, name.trim()].filter(Boolean).join(" / "), ...(group ? { type_ids: types } : {}),
      });
    },
    onSuccess: async result => {
      const created = group && !edit.group_id ? result.groups.find(item => !base.taxonomy.groups.some(previous => previous.id === item.id)) : undefined;
      await client.invalidateQueries({ queryKey: ["knowledge"] });
      close();
      if (created) onCreated(created.id);
    },
  });
  if (addingType) return <CreateTaxonomyType base={base} onCancel={() => setAddingType(false)} onCreated={type => {
    setAvailableTypes(current => [...current, type]);
    setTypes(current => [...current, type.id]);
    setAddingType(false);
  }} />;
  const title = group ? edit.group_id ? t("react.knowledge.edit_taxonomy", "Edit taxonomy") : t("react.knowledge.new_taxonomy", "New taxonomy") : category ? t("react.knowledge.category", "Category") : t("react.knowledge.tag", "Tag");
  const all = t("react.knowledge.all_types", "All types");
  const removeTitle = group ? t("react.knowledge.delete_taxonomy", "Delete taxonomy")
    : category ? t("react.knowledge.delete_category", "Delete category") : t("react.knowledge.delete_tag", "Delete tag");
  if (deleting) {
    const affected = group ? terms : category ? terms.filter(term => term === edit.name || term.startsWith(edit.name + " / ")) : [];
    return <ConfirmActionDialog
      open eyebrow={base.name} title={t("react.knowledge.remove_term", "Delete “{name}”?", { name: edit.name })}
      consequence={group ? t("react.knowledge.remove_tree", "This removes the taxonomy and all its categories ({count}).", { count: affected.length })
        : category ? t("react.knowledge.remove_branch", "This removes the category and its subcategories ({count} in total).", { count: affected.length })
          : t("react.knowledge.remove_tag", "This removes the tag from this knowledge base.")}
      objects={affected} confirmLabel={removeTitle} pendingLabel={t("react.knowledge.deleting", "Deleting…")}
      error={save.isError ? errorText(save.error, t) : ""} pending={save.isPending}
      onCancel={() => { if (edit.operation === "delete") close(); else { save.reset(); setDeleting(false); } }}
      onConfirm={() => save.mutate()} />;
  }
  const invalid = !name.trim() || (category && name.includes("/")) || (parent ? parent.length + 3 : 0) + name.trim().length > 200;
  return (
    <DsDialog
      description={group && !edit.group_id && availableTypes.length ? t("react.knowledge.new_taxonomy_hint", "Name the category tree and choose the entity types that can use it. You can add categories after saving.") : ""}
      eyebrow={category && !edit.old ? [base.name, selectedGroup?.name || t("react.knowledge.categories", "Categories")].join(" · ") : base.name}
      footer={<>
        {group && edit.group_id && <Button disabled={save.isPending} type="button" variant="ghost-danger" onClick={() => { save.reset(); setDeleting(true); }}><Trash2 aria-hidden="true" />{removeTitle}</Button>}
        <Button disabled={save.isPending} onClick={close} type="button" variant="secondary">{t("react.knowledge.cancel", "Cancel")}</Button>
        <Button disabled={invalid || save.isPending} form="knowledge-term" type="submit">{t("react.knowledge.save_term", "Save")}</Button>
      </>}
      onClose={() => { if (!save.isPending) close(); }}
      open
      title={title}
    >
      <form className="fs-dialog-form" id="knowledge-term" onSubmit={(event) => { event.preventDefault(); if (!invalid && !save.isPending) save.mutate(); }}>
        {save.isError ? <DsAlert title={errorText(save.error, t)} tone="danger" /> : null}
        {category && edit.old && base.taxonomy.groups.length > 1 && <div className="fs-field">
          <span className="fs-field-label">{t("react.knowledge.taxonomy", "Taxonomy")}</span>
          <DsSelect ariaLabel={t("react.knowledge.taxonomy", "Taxonomy")} onChange={id => { setGroupId(id); setParent(""); }}
            options={base.taxonomy.groups.map(item => ({ value: item.id, label: item.name || t("react.knowledge.categories", "Categories") }))} value={groupId ?? ""} />
        </div>}
        <label className="fs-field">
          <span className="fs-field-label">{t("react.knowledge.base_name", "Name")}</span>
          <input className="fs-input" maxLength={200} onChange={(event) => setName(event.target.value)} required value={name} />
        </label>
        {category && selectedGroup && <p className="fs-field-helper">
          {t("react.knowledge.taxonomy_applies", "Entity types for this taxonomy: {types}", { types: selectedGroup.type_ids.length
            ? base.types.filter(type => selectedGroup.type_ids.includes(type.id)).map(type => type.name).join(", ") : all })}
        </p>}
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
          {availableTypes.length ? <>
            <span className="fs-field-helper">{t("react.knowledge.taxonomy_scope", "Applies to all current and future categories in this taxonomy.")}</span>
            <MultiCombobox ariaLabel={t("react.knowledge.types", "Entity types")} onChange={setTypes}
              options={availableTypes.map(type => ({ value: type.id, label: type.name }))} placeholder={all} selected={types} />
            <span className="fs-field-helper">{t("react.knowledge.types_hint", "Leave empty for all types, including future types and cards without a type.")}</span>
          </> : <span className="fs-field-helper">{t("react.knowledge.taxonomy_no_types", "This knowledge base has no entity types yet. Save for all current and future cards, or create a type to limit this taxonomy.")}</span>}
          <div className="fs-knowledge-actions">
            <Button disabled={save.isPending} onClick={() => setAddingType(true)} size="sm" type="button" variant="secondary">
              <Plus aria-hidden="true" />{t("react.knowledge.new_type", "New type")}
            </Button>
          </div>
        </div>}
        {edit.old && <p className="fs-field-helper">{t("react.knowledge.rename_hint", "This updates the term on all current cards and drafts in this base. Earlier revisions keep the old name.")}</p>}
      </form>
    </DsDialog>
  );
}

type TaxonomyRow = {
  base: ManagementBase;
  group?: Taxonomy;
  name: string;
  terms: string[];
};

const taxonomySearch = (base: string, taxonomy: string) => "?" + new URLSearchParams({ base, taxonomy }).toString();

export function TaxonomiesPage({ bases }: Readonly<{ bases: ManagementBase[] }>) {
  const { t } = useI18n();
  const [params, setParams] = useSearchParams();
  const [editing, setEditing] = useState<{ base: ManagementBase; edit: Edit } | null>(null);
  const title = t("react.knowledge.taxonomies", "Taxonomies");
  const tree = t("react.knowledge.tree", "Tree");
  const flat = t("react.knowledge.flat_list", "Flat list");
  const structure = t("react.knowledge.structure", "Structure");
  const types = t("react.knowledge.types", "Entity types");
  const { baseId } = useParams();
  const scope = bases.filter(base => !baseId || base.id === baseId);
  const options = scope.flatMap(base => base.types.map(type => ({ label: type.name, description: base.name, value: type.id })));
  const table = useStructureTable(bases, "taxonomies", [
    { key: "structure", label: structure, options: [{ value: "tree", label: tree }, { value: "flat", label: flat }] },
    { key: "type", label: types, options: [...options, { label: t("react.knowledge.no_type", "No type"), value: "untyped" }] },
  ]);
  const edit = (base: ManagementBase, change: TermChange) => setEditing({ base, edit: { ...change, revision: base.taxonomy.revision } });
  const editGroup = ({ base, group, name }: TaxonomyRow) => {
    if (group) edit(base, { kind: "group", group_id: group.id, name, type_ids: group.type_ids });
  };
  const names = ({ base, group }: TaxonomyRow) => group?.type_ids.length
    ? group.type_ids.map(id => base.types.find(item => item.id === id)?.name ?? "—").join(", ")
    : t("react.knowledge.all_types", "All types");
  const all = table.visible.flatMap<TaxonomyRow>(base => [
    ...base.taxonomy.groups.filter(group => group.name || group.terms.length || group.type_ids.length)
      .map(group => ({ base, group, name: group.name || t("react.knowledge.categories", "Categories"), terms: group.terms })),
    { base, name: t("react.knowledge.tags", "Tags"), terms: base.taxonomy.tags },
  ]);
  // Every base has a built-in tag list. Keep unused ones behind user-created trees.
  const emptyTags = (row: TaxonomyRow) => !row.group && !row.terms.length;
  all.sort((a, b) => Number(emptyTags(a)) - Number(emptyTags(b)));
  const { type } = table.filters;
  const rows = all.filter(({ base, group, name }) => {
    if (table.filters.structure && table.filters.structure !== (group ? "tree" : "flat")) return false;
    if (type && type !== "untyped" && !base.types.some(item => item.id === type)) return false;
    if (type && group?.type_ids.length && !group.type_ids.includes(type)) return false;
    return matchesName(name, table.search);
  });
  const paged = useTableRows(rows, [table.baseId, table.filters, table.search]);
  const columns: DsTableColumn<TaxonomyRow>[] = [
    { key: "name", header: t("react.knowledge.base_name", "Name"), cell: ({ base, group, name }) =>
      <Link className="fs-link" to={taxonomySearch(base.id, group?.id ?? "tags")}>{name}</Link> },
    { key: "base", header: t("react.knowledge.base", "Knowledge base"), cell: ({ base }) => <Link className="fs-link" to={basePath(base.id)}>{base.name}</Link> },
    { key: "structure", header: structure, cell: row => row.group ? tree : flat },
    { key: "types", header: types, cell: row => !row.group || row.base.read_only ? names(row) :
      <button className="fs-link" type="button" onClick={() => editGroup(row)} title={t("react.knowledge.assign_types", "Assign entity types")}>{names(row)}</button> },
    { key: "count", header: t("react.knowledge.term_count", "Entries"), align: "right", cell: row => row.terms.length },
    { key: "actions", header: "", ariaLabel: t("react.knowledge.actions", "Actions"), align: "right",
      cell: row => row.base.read_only || !row.group ? null : <>
        <IconButton tooltipInViewport icon={Pencil} label={t("react.knowledge.edit_taxonomy", "Edit taxonomy")} onClick={() => editGroup(row)} size="small" />
        <IconButton tooltipInViewport icon={Trash2} label={t("react.knowledge.delete_named_term", "Delete {name}", { name: row.name })}
          onClick={() => edit(row.base, { kind: "group", group_id: row.group?.id, name: row.name, operation: "delete" })} size="small" />
      </> },
  ];
  const selected = all.find(row => row.base.id === params.get("base") && (row.group?.id ?? "tags") === params.get("taxonomy"));
  return <>
    {selected ? <TaxonomyEntries key={JSON.stringify([selected.base.id, selected.group?.id])}
      base={selected.base} group={selected.group} name={selected.name} terms={selected.terms} typeNames={names(selected)}
      onEdit={() => editGroup(selected)} onChange={change => edit(selected.base, change)} /> :
      <PageContainer className="fs-page-sections" width="wide">
        <DsPageHeader
          action={<Button disabled={!table.canCreate} onClick={() => table.create(base => edit(base, { kind: "group", name: "" }))} type="button">
            <Plus aria-hidden="true" />{t("react.knowledge.new_taxonomy", "New taxonomy")}
          </Button>}
          description={t("react.knowledge.taxonomy_hint", "Open a taxonomy to manage its categories or tags. Each knowledge base has one shared list of tags.")}
          eyebrow={t("react.knowledge.title", "Knowledge Base")}
          title={title}
        />
        <article className="fs-card fs-table-card fs-knowledge-table fs-knowledge-data">
          {table.toolbar}
          <DsTable ariaLabel={title} columns={columns} rowKey={row => JSON.stringify([row.base.id, row.group?.id])} rows={paged.items} state={rows.length ? null : table.empty} />
          {paged.footer}
        </article>
        {table.chooser}
      </PageContainer>}
    {editing && <TermDialog base={editing.base} edit={editing.edit} close={() => setEditing(null)}
      onCreated={id => setParams({ base: editing.base.id, taxonomy: id })} />}
  </>;
}

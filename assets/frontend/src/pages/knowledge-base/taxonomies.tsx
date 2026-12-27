import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Pencil, Plus, Trash2 } from "lucide-react";
import { Link, useParams, useSearchParams } from "react-router";

import { DsAlert, MultiCombobox, DsDialog, DsPageHeader, DsSelect, DsTable, PageContainer, RequiredLabel, type DsTableColumn } from "@/components/shared/design-system";
import { Button } from "@/components/ui/button";
import { useTableRows } from "@/pages/knowledge-base/table-rows";
import { useI18n } from "@/lib/i18n/useI18n";
import { changeTaxonomy, type ManagementBase, type Taxonomy, type TermChange } from "@/pages/knowledge-base/api";
import { usedTrees } from "@/pages/knowledge-base/card-filters";
import { IconButton } from "@/components/ui/icon-button";
import { ConfirmActionDialog } from "@/components/shared/confirm-action-dialog";
import { basePath, errorCode, errorText, typesPath } from "@/pages/knowledge-base/labels";

import { TaxonomyEntries } from "@/pages/knowledge-base/taxonomy-entries";
import { matchesName, useStructureTable } from "@/pages/knowledge-base/management-table";

const ALL_TYPES = "all";

type Edit = TermChange & { revision: number };

/** The revision a change was made from. When somebody changed the taxonomies meanwhile, the
 * page is refreshed behind the open form, and the next Save is made for what is there now. */
function useTaxonomyRevision(baseId: string | undefined, opened: number | undefined) {
  const client = useQueryClient();
  const [revision, setRevision] = useState(opened);
  const onError = async (error: unknown) => {
    if (errorCode(error) !== "knowledge_taxonomy_changed") return;
    await client.invalidateQueries({ queryKey: ["knowledge", "structure"] });
    const fresh = client.getQueryData<{ bases: ManagementBase[] }>(["knowledge", "structure"]);
    const now = fresh?.bases.find(item => item.id === baseId)?.taxonomy.revision;
    if (opened !== undefined && now !== undefined) setRevision(now);
  };
  return { revision, onError };
}

function TaxonomyDialog({ bases, row, close, onCreated, onDelete }: Readonly<{
  bases: ManagementBase[];
  row: TaxonomyRow | null;
  close: () => void;
  onCreated: (base: string, id: string) => void;
  onDelete: (row: TaxonomyRow) => void;
}>) {
  const { t } = useI18n();
  const client = useQueryClient();
  const [name, setName] = useState(row?.name ?? "");
  const [baseId, setBaseId] = useState(row?.base.id ?? (bases.length === 1 ? bases[0].id : ""));
  const base = bases.find(item => item.id === baseId);
  const [selection, setSelection] = useState<string[]>(() => row?.group
    ? row.group.type_ids.length ? row.group.type_ids : [ALL_TYPES] : []);
  const noTypes = base?.types.length === 0;
  const allTypes = noTypes || selection.includes(ALL_TYPES);
  const valid = Boolean(base && name.trim() && (noTypes || selection.length));
  const selectTypes = (next: string[]) => {
    // All types and explicit IDs are mutually exclusive. The most recent choice wins.
    setSelection(next.at(-1) === ALL_TYPES ? [ALL_TYPES] : next.filter(id => id !== ALL_TYPES));
  };
  const { revision, onError } = useTaxonomyRevision(row?.base.id, row?.base.taxonomy.revision);
  const narrowed = Boolean(row?.group && !row.group.type_ids.length && selection.length && !allTypes);
  const save = useMutation({
    onError,
    mutationFn: (target: ManagementBase) => changeTaxonomy(target.id, revision ?? target.taxonomy.revision, {
      kind: "group", group_id: row?.group?.id, name: name.trim(), type_ids: allTypes ? [] : selection, ...(allTypes ? { all_types: true } : {}),
    }),
    onSuccess: async (result, target) => {
      const created = !row && result.groups.find(item => !target.taxonomy.groups.some(previous => previous.id === item.id));
      await client.invalidateQueries({ queryKey: ["knowledge"] });
      close();
      if (created) onCreated(target.id, created.id);
    },
  });
  const chooseBase = !row && bases.length > 1;
  const baseLabel = t("react.knowledge.base", "Knowledge base");
  return <DsDialog open busy={save.isPending} onClose={close} description=""
    eyebrow={chooseBase || !base ? t("react.knowledge.title", "Knowledge Base") : base.name}
    title={row ? t("react.knowledge.edit_taxonomy", "Edit taxonomy") : t("react.knowledge.new_taxonomy", "New taxonomy")}
    footer={<>
      {row && <Button disabled={save.isPending} type="button" variant="ghost-danger" onClick={() => onDelete(row)}>
        <Trash2 aria-hidden="true" />{t("react.knowledge.delete_taxonomy", "Delete taxonomy")}
      </Button>}
      <Button disabled={save.isPending} onClick={close} type="button" variant="secondary">{t("react.knowledge.cancel", "Cancel")}</Button>
      <Button disabled={!valid || save.isPending} form="knowledge-taxonomy" type="submit">
        {noTypes ? t("react.knowledge.save_for_all", "Save for all cards") : t("react.knowledge.save_term", "Save")}
      </Button>
    </>}>
    <form className="fs-dialog-form" id="knowledge-taxonomy" onSubmit={event => {
      event.preventDefault();
      if (base && valid && !save.isPending) save.mutate(base);
    }}>
      {save.isError && <DsAlert title={errorText(save.error, t)} tone="danger" />}
      {chooseBase && <div className="fs-field">
        <RequiredLabel>{baseLabel}</RequiredLabel>
        <DsSelect ariaLabel={baseLabel} value={baseId} searchable disabled={save.isPending}
          options={bases.map(item => ({ label: item.name, value: item.id }))}
          placeholder={t("react.knowledge.select_base", "Choose a knowledge base")}
          onChange={id => { if (id !== baseId) { setBaseId(id); setSelection([]); save.reset(); } }} />
      </div>}
      <label className="fs-field">
        <RequiredLabel>{t("react.knowledge.base_name", "Name")}</RequiredLabel>
        <input className="fs-input" maxLength={200} required value={name} disabled={save.isPending} onChange={event => setName(event.target.value)} />
      </label>
      {base && (noTypes ? <div className="fs-field">
        <span className="fs-field-helper">{t("react.knowledge.taxonomy_no_types", "This knowledge base has no entity types yet. To assign specific types, add them in Entity types first.")}</span>
        <Link className="fs-link" target="_blank" rel="noopener" to={typesPath(base.id)}>{t("react.knowledge.open_types", "Open Entity types in a new tab")}</Link>
      </div> : <div className="fs-field">
        <RequiredLabel>{t("react.knowledge.types", "Entity types")}</RequiredLabel>
        <MultiCombobox key={base.id} required keepSearchVisible ariaLabel={t("react.knowledge.types", "Entity types")}
          disabled={save.isPending} selected={selection} onChange={selectTypes}
          placeholder={t("react.knowledge.choose_types", "Select entity types")}
          options={[{ value: ALL_TYPES, label: t("react.knowledge.all_types", "All types") },
            ...base.types.map(type => ({ value: type.id, label: type.name }))]} />
        <span className="fs-field-helper">{t("react.knowledge.types_hint", "Choose one or more types. All types also covers future types and cards without a type.")}</span>
        {narrowed && <DsAlert tone="warning" title={t("react.knowledge.limit_tree_detail", "Other types and cards without a type will no longer be able to select categories from this taxonomy.")} />}
      </div>)}
    </form>
  </DsDialog>;
}

function TermDialog({ base, edit, close }: Readonly<{ base: ManagementBase; edit: Edit; close: () => void }>) {
  const { t } = useI18n();
  const client = useQueryClient();
  const category = edit.kind === "category";
  const group = edit.kind === "group";
  const parts = category ? edit.name.split(" / ") : [edit.name];
  const [name, setName] = useState(parts.at(-1) ?? "");
  const [parent, setParent] = useState(parts.slice(0, -1).join(" / "));
  const [groupId, setGroupId] = useState(edit.group_id);
  const selectedGroup = base.taxonomy.groups.find((item) => item.id === groupId);
  const terms = selectedGroup?.terms ?? [];
  const deleting = edit.operation === "delete";
  const { revision, onError } = useTaxonomyRevision(base.id, edit.revision);
  const save = useMutation({
    onError,
    mutationFn: () => {
      const { revision: opened, ...change } = edit;
      const seen = revision ?? opened;
      if (deleting) return changeTaxonomy(base.id, seen, {
        kind: edit.kind, group_id: edit.group_id, name: edit.name, operation: "delete",
      });
      const move = category && edit.old && groupId !== edit.group_id;
      return changeTaxonomy(base.id, seen, {
        ...change, ...(move ? { target_group_id: groupId } : { group_id: groupId }),
        name: [parent, name.trim()].filter(Boolean).join(" / "),
      });
    },
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ["knowledge"] });
      close();
    },
  });
  const title = category ? t("react.knowledge.category", "Category") : t("react.knowledge.tag", "Tag");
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
      onCancel={close}
      onConfirm={() => save.mutate()} />;
  }
  const invalid = !name.trim() || (category && name.includes("/")) || (parent ? parent.length + 3 : 0) + name.trim().length > 200;
  return (
    <DsDialog
      description=""
      eyebrow={category && !edit.old ? [base.name, selectedGroup?.name || t("react.knowledge.categories", "Categories")].join(" · ") : base.name}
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
            { value: "", label: t("react.knowledge.no_parent", "No parent category") },
            ...terms.filter((term) => !edit.old || (term !== edit.old && !term.startsWith(edit.old + " / "))).map((term) => ({ label: term, value: term })),
          ]} value={parent} />
          {name.includes("/") && <span className="fs-field-helper">{t("react.knowledge.parent_hint", "Choose the parent above and enter just one name.")}</span>}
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
  const [dialog, setDialog] = useState<{ row: TaxonomyRow | null } | null>(null);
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
  const editGroup = (row: TaxonomyRow) => setDialog({ row });
  const names = ({ base, group }: TaxonomyRow) => group?.type_ids.length
    ? group.type_ids.map(id => base.types.find(item => item.id === id)?.name ?? "—").join(", ")
    : t("react.knowledge.all_types", "All types");
  const all = table.visible.flatMap<TaxonomyRow>(base => [
    ...usedTrees(base.taxonomy.groups)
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
          action={<Button disabled={!table.canCreate} onClick={() => setDialog({ row: null })} type="button">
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
      </PageContainer>}
    {dialog && <TaxonomyDialog bases={table.visible.filter(base => !base.read_only)} row={dialog.row}
      close={() => setDialog(null)}
      onCreated={(base, id) => setParams({ base, taxonomy: id })}
      onDelete={row => { setDialog(null); edit(row.base, { kind: "group", group_id: row.group?.id, name: row.name, operation: "delete" }); }} />}
    {editing && <TermDialog base={editing.base} edit={editing.edit} close={() => setEditing(null)} />}
  </>;
}

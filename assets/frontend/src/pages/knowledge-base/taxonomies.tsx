import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { Link } from "react-router";

import { DsAlert, DsDialog, DsPageHeader, DsSelect, MultiCombobox, PageContainer } from "@/components/shared/design-system";
import { PageLoadingState } from "@/components/shared/page-loading-state";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n/useI18n";
import { changeTaxonomy, fetchBase, type KnowledgeBaseDetail, type Taxonomy, type TermChange } from "@/pages/knowledge-base/api";
import { errorText, typesPath } from "@/pages/knowledge-base/labels";

type Edit = TermChange & { revision: number };

function TermDialog({ base, edit, close }: Readonly<{ base: KnowledgeBaseDetail; edit: Edit; close: () => void }>) {
  const { t } = useI18n();
  const client = useQueryClient();
  const category = edit.kind === "category";
  const group = edit.kind === "group";
  const parts = category ? edit.name.split(" / ") : [edit.name];
  const [name, setName] = useState(parts.at(-1) ?? "");
  const [parent, setParent] = useState(parts.slice(0, -1).join(" / "));
  const [types, setTypes] = useState(edit.type_ids ?? []);
  const terms = base.taxonomy?.groups.find((item) => item.id === edit.group_id)?.terms ?? [];
  const save = useMutation({
    mutationFn: () => {
      const { revision, ...change } = edit;
      return changeTaxonomy(base.id, revision, { ...change, name: [parent, name.trim()].filter(Boolean).join(" / "), ...(group ? { type_ids: types } : {}) });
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

function Group({ base, group, onEdit }: Readonly<{ base: KnowledgeBaseDetail; group?: Taxonomy; onEdit: (change: TermChange) => void }>) {
  const { t } = useI18n();
  const title = group ? group.name || t("react.knowledge.categories", "Categories") : t("react.knowledge.tags", "Tags");
  const terms = [...(group?.terms ?? base.taxonomy?.tags ?? [])].sort((a, b) => a.localeCompare(b));
  const types = base.types.filter((item) => group?.type_ids.includes(item.id));
  const add = group ? t("react.knowledge.new_category", "New category") : t("react.knowledge.new_tag", "New tag");
  const edit = (old?: string) => onEdit({ kind: group ? "category" : "tag", group_id: group?.id, name: old ?? "", old });
  return (
    <article aria-label={title} className="fs-card">
      <header className="fs-card-header">
        <h2 className="fs-card-title">{title}</h2>
        <p className="fs-card-description">{types.length ? types.map((type) => type.name).join(", ") : t("react.knowledge.all_types", "All types")}</p>
      </header>
      <div className="fs-card-body fs-knowledge-rows">
        <div className="fs-knowledge-actions">
          <Button onClick={() => edit()} size="sm" type="button" variant="secondary"><Plus aria-hidden="true" />{add}</Button>
          {group && <Button onClick={() => onEdit({ kind: "group", group_id: group.id, name: title, type_ids: group.type_ids })} size="sm" type="button" variant="ghost">{t("react.knowledge.edit_taxonomy", "Edit taxonomy")}</Button>}
        </div>
        <div className="fs-knowledge-badges">
          {terms.map((term) => <Button aria-label={t("react.knowledge.rename_term", "Rename {name}", { name: term })} key={term} onClick={() => edit(term)} size="sm" type="button" variant="secondary">{term}</Button>)}
        </div>
      </div>
    </article>
  );
}

export function TaxonomiesPage({ baseId }: Readonly<{ baseId: string }>) {
  const { t } = useI18n();
  const [editing, setEditing] = useState<Edit | null>(null);
  const query = useQuery({ queryKey: ["knowledge", "base", baseId], queryFn: () => fetchBase(baseId), retry: false });
  if (query.isPending) return <PageLoadingState label={t("react.knowledge.loading_base", "Opening the knowledge base")} />;
  const base = query.data;
  if (!base?.taxonomy || base.read_only || base.status !== "active") return <PageContainer width="wide"><DsAlert title={errorText(query.error, t)} tone="danger" /></PageContainer>;
  const { groups, revision } = base.taxonomy;
  const edit = (change: TermChange) => setEditing({ ...change, revision });
  return (
    <PageContainer className="fs-page-sections" width="wide">
      <DsPageHeader
        action={<span className="fs-knowledge-actions">
          <Button asChild variant="secondary"><Link to={typesPath(baseId)}>{t("react.knowledge.types", "Entity types")}</Link></Button>
          <Button onClick={() => edit({ kind: "group", name: "" })} type="button"><Plus aria-hidden="true" />{t("react.knowledge.new_taxonomy", "New taxonomy")}</Button>
        </span>}
        description={t("react.knowledge.taxonomy_hint", "Assign categories to one or more entity types. Tags are shared across this base. Select a name to rename it.")}
        eyebrow={base.name}
        title={t("react.knowledge.taxonomies", "Taxonomies")}
      />
      {groups.map((group) => <Group base={base} group={group} key={group.id} onEdit={edit} />)}
      <Group base={base} onEdit={edit} />
      {editing && <TermDialog base={base} close={() => setEditing(null)} edit={editing} />}
    </PageContainer>
  );
}

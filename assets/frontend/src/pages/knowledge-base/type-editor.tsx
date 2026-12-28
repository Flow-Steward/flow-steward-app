import { useEffect, useId, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronRight, Plus, Trash2 } from "lucide-react";
import { Link, Navigate, useNavigate, useParams } from "react-router";

import { ConfirmActionDialog } from "@/components/shared/confirm-action-dialog";
import { ConfirmDialog } from "@/components/shared/confirm-dialog";
import { DsAlert, DsBadge, DsCheckbox, DsPageHeader, DsSelect, MultiCombobox, PageContainer, RequiredLabel } from "@/components/shared/design-system";
import { DsAccordion } from "@/components/shared/ds-accordion";
import { PageLoadingState } from "@/components/shared/page-loading-state";
import { Button } from "@/components/ui/button";
import { IconButton } from "@/components/ui/icon-button";
import { useHasPermission } from "@/lib/auth/permissions";
import { isHttpError } from "@/lib/http/errors";
import type { I18nContextValue } from "@/lib/i18n/context";
import { useI18n } from "@/lib/i18n/useI18n";
import { ignoreAsyncResult } from "@/lib/utils/async";
import {
  createType,
  fetchBase,
  fetchManagementStructure,
  updateType,
  type CardType,
  type FieldKind,
  type FieldKindRules,
  type FieldProblem,
  type KnowledgeBaseDetail,
  type TaxonomyChoice,
} from "@/pages/knowledge-base/api";
import { allTaxonomies, isWholeBase, nameInBase, taxonomyName, usesTaxonomy, type KeptTaxonomy } from "@/pages/knowledge-base/taxonomy-scope";
import { DeleteTypeAction } from "@/pages/knowledge-base/delete-type-action";
import { basePath, errorCode, errorText, fieldKindLabel, fieldProblems, typesPath } from "@/pages/knowledge-base/labels";
import {
  LIST_COLUMNS,
  LIST_FILTERS,
  LIST_SORTS,
  hasOptions,
  isNested,
  newField,
  shownList,
  toTypeDraft,
  toTypeInput,
  withFields,
  withKind,
  withList,
  type FieldDraft,
  type ListDraft,
  type TypeDraft,
} from "@/pages/knowledge-base/type-editor-model";
import { useWorkflowLeaveGuard } from "@/pages/workflows/detail/detail-leave-guard";
import { MoveButtons } from "@/pages/workflows/detail/detail-operator-form-editor";
import { moveAt } from "@/pages/workflows/detail/detail-operator-settings-model";
import { payloadValue } from "@/pages/operator/run-errors";

import "@/pages/knowledge-base/knowledge-base.css";

type T = I18nContextValue["t"];
type Rules = ReadonlyMap<FieldKind, FieldKindRules>;

function typeProblemText(problem: FieldProblem, t: T): string {
  if (problem.code === "in_use") return t("react.knowledge.problem_kind_in_use", "Cards already have values here, so the kind stays. Add a new field instead.");
  if (problem.code === "duplicate") return t("react.knowledge.problem_duplicate", "This name is already used.");
  if (problem.path.endsWith(".options")) return t("react.knowledge.problem_options", "Write at least one choice.");
  if (problem.path.endsWith(".fields")) return t("react.knowledge.problem_sub_fields", "Add at least one field inside.");
  if (problem.code === "required") return t("react.knowledge.problem_name", "Enter a name.");
  return problem.message;
}

function Problem({ path, problems }: Readonly<{ path: string; problems: FieldProblem[] }>) {
  const { t } = useI18n();
  const found = problems.find((problem) => problem.path === path);
  return found ? <span className="fs-field-helper error">{typeProblemText(found, t)}</span> : null;
}

/** One field: what it is called and what goes into it. The rest has defaults that fit. */
function FieldSettingsForm({
  field,
  path,
  rules,
  problems,
  nested = false,
  onChange,
}: Readonly<{ field: FieldDraft; path: string; rules: Rules; problems: FieldProblem[]; nested?: boolean; onChange: (field: FieldDraft) => void }>) {
  const { t } = useI18n();
  const id = useId();
  const set = (patch: Partial<FieldDraft>) => onChange({ ...field, ...patch });
  const possible = rules.get(field.kind);
  const kinds = [...rules.keys()].filter((kind) => !(nested && isNested(kind)));
  const kindLabel = t("react.knowledge.field_kind", "What goes in");
  return (
    <div className="fs-dialog-form">
      <div className="fs-form-grid">
        <div className="fs-field">
          <label className="fs-field-label" htmlFor={id}>{t("react.knowledge.field_name", "Field name")}</label>
          <input className="fs-input" id={id} maxLength={200} onChange={(event) => set({ label: event.target.value })} placeholder={t("react.knowledge.field_name_example", "City")} value={field.label} />
          <Problem path={`${path}.label`} problems={problems} />
        </div>
        <div className="fs-field">
          <span className="fs-field-label">{kindLabel}</span>
          <DsSelect ariaLabel={kindLabel} onChange={(kind) => onChange(withKind(field, kind as FieldKind, rules.get(kind as FieldKind)))} options={kinds.map((kind) => ({ value: kind, label: fieldKindLabel(kind, t) }))} value={field.kind} />
          <Problem path={`${path}.kind`} problems={problems} />
        </div>
      </div>
      {hasOptions(field.kind) ? (
        <label className="fs-field">
          <span className="fs-field-label">{t("react.knowledge.field_options", "Choices, one per line")}</span>
          <textarea className="fs-textarea" onChange={(event) => set({ options: event.target.value })} rows={4} value={field.options} />
          <Problem path={`${path}.options`} problems={problems} />
        </label>
      ) : null}
      <DsCheckbox checked={field.required} onChange={(required) => set({ required })}>{t("react.knowledge.field_required", "Must be filled in before a card is published")}</DsCheckbox>
      {isNested(field.kind) ? (
        <fieldset className="fs-field-group">
          <legend>{t("react.knowledge.fields_inside", "Fields inside")}</legend>
          <div className="fs-field-group-body fs-knowledge-rows">
            <FieldList fields={field.fields} nested onChange={(fields) => set({ fields })} path={`${path}.fields`} problems={problems} rules={rules} />
            <Problem path={`${path}.fields`} problems={problems} />
          </div>
        </fieldset>
      ) : null}
      {nested ? null : (
        <details className="fs-settings-section">
          <summary>
            <ChevronRight aria-hidden="true" className="fs-disclosure-chevron" />
            {t("react.knowledge.field_more", "Search, sorting and import")}
          </summary>
          <div className="fs-settings-section-body fs-knowledge-rows">
            <DsCheckbox checked={field.search} onChange={(search) => set({ search })}>{t("react.knowledge.field_search", "Cards are found by the words in this field")}</DsCheckbox>
            <DsCheckbox checked={field.meaning} onChange={(meaning) => set({ meaning })}>{t("react.knowledge.field_meaning", "Cards are found by the meaning of this field")}</DsCheckbox>
            {possible?.filter ? <DsCheckbox checked={field.filter} onChange={(filter) => set({ filter })}>{t("react.knowledge.field_filter", "Cards can be filtered by this field")}</DsCheckbox> : null}
            {possible?.sort ? <DsCheckbox checked={field.sort} onChange={(sort) => set({ sort })}>{t("react.knowledge.field_sort", "Cards can be sorted by this field")}</DsCheckbox> : null}
            {possible?.column && field.kind !== "choices" ? (
              <DsCheckbox checked={field.import_key} onChange={(import_key) => set({ import_key })}>{t("react.knowledge.field_import_key", "This field tells cards apart when a file is imported, like a product code")}</DsCheckbox>
            ) : null}
          </div>
        </details>
      )}
    </div>
  );
}

function FieldList({
  fields,
  path,
  rules,
  problems,
  nested = false,
  onChange,
}: Readonly<{ fields: FieldDraft[]; path: string; rules: Rules; problems: FieldProblem[]; nested?: boolean; onChange: (fields: FieldDraft[]) => void }>) {
  const { t } = useI18n();
  const [openId, setOpenId] = useState<string | null>(nested ? fields[0]?.id ?? null : null);
  const unnamed = t("react.knowledge.field_unnamed", "New field");
  const items = fields.map((field, index) => {
    const where = `${path}[${index}]`;
    const name = field.label || unnamed;
    return {
      id: field.id,
      header: (
        <span className="fs-knowledge-badges">
          <strong>{name}</strong>
          <span className="fs-knowledge-meta">{fieldKindLabel(field.kind, t)}</span>
          {field.required ? <DsBadge>{t("react.knowledge.required", "Required")}</DsBadge> : null}
          {problems.some((problem) => problem.path.startsWith(where)) ? <DsBadge tone="danger">{t("react.knowledge.check_this", "Check this")}</DsBadge> : null}
        </span>
      ),
      accessory: <MoveButtons count={fields.length} index={index} name={name} onMove={(delta) => onChange(moveAt(fields, index, delta))} />,
      accessorySlot: "icon-pair" as const,
      panel: (
        <div className="fs-knowledge-rows">
          <FieldSettingsForm field={field} nested={nested} onChange={(next) => onChange(fields.map((item) => (item.id === field.id ? next : item)))} path={where} problems={problems} rules={rules} />
          <div>
            <Button onClick={() => onChange(fields.filter((item) => item.id !== field.id))} size="sm" type="button" variant="ghost-danger">
              <Trash2 aria-hidden="true" />{t("react.knowledge.remove_field", "Remove field")}
            </Button>
          </div>
        </div>
      ),
    };
  });
  return (
    <>
      {items.length ? <DsAccordion items={items} onOpenChange={setOpenId} openId={openId} /> : null}
      <div>
        <Button
          onClick={() => {
            const field = newField(rules.get("text"));
            onChange([...fields, field]);
            setOpenId(field.id);
          }}
          size="sm"
          type="button"
          variant="secondary"
        >
          <Plus aria-hidden="true" />{t("react.knowledge.add_field", "Add a field")}
        </Button>
      </div>
    </>
  );
}

type Choice = { value: string; label: string };

/** An ordered choice of names: the columns, or the filters. */
function NameList({ legend, helper, names, choices, addLabel, onChange }: Readonly<{ legend: string; helper: string; names: string[]; choices: Choice[]; addLabel: string; onChange: (names: string[]) => void }>) {
  const { t } = useI18n();
  const labels = new Map(choices.map((choice) => [choice.value, choice.label]));
  const free = choices.filter((choice) => !names.includes(choice.value));
  return (
    <fieldset className="fs-field-group">
      <legend>{legend}</legend>
      <div className="fs-field-group-body fs-knowledge-rows">
        <span className="fs-field-helper">{helper}</span>
        {names.length ? (
          <ol aria-label={legend} className="fs-knowledge-names">
            {names.map((name, index) => {
              const label = labels.get(name) ?? name;
              return (
                <li key={name}>
                  <span>{label}</span>
                  <MoveButtons count={names.length} index={index} name={label} onMove={(delta) => onChange(moveAt(names, index, delta))} />
                  <IconButton icon={Trash2} label={t("react.knowledge.remove_name", "Remove {name}", { name: label })} onClick={() => onChange(names.filter((item) => item !== name))} size="small" />
                </li>
              );
            })}
          </ol>
        ) : null}
        {free.length ? <DsSelect ariaLabel={addLabel} onChange={(name) => onChange([...names, name])} options={free} placeholder={addLabel} searchable value="" /> : null}
      </div>
    </fieldset>
  );
}

function ListForm({ draft, rules, onChange }: Readonly<{ draft: TypeDraft; rules: Rules; onChange: (list: ListDraft) => void }>) {
  const { t } = useI18n();
  const list = shownList(draft);
  const common: Record<string, string> = {
    title: t("react.knowledge.card_title", "Title"),
    categories: t("react.knowledge.category", "Category"),
    category: t("react.knowledge.category", "Category"),
    tags: t("react.knowledge.tags", "Tags"),
    tag: t("react.knowledge.tag", "Tag"),
    owner: t("react.knowledge.owner", "Responsible person"),
    review: t("react.knowledge.notice_review", "Due for review"),
    review_by: t("react.knowledge.review_by", "Check by"),
    updated: t("react.knowledge.updated", "Updated"),
  };
  const fixed = (names: string[]) => names.map((value) => ({ value, label: common[value] }));
  const own = (part: "column" | "filter" | "sort") =>
    draft.fields.filter((field) => field.label.trim() && rules.get(field.kind)?.[part]).map((field) => ({ value: field.id, label: field.label }));
  const descending = list.sort.startsWith("-");
  const sort = list.sort.replace(/^-/, "");
  const sortLabel = t("react.knowledge.list_sort", "Order of the cards");
  const directionLabel = t("react.knowledge.list_direction", "Direction");
  return (
    <>
      <div className="fs-form-grid">
        <NameList
          addLabel={t("react.knowledge.add_column", "Add a column")}
          choices={[...own("column"), ...fixed(LIST_COLUMNS)]}
          helper={t("react.knowledge.list_columns_helper", "The title is always the first column.")}
          legend={t("react.knowledge.list_columns", "Columns")}
          names={list.columns}
          onChange={(columns) => onChange({ ...list, columns })}
        />
        <NameList
          addLabel={t("react.knowledge.add_filter", "Add a filter")}
          choices={[...own("filter"), ...fixed(LIST_FILTERS)]}
          helper={t("react.knowledge.list_filters_helper", "What people can narrow the list by.")}
          legend={t("react.knowledge.list_filters", "Filters")}
          names={list.filters}
          onChange={(filters) => onChange({ ...list, filters })}
        />
      </div>
      <div className="fs-form-grid">
        <div className="fs-field">
          <span className="fs-field-label">{sortLabel}</span>
          <DsSelect ariaLabel={sortLabel} onChange={(name) => onChange({ ...list, sort: `${descending ? "-" : ""}${name}` })} options={[...fixed(LIST_SORTS), ...own("sort")]} value={sort} />
        </div>
        <div className="fs-field">
          <span className="fs-field-label">{directionLabel}</span>
          <DsSelect
            ariaLabel={directionLabel}
            onChange={(way) => onChange({ ...list, sort: `${way}${sort}` })}
            options={[
              { value: "", label: t("react.knowledge.ascending", "From A to Z, smallest or earliest first") },
              { value: "-", label: t("react.knowledge.descending", "From Z to A, largest or latest first") },
            ]}
            value={descending ? "-" : ""}
          />
        </div>
      </div>
    </>
  );
}

function Section({ title, detail, children }: Readonly<{ title: string; detail: string; children: ReactNode }>) {
  return (
    <section aria-label={title} className="fs-card">
      <header className="fs-card-header">
        <h2 className="fs-card-title">{title}</h2>
        <p className="fs-card-description">{detail}</p>
      </header>
      <div className="fs-card-body fs-dialog-form">{children}</div>
    </section>
  );
}

type HiddenField = { key: string; label: string; cards: number };

/** The answer that asks before values are hidden: the fields, and how many cards. */
function hiding(error: unknown): { fields: HiddenField[]; cards: number } | null {
  if (errorCode(error) !== "knowledge_type_hides_values" || !isHttpError(error)) return null;
  return { fields: payloadValue(error.payload, "fields") as HiddenField[], cards: Number(payloadValue(error.payload, "cards")) };
}

function TypeEditor({ base, type }: Readonly<{ base: KnowledgeBaseDetail; type?: CardType }>) {
  const { t } = useI18n();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const nameId = useId();
  // The taxonomies of every base are read again when the person returns from the other tab, where
  // this page sends them. The fields are not: a newer revision of the type is somebody else's change.
  const structure = useQuery({
    queryKey: ["knowledge", "structure"], queryFn: fetchManagementStructure,
    enabled: !base.read_only, refetchOnMount: "always", refetchOnWindowFocus: "always",
  });
  const [revision] = useState(type?.revision);
  const keyOf = ({ base: keeper, group }: KeptTaxonomy) => `${keeper.id}/${group.id}`;
  const isOwn = (item: KeptTaxonomy) => item.base.id === base.id;
  const writable = (structure.data?.bases ?? []).filter(item => !item.read_only);
  const groups = allTaxonomies(writable).sort((a, b) => Number(isOwn(b)) - Number(isOwn(a)));
  const assigned = groups.filter(({ group }) => type && group.type_ids.includes(type.id)).map(keyOf);
  const [initial] = useState((): TypeDraft & { trees: Record<string, boolean> } => ({ ...toTypeDraft(type), trees: {} }));
  const [draft, setDraft] = useState(initial);
  // Only what the person changed is kept, on top of what the taxonomies say now.
  const taxonomyIds = groups.map(keyOf).filter(id => draft.trees[id] ?? assigned.includes(id));
  const selectTrees = (ids: string[]) => set({
    trees: Object.fromEntries(groups.map(keyOf).filter(id => ids.includes(id) !== assigned.includes(id)).map(id => [id, ids.includes(id)])),
  });
  const taxonomiesPath = basePath(base.id) + "/taxonomies";
  const [confirmScope, setConfirmScope] = useState(false);
  const labelOf = ({ group }: KeptTaxonomy) => taxonomyName(group, t);
  const fullName = (item: KeptTaxonomy) => isOwn(item) ? labelOf(item) : nameInBase(labelOf(item), item.base);
  const shared = groups.filter(item => usesTaxonomy(item, base.id));
  const restricting = shared.filter(item => taxonomyIds.includes(keyOf(item)));
  const orphaned = groups.filter(item => !isWholeBase(item.group) && item.group.type_ids.length === 1 && item.group.type_ids[0] === type?.id && !taxonomyIds.includes(keyOf(item)));
  const [done, setDone] = useState(false);
  const rules: Rules = new Map((base.field_kinds ?? []).map((item) => [item.kind, item]));
  const set = (patch: Partial<typeof initial>) => setDraft((current) => ({ ...current, ...patch }));
  const guard = useWorkflowLeaveGuard(!done && JSON.stringify(draft) !== JSON.stringify(initial), {
    title: t("react.knowledge.leave_title", "Leave without saving?"),
    body: t("react.knowledge.leave_type_body", "What you changed in this type will be lost."),
  });
  // The guard has to see the saved state before the page changes.
  useEffect(() => {
    if (done) ignoreAsyncResult(navigate(typesPath(base.id)));
  }, [base.id, done, navigate]);
  const finish = async () => {
    await queryClient.invalidateQueries({ queryKey: ["knowledge"] });
    setDone(true);
  };
  const save = useMutation({
    mutationFn: (confirmed: boolean) => {
      const values = toTypeInput(draft, revision);
      const changes = writable.flatMap((keeper): TaxonomyChoice[] => {
        const kept = groups.filter(item => item.base.id === keeper.id);
        if (kept.every(item => taxonomyIds.includes(keyOf(item)) === assigned.includes(keyOf(item)))) return [];
        const limited = restricting.filter(item => item.base.id === keeper.id).map(item => item.group.id);
        return [{
          base_id: keeper.id, revision: keeper.taxonomy.revision,
          ids: kept.filter(item => taxonomyIds.includes(keyOf(item))).map(item => item.group.id),
          ...(limited.length ? { restrict_ids: limited } : {}),
        }];
      });
      if (changes.length) values.taxonomies = changes;
      return type ? updateType(base.id, type.id, confirmed ? { ...values, confirmed } : values) : createType(base.id, values);
    },
    onSuccess: finish,
    onError: (error) => {
      if (errorCode(error) === "knowledge_taxonomy_changed") ignoreAsyncResult(structure.refetch());
    },
  });
  const problems = save.isError ? fieldProblems(save.error) : [];
  const asks = save.isError ? hiding(save.error) : null;
  const eyebrow = base.name;
  const saving = t("react.knowledge.saving", "Saving…");
  return (
    <PageContainer className="fs-page-sections" width="wide">
      <DsPageHeader
        description={t("react.knowledge.type_detail", "Name it, add its fields, and choose what the list of its cards shows.")}
        eyebrow={eyebrow}
        title={type ? type.name : t("react.knowledge.new_type", "New type")}
      />
      <Section detail={t("react.knowledge.type_name_detail", "What one card describes, in the singular.")} title={t("react.knowledge.base_name", "Name")}>
        <div className="fs-field">
          <label htmlFor={nameId}><RequiredLabel>{t("react.knowledge.type_name", "Type name")}</RequiredLabel></label>
          <input className="fs-input" id={nameId} maxLength={200} onChange={(event) => set({ name: event.target.value })} placeholder={t("react.knowledge.type_name_example", "Supplier")} value={draft.name} />
          <Problem path="name" problems={problems} />
        </div>
      </Section>
      {!base.read_only && <Section detail={t("react.knowledge.type_trees", "People choose categories from these taxonomies when they create or edit a card of this type.")} title={t("react.knowledge.taxonomies", "Taxonomies")}>
        {structure.isError && <DsAlert title={errorText(structure.error, t)} tone="danger" />}
        {structure.isPending || groups.length ? <div className="fs-field">
          <MultiCombobox keepSearchVisible ariaLabel={t("react.knowledge.taxonomies", "Taxonomies")}
            placeholder={t("react.knowledge.choose_trees", "Select taxonomies")}
            loading={structure.isPending} loadingLabel={t("react.knowledge.loading_taxonomies", "Loading taxonomies…")}
            selected={taxonomyIds} onChange={selectTrees} disabled={save.isPending}
            options={groups.map(item => ({
              value: keyOf(item), label: labelOf(item), chosenLabel: fullName(item),
              description: [
                isOwn(item) ? "" : item.base.name,
                shared.includes(item) ? t("react.knowledge.all_types", "All types") : "",
              ].filter(Boolean).join(" · ") || undefined,
            }))} />
          {shared.length > 0 && <span className="fs-field-helper">
            {t("react.knowledge.shared_trees", "Already available to all types: {names}. Select a shared taxonomy only to limit it to this type.", { names: shared.map(fullName).join(", ") })}
          </span>}
          {orphaned.map(item => <div key={keyOf(item)} className="fs-field-helper error">
            {t("react.knowledge.last_tree_type", "This is the only type assigned to {name}. Restore the selection or change the assignment in Taxonomies.", { name: fullName(item) })}{" "}
            <Link className="fs-link" target="_blank" rel="noopener" to={basePath(item.base.id) + "/taxonomies?" + new URLSearchParams({ base: item.base.id, taxonomy: item.group.id })}>
              {t("react.knowledge.assign_types", "Assign entity types")}
            </Link>
          </div>)}
        </div> : <div className="fs-field">
          <span className="fs-field-helper">{t("react.knowledge.no_taxonomies", "There are no taxonomies yet. Create one, then come back to this page and select it here.")}</span>
          <Link className="fs-link" target="_blank" rel="noopener" to={taxonomiesPath}>{t("react.knowledge.open_trees", "Open Taxonomies in a new tab")}</Link>
        </div>}
      </Section>}
      <Section detail={t("react.knowledge.fields_detail", "Every card already has a title, a text, sources, categories and tags. Add only what this type has besides them.")} title={t("react.knowledge.fields", "Fields")}>
        <FieldList
          fields={draft.fields}
          onChange={(fields) => {
            // A saved field that is taken out can be brought back below.
            const gone = draft.fields.filter((field) => field.key && !fields.some((item) => item.id === field.id));
            set({ ...withFields(draft, fields), removed: [...draft.removed, ...gone] });
          }}
          path="fields"
          problems={problems}
          rules={rules}
        />
        {draft.removed.length ? (
          <fieldset className="fs-field-group">
            <legend>{t("react.knowledge.removed_fields", "Removed fields")}</legend>
            <div className="fs-field-group-body fs-knowledge-rows">
              <span className="fs-field-helper">{t("react.knowledge.removed_fields_helper", "Nobody sees their values, but they are kept. Bring a field back and its values return.")}</span>
              {draft.removed.map((field) => (
                <span className="fs-knowledge-actions" key={field.id}>
                  <span>{field.label}</span>
                  <Button aria-label={t("react.knowledge.bring_back_name", "Bring back {name}", { name: field.label })} onClick={() => set({ ...withFields(draft, [...draft.fields, field]), removed: draft.removed.filter((item) => item.id !== field.id) })} size="sm" type="button" variant="secondary">
                    {t("react.knowledge.bring_back", "Bring back")}
                  </Button>
                </span>
              ))}
            </div>
          </fieldset>
        ) : null}
      </Section>
      <Section detail={t("react.knowledge.list_detail", "This is how people see all cards of this type. You can leave it as it is.")} title={t("react.knowledge.list", "List")}>
        <ListForm draft={draft} onChange={(list) => set(withList(draft, list))} rules={rules} />
      </Section>
      {save.isError && !asks ? <DsAlert title={errorText(save.error, t)} tone="danger" /> : null}
      <div className="fs-knowledge-actions">
        <Button busy={save.isPending} busyLabel={saving} disabled={!draft.name.trim() || Boolean(orphaned.length)} onClick={() => restricting.length ? setConfirmScope(true) : save.mutate(false)} type="button">{t("react.knowledge.save_type", "Save type")}</Button>
        {type && !base.read_only && <DeleteTypeAction base={base} linked={assigned.length > 0} disabled={save.isPending} onDeleted={() => setDone(true)} type={type} />}
      </div>
      <ConfirmActionDialog
        open={confirmScope}
        eyebrow={base.name}
        title={t("react.knowledge.limit_trees", "Limit shared taxonomies to {name}?", { name: draft.name })}
        consequence={t("react.knowledge.limit_trees_detail", "Other types and cards without a type will no longer be able to select categories from these taxonomies.")}
        irreversible={false}
        confirmTone="primary"
        confirmLabel={t("react.knowledge.limit_save", "Limit and save")}
        pendingLabel={saving}
        pending={save.isPending}
        onCancel={() => setConfirmScope(false)}
        onConfirm={() => { setConfirmScope(false); save.mutate(false); }}>
        <ul>{restricting.map(item => <li key={keyOf(item)}>{fullName(item)}</li>)}</ul>
      </ConfirmActionDialog>
      <ConfirmActionDialog
        confirmLabel={t("react.knowledge.hide_values", "Hide the values")}
        confirmTone="primary"
        consequence={t("react.knowledge.hide_values_consequence", "Cards with values in these fields: {count}. The values disappear from the cards, search, exports and assistants. They are kept and return if you bring the field back.", { count: asks?.cards ?? 0 })}
        eyebrow={eyebrow}
        irreversible={false}
        onCancel={() => save.reset()}
        onConfirm={() => save.mutate(true)}
        open={asks !== null}
        pending={save.isPending}
        pendingLabel={saving}
        title={t("react.knowledge.hide_values_question", "Remove fields that have values?")}
      >
        <ul>{asks?.fields.map((field) => <li key={field.key}>{t("react.knowledge.field_in_cards", "{field}: {count} cards", { field: field.label, count: field.cards })}</li>)}</ul>
      </ConfirmActionDialog>
      <ConfirmDialog {...guard} />
    </PageContainer>
  );
}

/** A new type, or the settings of an existing one. */
export function KnowledgeTypeEditorPage() {
  const { t } = useI18n();
  const { baseId = "", typeId } = useParams();
  const manager = useHasPermission("knowledge.manage");
  // The form starts from the newest definition, never from a remembered one.
  const query = useQuery({ queryKey: ["knowledge", "base", baseId, "types"], queryFn: () => fetchBase(baseId), enabled: manager, retry: false, gcTime: 0 });
  if (!manager) return <Navigate replace to="/knowledge" />;
  if (query.isPending) return <PageLoadingState label={t("react.knowledge.loading_base", "Opening the knowledge base")} />;
  const type = query.data?.types.find((item) => item.id === typeId);
  if (!query.data || (typeId && !type)) {
    return <PageContainer width="wide"><DsAlert title={query.error ? errorText(query.error, t) : t("react.knowledge.error_type", "This type does not exist.")} tone="danger" /></PageContainer>;
  }
  return <TypeEditor base={query.data} key={JSON.stringify([baseId, typeId])} type={type} />;
}

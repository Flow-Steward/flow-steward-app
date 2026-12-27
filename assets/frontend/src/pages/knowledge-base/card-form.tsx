import { useId, useRef, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { ChevronRight, Paperclip, Plus, Trash2 } from "lucide-react";
import { Link } from "react-router";

import { ConfirmActionDialog } from "@/components/shared/confirm-action-dialog";
import { DsSelect, MultiCombobox } from "@/components/shared/design-system";
import { Button } from "@/components/ui/button";
import { IconButton } from "@/components/ui/icon-button";
import { WorkflowInputFields } from "@/components/workflow-inputs/workflow-input-fields";
import { useCanReadWorkflowRegistry } from "@/lib/auth/use-is-admin";
import { useI18n } from "@/lib/i18n/useI18n";
import {
  type CardContent,
  type FieldProblem,
  type FieldValues,
  type KnowledgeBaseDetail,
  type LinkedWorkflow,
  type Person,

} from "@/pages/knowledge-base/api";
import { categoryOptions, categoryTrees, usedTrees } from "@/pages/knowledge-base/card-filters";
import { fieldMessages, fromFormValues, toFormField } from "@/pages/knowledge-base/card-fields-model";
import { AddFileDialog, CardSources } from "@/pages/knowledge-base/card-sources";
import type { CardFormValues } from "@/pages/knowledge-base/card-values";
import { basePath, problemText, workflowName } from "@/pages/knowledge-base/labels";
import { RelationRows } from "@/pages/knowledge-base/relation-rows";
import { standardType } from "@/pages/knowledge-base/standard-model";
import { fetchWorkflows } from "@/pages/workflows/shared/api";

function Problems({ id, path, problems }: Readonly<{ id: string; path: string; problems: FieldProblem[] }>) {
  const { t } = useI18n();
  const mine = problems.filter((problem) => problem.path === path || problem.path.startsWith(`${path}[`));
  return mine.length ? <span className="fs-field-helper error" id={id}>{problemText(mine[0], t)}</span> : null;
}

function Field({ label, path, problems, full = false, helper, children }: Readonly<{ label: string; path: string; problems: FieldProblem[]; full?: boolean; helper?: string; children: (id: string, describedBy: string) => ReactNode }>) {
  const id = useId();
  return (
    <div className={full ? "fs-field full" : "fs-field"}>
      <label className="fs-field-label" htmlFor={id}>{label}</label>
      {children(id, `${id}-problem`)}
      {helper ? <span className="fs-field-helper">{helper}</span> : null}
      <Problems id={`${id}-problem`} path={path} problems={problems} />
    </div>
  );
}

/** The type of the card and its fields. Another type hides the values of this one, and they
 * return with it, so nothing typed is lost by looking at another type. */
function TypedFields({ base, values, problems, onChange }: Readonly<{ base: KnowledgeBaseDetail; values: CardFormValues; problems: FieldProblem[]; onChange: (patch: Partial<CardFormValues>) => void }>) {
  const { t } = useI18n();
  const parked = useRef<Record<string, FieldValues>>({});
  const parkedCategories = useRef<Record<string, string[]>>({});
  const [asking, setAsking] = useState<string | null>(null);
  const type = base.types.find((item) => item.id === values.type_id);
  const filled = Object.keys(fromFormValues(type?.fields ?? [], values.fields));
  const choose = (typeId: string) => {
    parked.current[values.type_id] = values.fields;
    parkedCategories.current[values.type_id] = values.categories;
    const allowed = new Set(categoryOptions(base, typeId).map((term) => term.value));
    const categories = [...new Set([...values.categories, ...(parkedCategories.current[typeId] ?? [])])].filter((term) => allowed.has(term));
    onChange({ type_id: typeId, fields: parked.current[typeId] ?? {}, categories });
    setAsking(null);
  };
  const label = t("react.knowledge.entity_type", "Type");
  const waiting = values.type_id ? [] : usedTrees(base.taxonomy?.groups).filter((group) => group.type_ids.length).map((group) => group.name || t("react.knowledge.categories", "Categories"));
  return (
    <>
      <div className="fs-field">
        <span className="fs-field-label">{label}</span>
        <DsSelect
          ariaLabel={label}
          onChange={(typeId) => {
            if (typeId === values.type_id) return;
            const allowed = new Set(categoryOptions(base, typeId).map((term) => term.value));
            if (filled.length || values.categories.some((term) => !allowed.has(term))) setAsking(typeId);
            else choose(typeId);
          }}
          options={[{ value: "", label: t("react.knowledge.no_type", "No type") }, ...base.types.map((item) => ({ value: item.id, label: item.name }))]}
          value={type?.id ?? ""}
        />
        {waiting.length ? <span className="fs-field-helper">{t("react.knowledge.choose_type_first", "Choose a type to select from: {names}", { names: waiting.join(", ") })}</span> : null}
        <Problems id="knowledge-type-problem" path="entity_type" problems={problems} />
      </div>
      {type?.fields.length ? (
        <fieldset className="fs-field-group">
          <legend>{type.name}</legend>
          <div className="fs-field-group-body fs-knowledge-rows">
            <WorkflowInputFields
              errors={fieldMessages(type.fields, problems, t)}
              fields={type.fields.map((field) => toFormField(field, t))}
              onChange={(name, value) => onChange({ fields: { ...values.fields, [name]: value } })}
              values={values.fields}
            />
          </div>
        </fieldset>
      ) : null}
      <ConfirmActionDialog
        confirmLabel={t("react.knowledge.change_type", "Change the type")}
        confirmTone="primary"
        consequence={t("react.knowledge.change_type_consequence", "The values of these fields disappear from this card: {fields}. They are kept and return if you choose the type “{name}” again.", {
          fields: [...(type?.fields ?? []).filter((field) => filled.includes(field.key)).map((field) => field.label),
            ...values.categories.filter((term) => !categoryOptions(base, asking ?? "").some((option) => option.value === term))].join(", "),
          name: type?.name ?? "",
        })}
        eyebrow={base.name}
        irreversible={false}
        onCancel={() => setAsking(null)}
        onConfirm={() => choose(asking ?? "")}
        open={asking !== null}
        pending={false}
        pendingLabel=""
        title={t("react.knowledge.change_type_question", "Change the type of this card?")}
      />
    </>
  );
}

/** One field for each taxonomy of the chosen type, under the name of the taxonomy. */
function CategoryFields({ base, values, problems, onChange }: Readonly<{ base: KnowledgeBaseDetail; values: CardFormValues; problems: FieldProblem[]; onChange: (categories: string[]) => void }>) {
  const { t } = useI18n();
  const trees = categoryTrees(base, values.type_id);
  const offered = new Set(trees.flatMap((tree) => tree.options.map((option) => option.value)));
  const previous = values.categories.filter((term) => !offered.has(term));
  const heading = t("react.knowledge.categories", "Categories");
  return (
    <>
      {trees.map(({ id, name, options }) => {
        const mine = new Set(options.map((option) => option.value));
        const label = name || heading;
        return (
          <div className="fs-field" key={`${values.type_id}/${id}`}>
            <span className="fs-field-label">{label}</span>
            <MultiCombobox
              ariaLabel={label}
              disabled={!options.length}
              keepSearchVisible
              onChange={(selected) => onChange([...values.categories.filter((term) => !mine.has(term)), ...selected])}
              options={options}
              placeholder={options.length ? t("react.knowledge.choose_categories", "Select categories") : t("react.knowledge.empty_tree", "No categories yet")}
              selected={values.categories.filter((term) => mine.has(term))}
            />
          </div>
        );
      })}
      {previous.length || problems.some((problem) => problem.path.startsWith("categories")) ? (
        <div className="fs-field">
          {previous.length ? <span className="fs-field-label">{heading}</span> : null}
          <RemovedTerms onRemove={(term) => onChange(values.categories.filter((item) => item !== term))} terms={previous} />
          <Problems id="knowledge-categories-problem" path="categories" problems={problems} />
        </div>
      ) : null}
    </>
  );
}

/** Values the card still has although nobody can choose them any more. */
function RemovedTerms({ terms, onRemove }: Readonly<{ terms: string[]; onRemove: (term: string) => void }>) {
  const { t } = useI18n();
  return terms.map((term) => (
    <Button key={term} onClick={() => onRemove(term)} size="sm" type="button" variant="secondary">
      {t("react.knowledge.remove_legacy", "No longer available. Remove {name}", { name: term })}
    </Button>
  ));
}

/** The fields the standard of system descriptions fixes. The type follows from the key of
 * the card, so there is nothing to choose. */
function StandardFields({ base, values, problems, onChange }: Readonly<{ base: KnowledgeBaseDetail; values: CardFormValues; problems: FieldProblem[]; onChange: (patch: Partial<CardFormValues>) => void }>) {
  const { t } = useI18n();
  const { standard } = values;
  const type = standardType(base, standard);
  if (!standard || !type) return null;
  return (
    <fieldset className="fs-field-group">
      <legend>{type.name}</legend>
      <div className="fs-field-group-body fs-knowledge-rows">
        <WorkflowInputFields
          errors={fieldMessages(type.fields, problems, t, "standard")}
          fields={type.fields.map((field) => toFormField(field, t))}
          onChange={(name, value) => onChange({ standard: { ...standard, fields: { ...standard.fields, [name]: value } } })}
          values={standard.fields}
        />
        <Problems id="knowledge-manifest-problem" path="standard.manifest" problems={problems} />
      </div>
    </fieldset>
  );
}

/** The workflows a card explains. One that was deleted stays in the card, marked. */
function LinkedWorkflows({ values, onChange }: Readonly<{ values: LinkedWorkflow[]; onChange: (workflows: LinkedWorkflow[]) => void }>) {
  const { t } = useI18n();
  const readable = useCanReadWorkflowRegistry();
  const workflows = useQuery({ queryKey: ["workflows", "names"], queryFn: () => fetchWorkflows({ enabledOnly: false, search: "", summary: true }), enabled: readable });
  const known = new Map((workflows.data ?? []).map((item) => [item.workflow_id, item.display_name || item.workflow_id]));
  values.forEach((item) => known.set(item.workflow_id, workflowName(item, t)));
  if (!readable && !values.length) return null;
  const label = t("react.knowledge.about_workflow", "Workflow it explains");
  return (
    <div className="fs-field">
      <span className="fs-field-label">{label}</span>
      <MultiCombobox
        ariaLabel={label}
        disabled={!readable}
        loading={readable && workflows.isPending}
        loadingLabel={label}
        onChange={(ids) => onChange(ids.map((id) => values.find((item) => item.workflow_id === id) ?? { workflow_id: id, name: known.get(id) ?? id, missing: false }))}
        options={[...known].map(([value, name]) => ({ value, label: name }))}
        placeholder={t("react.knowledge.choose_workflow", "Choose a workflow")}
        selected={values.map((item) => item.workflow_id)}
      />
      <span className="fs-field-helper">{t("react.knowledge.about_workflow_helper", "An assistant reads this card before it changes the workflow.")}</span>
    </div>
  );
}

/** The simple card: a title and a text are enough, the rest helps to find and maintain it. */
export function CardForm({
  base,
  cardId,
  people,
  values,
  problems,
  onChange,
}: Readonly<{
  base: KnowledgeBaseDetail;
  cardId?: string;
  /** Who can be responsible; only an administrator chooses. */
  people: Person[];
  values: CardFormValues;
  problems: FieldProblem[];
  onChange: (values: CardFormValues) => void;
}>) {
  const { t } = useI18n();
  const listId = useId();
  const extra = [values.workflows.length, values.valid_from, values.valid_to, ...values.relations.map((item) => item.card_id)].some(Boolean);
  const [more, setMore] = useState(extra);
  const [attaching, setAttaching] = useState(false);
  const set = (patch: Partial<CardFormValues>) => onChange({ ...values, ...patch });
  const setSource = (index: number, patch: Partial<CardContent["sources"][number]>) =>
    set({ sources: values.sources.map((source, at) => (at === index ? { ...source, ...patch } : source)) });
  const described = standardType(base, values.standard);
  const input = (key: "title" | "review_by" | "valid_from" | "valid_to", type = "text", placeholder = "") =>
    (id: string, describedBy: string) => (
      <input aria-describedby={describedBy} className="fs-input" id={id} onChange={(event) => set({ [key]: event.target.value })} placeholder={placeholder} type={type} value={values[key]} />
    );
  const tags = base.taxonomy?.tags ?? base.tags.map((item) => item.name);
  const oldTags = values.tags.filter((tag) => !tags.includes(tag));
  const tagsLabel = t("react.knowledge.tags", "Tags");
  return (
    <div className="fs-dialog-form">
      {base.types.length ? <TypedFields base={base} onChange={set} problems={problems} values={values} /> : null}
      <Field label={t("react.knowledge.card_title", "Title")} path="title" problems={problems}>
        {input("title", "text", t("react.knowledge.card_title_example", "Stay with a dog"))}
      </Field>
      <CategoryFields base={base} onChange={(categories) => set({ categories })} problems={problems} values={values} />
      <Field
        helper={described?.text.hint ?? t("react.knowledge.card_text_helper", "Write the whole rule, with numbers and exceptions. An assistant answers from this text.")}
        label={described?.text.label ?? t("react.knowledge.card_text", "Text")}
        path="description"
        problems={problems}
      >
        {(id, describedBy) => <textarea aria-describedby={describedBy} className="fs-textarea" id={id} onChange={(event) => set({ description: event.target.value })} rows={12} value={values.description} />}
      </Field>
      <StandardFields base={base} onChange={set} problems={problems} values={values} />
      {/* A described card names its sources in the fields of the standard. */}
      {described && !values.sources.length ? null : <fieldset className="fs-field-group">
        <legend>{t("react.knowledge.sources", "Sources")}</legend>
        <div className="fs-field-group-body fs-knowledge-rows">
          {values.sources.map((source, index) => source.file_id ? (
            <div className="fs-knowledge-row file" key={index}>
              <span className="fs-knowledge-file-name"><CardSources baseId={base.id} sources={[source]} /></span>
              <input aria-label={t("react.knowledge.page_of", "Page of {name}", { name: source.title })} className="fs-input" inputMode="numeric" min={1} onChange={(event) => setSource(index, { page: Number(event.target.value) || undefined })} placeholder={t("react.knowledge.page", "Page")} type="number" value={source.page ?? ""} />
              <IconButton icon={Trash2} label={t("react.knowledge.remove", "Remove")} onClick={() => set({ sources: values.sources.filter((_, at) => at !== index) })} />
            </div>
          ) : (
            <div className="fs-knowledge-row" key={index}>
              <input aria-label={t("react.knowledge.source_name", "Document or person")} className="fs-input" onChange={(event) => setSource(index, { title: event.target.value })} placeholder={t("react.knowledge.source_example", "Price list 2027")} value={source.title} />
              <input aria-label={t("react.knowledge.source_link", "Link")} className="fs-input" inputMode="url" onChange={(event) => setSource(index, { url: event.target.value })} placeholder="https://" value={source.url} />
              <IconButton icon={Trash2} label={t("react.knowledge.remove", "Remove")} onClick={() => set({ sources: values.sources.filter((_, at) => at !== index) })} />
            </div>
          ))}
          <div className="fs-knowledge-actions">
            <Button onClick={() => setAttaching(true)} size="sm" type="button" variant="secondary">
              <Paperclip aria-hidden="true" />{t("react.knowledge.attach_file", "Attach a document")}
            </Button>
            <Button onClick={() => set({ sources: [...values.sources, { title: "", url: "" }] })} size="sm" type="button" variant="secondary">
              <Plus aria-hidden="true" />{t("react.knowledge.add_source", "Add a source")}
            </Button>
          </div>
          <Problems id={`${listId}-sources`} path="sources" problems={problems} />
        </div>
      </fieldset>}
      {attaching ? (
        <AddFileDialog
          audience={base.audience}
          baseId={base.id}
          manager={people.length > 0}
          onAdded={(file) => {
            setAttaching(false);
            set({ sources: [...values.sources, {
              title: file.name,
              url: "",
              file_id: file.file_id,
              version: file.version,
              latest_version: file.latest_version,
              admins_only: file.admins_only,
              can_open: people.length > 0 || !file.admins_only,
              content_type: file.content_type,
              size_bytes: file.size_bytes,
            }] });
          }}
          onClose={() => setAttaching(false)}
        />
      ) : null}
      <div className="fs-form-grid">
        <div className="fs-field">
          <span className="fs-field-label">{tagsLabel}</span>
          <MultiCombobox
            ariaLabel={tagsLabel}
            disabled={!tags.length}
            keepSearchVisible
            onChange={(selected) => set({ tags: [...oldTags, ...selected] })}
            options={tags.map((name) => ({ label: name, value: name }))}
            placeholder={tags.length ? tagsLabel : t("react.knowledge.empty_tags", "No tags yet")}
            selected={values.tags.filter((tag) => !oldTags.includes(tag))}
          />
          {tags.length ? null : people.length
            ? <Link className="fs-link" rel="noopener" target="_blank" to={`${basePath(base.id)}/taxonomies`}>{t("react.knowledge.open_trees", "Open Taxonomies in a new tab")}</Link>
            : <span className="fs-field-helper">{t("react.knowledge.terms_by_admin", "An administrator adds tags and categories.")}</span>}
          <RemovedTerms onRemove={(term) => set({ tags: values.tags.filter((tag) => tag !== term) })} terms={oldTags} />
          <Problems id="knowledge-tags-problem" path="tags" problems={problems} />
        </div>
        <Field helper={t("react.knowledge.review_helper", "After this day the card is marked for review.")} label={t("react.knowledge.review_by", "Check by")} path="review_by" problems={problems}>
          {input("review_by", "date")}
        </Field>
        {people.length ? (
          <div className="fs-field">
            <span className="fs-field-label">{t("react.knowledge.owner", "Responsible person")}</span>
            <DsSelect
              ariaLabel={t("react.knowledge.owner", "Responsible person")}
              onChange={(owner) => set({ owner_user_id: owner })}
              options={people.map((person) => ({ value: person.id, label: person.name || person.username }))}
              placeholder={t("react.knowledge.owner_author", "The author")}
              searchable
              value={values.owner_user_id}
            />
          </div>
        ) : null}
      </div>
      <details className="fs-settings-section" onToggle={(event) => setMore(event.currentTarget.open)} open={more}>
        <summary>
          <ChevronRight aria-hidden="true" className="fs-disclosure-chevron" />
          {t("react.knowledge.more", "Validity and links")}
        </summary>
        <div className="fs-settings-section-body">
          <div className="fs-form-grid">
            <Field label={t("react.knowledge.valid_from", "Valid from")} path="valid_from" problems={problems}>{input("valid_from", "date")}</Field>
            <Field label={t("react.knowledge.valid_to", "Valid until")} path="valid_to" problems={problems}>{input("valid_to", "date")}</Field>
          </div>
          <LinkedWorkflows onChange={(workflows) => set({ workflows })} values={values.workflows} />
          <Problems id={`${listId}-workflows`} path="workflows" problems={problems} />
          <fieldset className="fs-field-group">
            <legend>{t("react.knowledge.links", "Links to other cards")}</legend>
            <div className="fs-field-group-body">
              <RelationRows base={base} cardId={cardId} onChange={(relations) => set({ relations })} typeId={values.type_id} values={values.relations} />
              <Problems id={`${listId}-relations`} path="relations" problems={problems} />
            </div>
          </fieldset>
        </div>
      </details>
    </div>
  );
}

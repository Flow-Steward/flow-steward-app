import type { CardListSettings, CardType, FieldInput, FieldKind, FieldKindRules, FieldSettings, TypeField, TypeInput } from "@/pages/knowledge-base/api";

/** A field while it is edited. `id` lasts for the editing only; `key` comes with saving. */
export type FieldDraft = FieldSettings & {
  id: string;
  key: string;
  label: string;
  kind: FieldKind;
  required: boolean;
  /** One choice per line. */
  options: string;
  fields: FieldDraft[];
};

export type ListDraft = { columns: string[]; filters: string[]; sort: string };
/** Columns, filters and the sort name a field by its `id`, or are a fixed name. */
export type TypeDraft = { name: string; fields: FieldDraft[]; removed: FieldDraft[]; list: ListDraft | null };

export const LIST_COLUMNS = ["categories", "tags", "owner", "updated", "review_by"];
export const LIST_FILTERS = ["category", "tag", "owner", "review"];
export const LIST_SORTS = ["title", "updated", "review_by"];
const NESTED: readonly FieldKind[] = ["group", "rows"];

export const isNested = (kind: FieldKind) => NESTED.includes(kind);
export const hasOptions = (kind: FieldKind) => kind === "choice" || kind === "choices";

let counter = 0;
const newId = () => `new:${(counter += 1)}`;

function toDraft(field: TypeField): FieldDraft {
  const { key, label, kind, required, search, meaning, filter, sort, import_key } = field;
  return { id: key, key, label, kind, required, search, meaning, filter, sort, import_key, options: field.options.join("\n"), fields: field.fields.map(toDraft) };
}

export function newField(rules?: FieldKindRules): FieldDraft {
  const field = { id: newId(), key: "", label: "", kind: "text" as const, required: false, import_key: false, options: "", fields: [] };
  return { ...field, ...settingsOf(rules) };
}

function settingsOf(rules?: FieldKindRules): Omit<FieldSettings, "import_key"> {
  return { search: rules?.search ?? true, meaning: rules?.meaning ?? true, filter: rules?.filter_default ?? false, sort: rules?.sort_default ?? false };
}

/** Another kind starts with its own settings. */
export function withKind(field: FieldDraft, kind: FieldKind, rules?: FieldKindRules): FieldDraft {
  const fields = isNested(kind) && !field.fields.length ? [newField()] : field.fields;
  return { ...field, kind, ...settingsOf(rules), import_key: false, fields };
}

export function toTypeDraft(type?: CardType): TypeDraft {
  if (!type) return { name: "", fields: [], removed: [], list: null };
  const bare = (name: string) => name.replace(/^(-?)f\./, "$1");
  return {
    name: type.name,
    fields: type.fields.map(toDraft),
    removed: (type.removed_fields ?? []).map(toDraft),
    list: type.list.chosen ? { columns: type.list.columns.map(bare), filters: type.list.filters.map(bare), sort: bare(type.list.sort) } : null,
  };
}

/** What the list shows until an administrator chooses: the title and the filterable fields. */
export function shownList(draft: TypeDraft): ListDraft {
  const present = new Set(draft.fields.map((field) => field.id));
  const fits = (fixed: string[]) => (name: string) => fixed.includes(name) || present.has(name);
  if (draft.list) {
    const sort = draft.list.sort.replace(/^-/, "");
    return {
      columns: draft.list.columns.filter(fits(LIST_COLUMNS)),
      filters: draft.list.filters.filter(fits(LIST_FILTERS)),
      sort: fits(LIST_SORTS)(sort) ? draft.list.sort : "title",
    };
  }
  const named = draft.fields.filter((field) => field.filter).map((field) => field.id);
  return { columns: named, filters: ["category", "tag", ...named], sort: "title" };
}

/** A field that starts or stops being a filter does so in a chosen list as well. */
export function withFields(draft: TypeDraft, fields: FieldDraft[]): Pick<TypeDraft, "fields" | "list"> {
  if (!draft.list) return { fields, list: null };
  const before = new Map(draft.fields.map((field) => [field.id, field.filter]));
  const changed = fields.filter((field) => field.filter !== (before.get(field.id) ?? false));
  const off = new Set(changed.filter((field) => !field.filter).map((field) => field.id));
  const kept = draft.list.filters.filter((name) => !off.has(name));
  const on = changed.filter((field) => field.filter && !kept.includes(field.id)).map((field) => field.id);
  return { fields, list: { ...draft.list, filters: [...kept, ...on] } };
}

/** What the list filters by is a filter of the field too. */
export function withList(draft: TypeDraft, list: ListDraft): Pick<TypeDraft, "fields" | "list"> {
  return { fields: draft.fields.map((field) => (list.filters.includes(field.id) ? { ...field, filter: true } : field)), list };
}

/** The key is for assistants and files; people see the name. */
function keyFrom(label: string, taken: Set<string>): string {
  const plain = label.normalize("NFKD").replaceAll(/[^\x20-\x7e]/g, "").toLowerCase();
  const stem = plain.replaceAll(/[^a-z0-9]+/g, "_").replaceAll(/^_+|_+$/g, "").slice(0, 50);
  const start = /^[a-z]/.test(stem) ? stem : `field_${stem}`.replace(/_+$/, "");
  let key = start;
  for (let number = 2; taken.has(key); number += 1) key = `${start}_${number}`;
  taken.add(key);
  return key;
}

function withKeys(fields: FieldDraft[], taken: Set<string>): FieldDraft[] {
  return fields.map((field) => ({ ...field, key: field.key || keyFrom(field.label, taken), fields: withKeys(field.fields, new Set(field.fields.map((item) => item.key).filter(Boolean))) }));
}

function toField(field: FieldDraft): FieldInput {
  const { key, label, kind, required, search, meaning, filter, sort, import_key } = field;
  return {
    key,
    label: label.trim(),
    kind,
    required,
    search,
    meaning,
    filter,
    sort,
    import_key,
    ...(hasOptions(kind) ? { options: field.options.split("\n").map((item) => item.trim()).filter(Boolean) } : {}),
    ...(isNested(kind) ? { fields: field.fields.map(toField) } : {}),
  };
}

export function toTypeInput(draft: TypeDraft, revision?: number): TypeInput {
  // The key of a field that was taken out belongs to its hidden values.
  const taken = new Set([...draft.fields, ...draft.removed].map((field) => field.key).filter(Boolean));
  const fields = withKeys(draft.fields, taken);
  const keys = new Map(fields.map((field) => [field.id, `f.${field.key}`]));
  const named = (name: string) => keys.get(name) ?? name;
  const shown = shownList(draft);
  const list: CardListSettings | null = draft.list && {
    columns: shown.columns.map(named),
    filters: shown.filters.map(named),
    sort: shown.sort.startsWith("-") ? `-${named(shown.sort.slice(1))}` : named(shown.sort),
  };
  // What the list filters or sorts by has to be allowed for the field too.
  const used = (name: string, names: string[]) => names.some((item) => item.replace(/^-/, "") === name);
  return {
    name: draft.name.trim(),
    fields: fields.map((field) =>
      toField({ ...field, filter: field.filter || used(field.id, shown.filters), sort: field.sort || used(field.id, [shown.sort]) }),
    ),
    list,
    ...(revision === undefined ? {} : { revision }),
  };
}

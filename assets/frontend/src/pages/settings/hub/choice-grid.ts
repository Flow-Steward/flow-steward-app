import { firstStringFromUnknownValue, isTruthy } from "@/lib/utils/unknown-values";
import { choiceLabel, normalizeChoiceOptions, type ChoiceOption } from "@/pages/settings/hub/choice-options";
import { isSameOriginApiPath, reportMapping } from "@/pages/settings/hub/resource-report";

/**
 * The `choice_grid` declaration and the grids a module serves for it (ADR 0082,
 * section 6). The declaration holds the paths and the actions that call them; the
 * module's answer holds what the grid shows: columns, rows (optionally a tree),
 * cells, their choices and which cells and actions are offered. The server
 * validates the declaration at registration; paths are checked again here before
 * they reach a request, and every value filled into a path is percent-encoded.
 */

/** `check` is one tick, its value `"true"` or `"false"` (a field of an answer only). */
export type ChoiceGridFieldType = "check" | "multi_select" | "radio" | "reference" | "select" | "text";

/** A field is shown only while another field holds one of `values`. */
export type ChoiceGridCondition = { field: string; values: string[] };

export type ChoiceGridField = {
  /** The value an action dialog starts with (from the module's answer). */
  defaultValue: ChoiceGridFieldValue | null;
  key: string;
  label: string;
  options: ChoiceOption[];
  optionsPath: string;
  required: boolean;
  search: boolean;
  type: ChoiceGridFieldType;
  visibleWhen: ChoiceGridCondition | null;
};

/** A field value: one choice or text, or several choices of a `multi_select`. */
export type ChoiceGridFieldValue = string | string[];

/** What choosing an option of a form field sets: cell values (of the answer or of a section) and other fields' values. */
export type ChoiceGridEffect = {
  cells: { column: string; row: string; section: string; value: boolean | string }[];
  fields: Record<string, ChoiceGridFieldValue>;
};

/** A field of an answered grid, shown above its cells and sent with Save. */
export type ChoiceGridFormField = ChoiceGridField & {
  /** Shown (and sent) only while this column's own mode is on. */
  columnMode: string;
  editable: boolean;
  effects: Record<string, ChoiceGridEffect>;
  modeGated: boolean;
  value: ChoiceGridFieldValue;
};

/** A message the answer shows above the grid. */
export type ChoiceGridNotice = {
  /** Shown only while this column's own mode is on. */
  columnMode: string;
  modeGated: boolean;
  text: string;
  tone: "info" | "warning";
  visibleWhen: ChoiceGridCondition | null;
};

/** A further Save button: the body names its key as `option`. */
export type ChoiceGridSaveOption = { key: string; label: string; modeGated: boolean; visibleWhen: ChoiceGridCondition | null };

export type ChoiceGridPlacement = "column" | "grid" | "item" | "list" | "row";

export type ChoiceGridAction = {
  confirm: string;
  fields: ChoiceGridField[];
  key: string;
  label: string;
  method: "DELETE" | "POST";
  modeGated: boolean;
  opensItem: boolean;
  path: string;
  placement: ChoiceGridPlacement;
  successText: string;
};

export type ChoiceGridDeclaration = {
  actions: ChoiceGridAction[];
  childrenPath: string;
  dataPath: string;
  description: string;
  /** A grid without a list whose `{item}` comes from the page address (`?item=`). */
  itemFromQuery: boolean;
  key: string;
  /** `side`: the open item is drawn beside the list (master and detail). */
  list: { emptyText: string; layout: "below" | "side"; listPath: string; openInline: boolean } | null;
  savePath: string;
  title: string;
};

export type ChoiceGridSurface = {
  description: string;
  grids: ChoiceGridDeclaration[];
  kind: "choice_grid";
  mode: { description: string; label: string } | null;
};

/** Texts of an action the module's answer gives (its language, its field options). */
export type ChoiceGridActionText = {
  confirm: string;
  fields: Record<string, { label: string; options: ChoiceOption[] | null; value: unknown }>;
  label: string;
  successText: string;
};

export type ChoiceGridColumn = {
  actions: string[];
  description: string;
  editable: boolean;
  id: string;
  label: string;
  modeGated: boolean;
  /** A toggle on the column that makes its mode-gated cells and fields available. */
  modeLabel: string;
  /** Shown only while a choice cell of the answer holds the column's id (or its mode is on). */
  shownIfChosen: boolean;
  /** The toggle's label while the mode is on (else `modeLabel`). */
  modeOnLabel: string;
  /** Its share of the table's width in percent (0: automatic). */
  width: number;
  /** Its cells centered (a larger hit area for a tick). */
  align: "center" | "start";
};

/** A short mark on a row: text, a tone, and an app path it links to (optional). */
export type ChoiceGridBadge = { label: string; path: string; title: string; tone: "info" | "success" | "warning" };

export type ChoiceGridRow = Omit<ChoiceGridColumn, "align" | "modeLabel" | "modeOnLabel" | "shownIfChosen" | "width"> & {
  badges: ChoiceGridBadge[];
  expanded: boolean;
  /** A label shared by consecutive rows, drawn once in a leading column. */
  group: string;
  hasChildren: boolean;
  /** Sections shown only while this row is expanded (its toggle button; one row at a time). */
  expands: string[];
  /** The toggle's name and its hint. */
  expandLabel: string;
  expandHint: string;
  /** An item of the same list the row's button opens in place of the open one. */
  openItem: string;
  /** The label of that button. */
  openLabel: string;
  parent: string;
};

/** How a section draws its rows: a table, or one line of labelled ticks per row group. */
export type ChoiceGridSectionLayout = "checklist" | "table";

/** A further table of the same answer, saved with the others by one Save. */
export type ChoiceGridSection = {
  cells: Map<string, ChoiceGridCell>;
  /** Drawn folded under its title, which opens it. */
  collapsible: boolean;
  /** A collapsible section starts folded. */
  collapsed: boolean;
  columns: ChoiceGridColumn[];
  description: string;
  emptyText: string;
  groupHeader: string;
  key: string;
  layout: ChoiceGridSectionLayout;
  /** The share in percent of the row header and of the group column (0: automatic). */
  rowHeaderWidth: number;
  groupWidth: number;
  /** The column whose mode toggle (`mode_label`) is drawn on the section's heading, its fields and hint under it. */
  modeColumn: string;
  /** The answer's mode toggle is drawn on this section's heading. */
  modeToggle: boolean;
  rowHeader: string;
  rows: ChoiceGridRow[];
  title: string;
};

/** Save asks its question only while every choice cell of `section` holds `value`. */
export type ChoiceGridConfirmCondition = { section: string; value: string };

export type ChoiceGridCellKind = "check" | "choice" | "mark" | "text";

export type ChoiceGridCell = {
  /** Asked before a `choice` cell takes one of these values, by value. */
  confirm: Record<string, string>;
  editable: boolean;
  /** Shown greyed while the cell's value equals `inheritedWhen`. */
  inherited: string;
  inheritedWhen: boolean | string;
  /** While inherited, show the value of the nearest row above whose same cell holds its own. */
  inheritParent: boolean;
  /** An overriding value (not `inheritedWhen`) offers a Reset back to it. */
  resettable: boolean;
  kind: ChoiceGridCellKind;
  modeGated: boolean;
  /** What choosing a value of a `choice` cell sets, as a field's effects do (by value). */
  effects: Record<string, ChoiceGridEffect>;
  /** The name of the choice set (in `choices`) a `choice` cell offers. */
  options: string;
  value: boolean | string;
};

/** The page's description and mode texts as a module answers them. */
/** A link the page description ends with (an app path). */
export type ChoiceGridLink = { label: string; path: string };

export type ChoiceGridPageTexts = { description: string; link: ChoiceGridLink | null; modeDescription: string; modeLabel: string };

export type ChoiceGridData = {
  actionTexts: Record<string, ChoiceGridActionText>;
  actions: string[];
  /** A link above the grid back to the page it was opened from (an app path). */
  back: { label: string; path: string } | null;
  /** The label of a toggle that keeps only the rows holding their own value or a change. */
  changesFilterLabel: string;
  /** How an inherited value is shown; `{value}` is its label. */
  inheritedTemplate: string;
  /** One short line under the description (what the item is, how it is used). */
  status: string;
  /** A text field drawn as the heading, in place of the title (an editable name). */
  titleField: string;
  cells: Map<string, ChoiceGridCell>;
  choices: Record<string, ChoiceOption[]>;
  columns: ChoiceGridColumn[];
  description: string;
  emptyText: string;
  /** Fields above the cells; their values are sent with Save as `fields`. */
  fields: ChoiceGridFormField[];
  /** A toggle of this grid alone that makes its mode-gated cells and fields available;
   * with `confirm`, turning it on asks first (`confirm_title` the question's title). */
  mode: {
    confirm: string;
    /** The label of the button that turns the mode on after the question (else Continue). */
    confirmActionLabel: string;
    /** `danger` draws the question as a warning with a danger button. */
    confirmTone: "danger" | "neutral";
    confirmTitle: string;
    /** Text the reader must type before the question lets them continue. */
    confirmTypeToContinue: string;
    description: string;
    label: string;
  } | null;
  notices: ChoiceGridNotice[];
  /** Asked before Save sends the changes. */
  saveConfirm: string;
  /** When set, the question is asked only while this holds. */
  saveConfirmWhen: ChoiceGridConfirmCondition | null;
  /** When set, the question is asked only while a field holds one of the values. */
  saveConfirmFieldWhen: ChoiceGridCondition | null;
  /** Tables drawn instead of the answer's own columns, rows and cells. */
  sections: ChoiceGridSection[];
  saveOptions: ChoiceGridSaveOption[];
  searchable: boolean;
  /** Page texts in the reader's language; empty ones keep the declared text. */
  page: ChoiceGridPageTexts;
  revision: string;
  rowHeader: string;
  rows: ChoiceGridRow[];
  searchPlaceholder: string;
  title: string;
};

export type ChoiceGridItem = {
  actions: string[];
  description: string;
  /** The heading the item is listed under (consecutive items of one group). */
  group: string;
  /** Values the list's filters match, by filter id. */
  filterValues: Record<string, string>;
  id: string;
  label: string;
  /** Whether choosing the item opens its grid. */
  openable: boolean;
  /** Texts of the list's further columns, by column id. */
  values: Record<string, string>;
};

export type ChoiceGridList = {
  actionTexts: Record<string, ChoiceGridActionText>;
  actions: string[];
  /** Further columns after the item's name. */
  columns: { id: string; label: string }[];
  description: string;
  emptyText: string;
  /** Choices above the list that keep only the items holding the chosen value. */
  filters: { id: string; label: string; options: ChoiceOption[] }[];
  itemHeader: string;
  items: ChoiceGridItem[];
  /** Items shown per page of each group (0: every item). */
  pageSize: number;
  /** Page texts in the reader's language; empty ones keep the declared text. */
  page: ChoiceGridPageTexts;
  searchable: boolean;
  searchPlaceholder: string;
  title: string;
};

const KEY = /^[a-z][a-z0-9_]{0,63}$/;
const TOKEN = /\{([A-Za-z_]\w*)\}/g;
const PLACEMENTS = new Set<ChoiceGridPlacement>(["column", "grid", "item", "list", "row"]);
const FIELD_TYPES = new Set<ChoiceGridFieldType>(["check", "multi_select", "radio", "reference", "select", "text"]);
const OPTION_FIELD_TYPES = new Set<ChoiceGridFieldType>(["multi_select", "radio", "select"]);
const MAX_FIELDS = 16;
const CELL_KINDS = new Set<ChoiceGridCellKind>(["check", "choice", "mark", "text"]);
const PLACEMENT_TOKENS: Record<ChoiceGridPlacement, string[]> = {
  column: ["column", "item"],
  grid: ["item"],
  item: ["item"],
  list: [],
  row: ["item", "row"],
};
/** Bounds of one answer: more than this is cut, never drawn. */
const MAX_COLUMNS = 100;
const MAX_ROWS = 5000;
const MAX_SECTIONS = 32;
const MAX_FILTERS = 8;

function text(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

function list(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function keys(value: unknown): string[] {
  return list(value).map(text).filter((key) => KEY.test(key));
}

/** A declared path, if it is same-origin and carries only `allowed` tokens as whole segments. */
export function checkedPath(value: unknown, allowed: readonly string[]): string {
  const path = text(value);
  if (!isSameOriginApiPath(path) || /[?#]/.test(path)) return "";
  const segments = path.split("/");
  const tokens = [...path.matchAll(TOKEN)].map((match) => match[1]);
  if (tokens.some((token) => !allowed.includes(token) || !segments.includes(`{${token}}`))) return "";
  if (new Set(tokens).size !== tokens.length) return "";
  return path.replaceAll(TOKEN, "").includes("{") || path.replaceAll(TOKEN, "").includes("}") ? "" : path;
}

/** Fill a path's tokens; null when one has no value, so nothing is called. */
export function resolveGridPath(path: string, values: Readonly<Record<string, string>>): string | null {
  let missing = false;
  const resolved = path.replaceAll(TOKEN, (_whole, token: string) => {
    const value = values[token] ?? "";
    if (!value) missing = true;
    return encodeURIComponent(value);
  });
  return missing ? null : resolved;
}

function normalizeCondition(value: unknown): ChoiceGridCondition | null {
  const record = reportMapping(value);
  const field = text(record?.field);
  const values = list(record?.values).map(text).filter(Boolean);
  return KEY.test(field) && values.length ? { field, values } : null;
}

/** Whether a field, notice or option with `condition` is shown for these field values. */
export function conditionHolds(condition: ChoiceGridCondition | null, values: Readonly<Record<string, ChoiceGridFieldValue>>): boolean {
  if (!condition) return true;
  const current = values[condition.field];
  const held = Array.isArray(current) ? current : [current ?? ""];
  return held.some((value) => condition.values.includes(value));
}

function normalizeField(value: unknown): ChoiceGridField | null {
  const record = reportMapping(value);
  if (!record) return null;
  const key = text(record.key);
  const type = (text(record.type) || "text") as ChoiceGridFieldType;
  if (!KEY.test(key) || !FIELD_TYPES.has(type)) return null;
  const optionsPath = type === "reference" ? checkedPath(record.options_path, []) : "";
  if (type === "reference" && !optionsPath) return null;
  return {
    defaultValue: null,
    key,
    label: text(record.label) || key,
    options: OPTION_FIELD_TYPES.has(type) ? normalizeChoiceOptions(record.options) : [],
    optionsPath,
    required: record.required === true,
    search: type === "reference" && record.search === true,
    type,
    visibleWhen: normalizeCondition(record.visible_when),
  };
}

function fieldValue(value: unknown, type: ChoiceGridFieldType): ChoiceGridFieldValue {
  if (type === "check") return value === true || value === "true" ? "true" : "false";
  if (type === "multi_select") return list(value).map((item) => firstStringFromUnknownValue([item, ""]).trim()).filter(Boolean);
  return firstStringFromUnknownValue([value, ""]).trim();
}

function normalizeEffects(value: unknown, fieldTypes: ReadonlyMap<string, ChoiceGridFieldType>): Record<string, ChoiceGridEffect> {
  const result: Record<string, ChoiceGridEffect> = {};
  for (const [option, raw] of Object.entries(reportMapping(value) ?? {})) {
    const effect = reportMapping(raw);
    if (!option || !effect) continue;
    const cells = list(effect.cells)
      .map((item) => {
        const cell = reportMapping(item);
        const row = firstStringFromUnknownValue([cell?.row, ""]).trim();
        const column = firstStringFromUnknownValue([cell?.column, ""]).trim();
        if (!cell || !row || !column) return null;
        return { column, row, section: text(cell.section), value: typeof cell.value === "boolean" ? cell.value : firstStringFromUnknownValue([cell.value, ""]).trim() };
      })
      .filter(isTruthy);
    const fields: Record<string, ChoiceGridFieldValue> = {};
    for (const [key, fieldRaw] of Object.entries(reportMapping(effect.fields) ?? {})) {
      // A choice cell's effects name fields before the fields are read: text, or a list.
      const type = fieldTypes.get(key) ?? (fieldTypes.size ? undefined : Array.isArray(fieldRaw) ? "multi_select" : "text");
      if (type) fields[key] = fieldValue(fieldRaw, type);
    }
    result[option] = { cells, fields };
  }
  return result;
}

function normalizeFormFields(value: unknown): ChoiceGridFormField[] {
  const raws = list(value).slice(0, MAX_FIELDS);
  const fields = raws.map(normalizeField);
  const types = new Map(fields.filter(isTruthy).map((field) => [field.key, field.type]));
  const seen = new Set<string>();
  const result: ChoiceGridFormField[] = [];
  fields.forEach((field, index) => {
    if (!field || field.type === "reference" || seen.has(field.key)) return;
    seen.add(field.key);
    const record = reportMapping(raws[index]) ?? {};
    result.push({
      ...field,
      columnMode: firstStringFromUnknownValue([record.column_mode, ""]).trim(),
      editable: record.editable !== false,
      effects: normalizeEffects(record.effects, types),
      modeGated: record.mode_gated === true,
      value: fieldValue(record.value, field.type),
    });
  });
  return result;
}

function normalizeNotices(value: unknown): ChoiceGridNotice[] {
  return list(value)
    .map((raw) => {
      const record = reportMapping(raw);
      const noticeText = text(record?.text);
      if (!record || !noticeText) return null;
      return {
        columnMode: text(record.column_mode),
        modeGated: record.mode_gated === true,
        text: noticeText,
        tone: record.tone === "warning" ? "warning" : "info",
        visibleWhen: normalizeCondition(record.visible_when),
      } satisfies ChoiceGridNotice;
    })
    .filter(isTruthy);
}

function normalizeSaveOptions(value: unknown): ChoiceGridSaveOption[] {
  return list(value)
    .map((raw) => {
      const record = reportMapping(raw);
      const key = text(record?.key);
      if (!record || !KEY.test(key)) return null;
      return { key, label: text(record.label) || key, modeGated: record.mode_gated === true, visibleWhen: normalizeCondition(record.visible_when) };
    })
    .filter(isTruthy);
}

function normalizeAction(value: unknown, hasList: boolean, itemToken = false): ChoiceGridAction | null {
  const record = reportMapping(value);
  if (!record) return null;
  const key = text(record.key);
  const placement = (text(record.placement) || "grid") as ChoiceGridPlacement;
  const method = (text(record.method) || "POST").toUpperCase();
  if (!KEY.test(key) || !PLACEMENTS.has(placement) || (method !== "POST" && method !== "DELETE")) return null;
  if ((placement === "item" || placement === "list") && !hasList) return null;
  const allowed = PLACEMENT_TOKENS[placement].filter((token) => token !== "item" || hasList || itemToken);
  const path = checkedPath(record.path, allowed);
  if (!path) return null;
  return {
    confirm: text(record.confirm),
    fields: method === "POST" ? list(record.fields).map(normalizeField).filter(isTruthy) : [],
    key,
    label: text(record.label) || key,
    method,
    modeGated: record.mode_gated === true,
    opensItem: placement === "list" && record.opens_item === true,
    path,
    placement,
    successText: text(record.success_text),
  };
}

function normalizeGrid(value: unknown): ChoiceGridDeclaration | null {
  const record = reportMapping(value);
  if (!record) return null;
  const key = text(record.key);
  const listing = reportMapping(record.list);
  const itemFromQuery = !listing && record.item_from_query === true;
  const tokens = listing || itemFromQuery ? ["item"] : [];
  const dataPath = checkedPath(record.data_path, tokens);
  if (!KEY.test(key) || !dataPath) return null;
  const listPath = listing ? checkedPath(listing.list_path, []) : "";
  if (listing && !listPath) return null;
  const optional = (name: string) => (record[name] === undefined || record[name] === null ? "" : checkedPath(record[name], tokens));
  return {
    actions: list(record.actions).map((item) => normalizeAction(item, Boolean(listing), itemFromQuery)).filter(isTruthy),
    childrenPath: optional("children_path"),
    dataPath,
    description: text(record.description),
    itemFromQuery,
    key,
    list: listing
      ? { emptyText: text(listing.empty_text), layout: listing.layout === "side" ? "side" : "below", listPath, openInline: listing.open_inline === true || listing.layout === "side" }
      : null,
    savePath: optional("save_path"),
    title: text(record.title) || key,
  };
}

export function normalizeChoiceGridSurface(value: unknown): ChoiceGridSurface | undefined {
  const record = reportMapping(value);
  if (record?.kind !== "choice_grid") return undefined;
  const grids = list(record.grids).map(normalizeGrid).filter(isTruthy);
  if (!grids.length) return undefined;
  const mode = reportMapping(record.mode);
  return {
    description: text(record.description),
    grids,
    kind: "choice_grid",
    mode: mode && text(mode.label) ? { description: text(mode.description), label: text(mode.label) } : null,
  };
}

function normalizeActionTexts(value: unknown): Record<string, ChoiceGridActionText> {
  const record = reportMapping(value) ?? {};
  const result: Record<string, ChoiceGridActionText> = {};
  for (const [key, raw] of Object.entries(record)) {
    const entry = reportMapping(raw);
    if (!KEY.test(key) || !entry) continue;
    const fields: ChoiceGridActionText["fields"] = {};
    for (const [fieldKey, fieldRaw] of Object.entries(reportMapping(entry.fields) ?? {})) {
      const field = reportMapping(fieldRaw);
      if (!KEY.test(fieldKey) || !field) continue;
      fields[fieldKey] = {
        label: text(field.label),
        options: Array.isArray(field.options) ? normalizeChoiceOptions(field.options) : null,
        value: field.value,
      };
    }
    result[key] = { confirm: text(entry.confirm), fields, label: text(entry.label), successText: text(entry.success_text) };
  }
  return result;
}

/** A width share in percent: a whole number from 1 to 100, else 0 (automatic). */
function percent(value: unknown): number {
  return typeof value === "number" && Number.isInteger(value) && value >= 1 && value <= 100 ? value : 0;
}

function normalizeColumn(value: unknown): ChoiceGridColumn | null {
  const record = reportMapping(value);
  const id = firstStringFromUnknownValue([record?.id, ""]).trim();
  if (!record || !id) return null;
  return {
    actions: keys(record.actions),
    description: text(record.description),
    editable: record.editable !== false,
    id,
    label: text(record.label) || id,
    modeGated: record.mode_gated === true,
    modeLabel: text(record.mode_label),
    shownIfChosen: record.shown_if_chosen === true,
    modeOnLabel: text(record.mode_on_label),
    width: percent(record.width),
    align: record.align === "center" ? "center" : "start",
  };
}

/** An app path a badge may link to: same origin, inside the app, never an API. */
export function appPath(value: unknown): string {
  const path = text(value);
  if (!path.startsWith("/") || path.startsWith("//") || /[\\\s?#]/.test(path) || path.startsWith("/api/")) return "";
  return path.split("/").some((segment) => segment === "." || segment === "..") ? "" : path;
}

function normalizeBadges(value: unknown): ChoiceGridBadge[] {
  return list(value)
    .map((raw) => {
      const record = reportMapping(raw);
      const label = text(record?.label);
      if (!record || !label) return null;
      const tone: ChoiceGridBadge["tone"] = record.tone === "success" || record.tone === "warning" ? record.tone : "info";
      return { label, path: appPath(record.path), title: text(record.title), tone };
    })
    .filter(isTruthy)
    .slice(0, 8);
}

function normalizeRow(value: unknown): ChoiceGridRow | null {
  const column = normalizeColumn(value);
  const record = reportMapping(value);
  if (!column || !record) return null;
  return {
    actions: column.actions,
    badges: normalizeBadges(record.badges),
    description: column.description,
    editable: column.editable,
    id: column.id,
    label: column.label,
    modeGated: column.modeGated,
    expanded: record.expanded === true,
    group: text(record.group),
    hasChildren: record.has_children === true,
    expands: keys(record.expands),
    expandLabel: text(record.expand_label),
    expandHint: text(record.expand_hint),
    openItem: firstStringFromUnknownValue([record.open_item, ""]).trim(),
    openLabel: text(record.open_label),
    parent: firstStringFromUnknownValue([record.parent, ""]).trim(),
  };
}

/** The key of a cell; a cell of a section also names the section. */
export function cellKey(row: string, column: string, section = ""): string {
  return section ? JSON.stringify([row, column, section]) : JSON.stringify([row, column]);
}

function normalizeSections(value: unknown): ChoiceGridSection[] {
  return uniqueByKey(
    list(value)
      .map((raw) => {
        const record = reportMapping(raw);
        const key = text(record?.key);
        if (!record || !KEY.test(key)) return null;
        const cells = new Map<string, ChoiceGridCell>();
        normalizeCells(record.cells).forEach((cell, plain) => {
          const [row, column] = JSON.parse(plain) as [string, string];
          cells.set(cellKey(row, column, key), cell);
        });
        const collapsible = record.collapsible === true;
        return {
          cells,
          collapsible,
          collapsed: collapsible && record.collapsed === true,
          columns: uniqueById(list(record.columns).map(normalizeColumn).filter(isTruthy)).slice(0, MAX_COLUMNS),
          description: text(record.description),
          emptyText: text(record.empty_text),
          groupHeader: text(record.group_header),
          key,
          layout: record.layout === "checklist" ? "checklist" : "table",
          modeToggle: record.mode_toggle === true,
          rowHeaderWidth: percent(record.row_header_width),
          groupWidth: percent(record.group_width),
          modeColumn: text(record.mode_column),
          rowHeader: text(record.row_header),
          rows: uniqueById(list(record.rows).map(normalizeRow).filter(isTruthy)).slice(0, MAX_ROWS),
          title: text(record.title),
        } satisfies ChoiceGridSection;
      })
      .filter(isTruthy),
  ).slice(0, MAX_SECTIONS);
}

function normalizeConfirmCondition(value: unknown): ChoiceGridConfirmCondition | null {
  const record = reportMapping(value);
  if (record?.field !== undefined) return null;
  const section = text(record?.section);
  if (!record || !KEY.test(section)) return null;
  return { section, value: firstStringFromUnknownValue([record.value, ""]).trim() };
}

function normalizeCells(value: unknown): Map<string, ChoiceGridCell> {
  const cells = new Map<string, ChoiceGridCell>();
  for (const raw of list(value)) {
    const record = reportMapping(raw);
    if (!record) continue;
    const row = firstStringFromUnknownValue([record.row, ""]).trim();
    const column = firstStringFromUnknownValue([record.column, ""]).trim();
    const kind = text(record.kind) as ChoiceGridCellKind;
    if (!row || !column || !CELL_KINDS.has(kind)) continue;
    const scalar = (item: unknown): boolean | string => (typeof item === "boolean" ? item : firstStringFromUnknownValue([item, ""]).trim());
    const checkKind = kind === "check" || kind === "mark";
    const confirm: Record<string, string> = {};
    if (kind === "choice") {
      for (const [option, question] of Object.entries(reportMapping(record.confirm) ?? {})) {
        const asked = text(question);
        if (option && asked) confirm[option] = asked;
      }
    }
    cells.set(cellKey(row, column), {
      confirm,
      editable: (kind === "check" || kind === "choice") && record.editable === true,
      effects: kind === "choice" ? normalizeEffects(record.effects, new Map()) : {},
      inherited: text(record.inherited),
      inheritedWhen: record.inherited_when === undefined ? (checkKind ? false : "") : scalar(record.inherited_when),
      inheritParent: kind === "choice" && record.inherit_parent === true,
      resettable: kind === "choice" && record.resettable === true && record.inherited_when !== undefined,
      kind,
      modeGated: record.mode_gated === true,
      options: text(record.options),
      value: checkKind ? record.value === true : scalar(record.value),
    });
  }
  return cells;
}

function normalizeChoices(value: unknown): Record<string, ChoiceOption[]> {
  const result: Record<string, ChoiceOption[]> = {};
  for (const [name, options] of Object.entries(reportMapping(value) ?? {})) {
    result[name] = normalizeChoiceOptions(options);
  }
  return result;
}

function linkOf(value: unknown): ChoiceGridLink | null {
  const record = reportMapping(value);
  const path = appPath(record?.path);
  return record && path ? { label: text(record.label) || path, path } : null;
}

function pageTexts(record: Record<string, unknown>): ChoiceGridPageTexts {
  return {
    description: text(record.page_description),
    link: linkOf(record.page_link),
    modeDescription: text(record.mode_description),
    modeLabel: text(record.mode_label),
  };
}

function uniqueById<T extends { id: string }>(items: T[]): T[] {
  const seen = new Set<string>();
  return items.filter((item) => (seen.has(item.id) ? false : (seen.add(item.id), true)));
}

function uniqueByKey<T extends { key: string }>(items: T[]): T[] {
  const seen = new Set<string>();
  return items.filter((item) => (seen.has(item.key) ? false : (seen.add(item.key), true)));
}

export function normalizeGridData(payload: unknown): ChoiceGridData {
  const record = reportMapping(payload) ?? {};
  const mode = reportMapping(record.mode);
  const back = reportMapping(record.back);
  const backPath = appPath(back?.path);
  return {
    actionTexts: normalizeActionTexts(record.action_texts),
    actions: keys(record.actions),
    back: back && backPath ? { label: text(back.label) || backPath, path: backPath } : null,
    changesFilterLabel: text(record.changes_filter_label),
    inheritedTemplate: text(record.inherited_template),
    status: text(record.status),
    titleField: text(record.title_field),
    cells: normalizeCells(record.cells),
    choices: normalizeChoices(record.choices),
    columns: uniqueById(list(record.columns).map(normalizeColumn).filter(isTruthy)).slice(0, MAX_COLUMNS),
    description: text(record.description),
    emptyText: text(record.empty_text),
    fields: normalizeFormFields(record.fields),
    mode:
      mode && text(mode.label)
        ? {
            confirm: text(mode.confirm),
            confirmActionLabel: text(mode.confirm_action_label),
            confirmTone: mode.confirm_tone === "danger" ? "danger" : "neutral",
            confirmTitle: text(mode.confirm_title),
            confirmTypeToContinue: text(mode.confirm_type_to_continue),
            description: text(mode.description),
            label: text(mode.label),
          }
        : null,
    notices: normalizeNotices(record.notices),
    saveConfirm: text(record.save_confirm),
    saveConfirmWhen: normalizeConfirmCondition(record.save_confirm_when),
    saveConfirmFieldWhen: reportMapping(record.save_confirm_when)?.field === undefined ? null : normalizeCondition(record.save_confirm_when),
    saveOptions: normalizeSaveOptions(record.save_options),
    sections: normalizeSections(record.sections),
    searchable: record.searchable !== false,
    page: pageTexts(record),
    revision: firstStringFromUnknownValue([record.revision, ""]).trim(),
    rowHeader: text(record.row_header),
    rows: uniqueById(list(record.rows).map(normalizeRow).filter(isTruthy)).slice(0, MAX_ROWS),
    searchPlaceholder: text(record.search_placeholder),
    title: text(record.title),
  };
}

/** Rows (with their cells and choices) loaded below a row, added to what is shown. */
export function mergeGridData(base: ChoiceGridData, payload: unknown): ChoiceGridData {
  const extra = normalizeGridData(payload);
  const cells = new Map(base.cells);
  extra.cells.forEach((cell, key) => cells.set(key, cell));
  return {
    ...base,
    cells,
    choices: { ...extra.choices, ...base.choices },
    rows: uniqueById([...base.rows, ...extra.rows]).slice(0, MAX_ROWS),
  };
}

export function normalizeGridList(payload: unknown): ChoiceGridList {
  const record = reportMapping(payload) ?? {};
  const items = uniqueById(
    list(record.items)
      .map((raw) => {
        const item = reportMapping(raw);
        const id = firstStringFromUnknownValue([item?.id, ""]).trim();
        if (!item || !id) return null;
        const values: Record<string, string> = {};
        for (const [column, raw] of Object.entries(reportMapping(item.values) ?? {})) values[column] = firstStringFromUnknownValue([raw, ""]).trim();
        const filterValues: Record<string, string> = {};
        for (const [filter, raw] of Object.entries(reportMapping(item.filter_values) ?? {})) filterValues[filter] = firstStringFromUnknownValue([raw, ""]).trim();
        return {
          actions: keys(item.actions),
          description: text(item.description),
          group: text(item.group),
          filterValues,
          id,
          label: text(item.label) || id,
          openable: item.openable !== false,
          values,
        };
      })
      .filter(isTruthy),
  );
  const columns = uniqueById(
    list(record.columns)
      .map((raw) => {
        const column = reportMapping(raw);
        const id = text(column?.id);
        return id ? { id, label: text(column?.label) || id } : null;
      })
      .filter(isTruthy),
  ).slice(0, MAX_COLUMNS);
  const filters = uniqueById(
    list(record.filters)
      .map((raw) => {
        const filter = reportMapping(raw);
        const id = text(filter?.id);
        const options = normalizeChoiceOptions(filter?.options);
        return filter && KEY.test(id) && options.length ? { id, label: text(filter.label) || id, options } : null;
      })
      .filter(isTruthy),
  ).slice(0, MAX_FILTERS);
  return {
    actionTexts: normalizeActionTexts(record.action_texts),
    actions: keys(record.actions),
    columns,
    description: text(record.description),
    emptyText: text(record.empty_text),
    filters,
    itemHeader: text(record.item_header),
    items,
    pageSize: typeof record.page_size === "number" && Number.isInteger(record.page_size) && record.page_size > 0 ? Math.min(record.page_size, 200) : 0,
    page: pageTexts(record),
    searchable: record.searchable === true,
    searchPlaceholder: text(record.search_placeholder),
    title: text(record.title),
  };
}

/** Whether a cell may change now: the cell, its row and column allow it, and the mode when gated. */
export function cellEditable(cell: ChoiceGridCell, row: ChoiceGridRow, column: ChoiceGridColumn, modeOn: boolean): boolean {
  if (!cell.editable || !row.editable || !column.editable) return false;
  return !(cell.modeGated || row.modeGated || column.modeGated) || modeOn;
}

export type VisibleRow = { depth: number; row: ChoiceGridRow };

/**
 * The rows to draw, in the module's order under their parents. A row whose parent
 * is collapsed is hidden; with a search, the matching rows and their ancestors are
 * shown, expanded. A parent that is not among the rows makes a row a top row.
 */
export function visibleRows(
  rows: readonly ChoiceGridRow[],
  expanded: ReadonlySet<string>,
  search: string,
  keep?: (row: ChoiceGridRow) => boolean,
): VisibleRow[] {
  const byId = new Map(rows.map((row) => [row.id, row]));
  // A missing parent, or a row whose own ancestry leads back to it, makes it a top row.
  const inLoop = (row: ChoiceGridRow): boolean => {
    const seen = new Set<string>();
    let current = row.parent;
    while (current && byId.has(current) && !seen.has(current)) {
      if (current === row.id) return true;
      seen.add(current);
      current = byId.get(current)?.parent ?? "";
    }
    return false;
  };
  const parentOf = (row: ChoiceGridRow): string => (row.parent && byId.has(row.parent) && !inLoop(row) ? row.parent : "");
  const children = new Map<string, ChoiceGridRow[]>();
  for (const row of rows) {
    const parent = parentOf(row);
    children.set(parent, [...(children.get(parent) ?? []), row]);
  }
  const needle = search.trim().toLowerCase();
  let shown: Set<string> | null = null;
  if (needle || keep) {
    shown = new Set<string>();
    for (const row of rows) {
      if (needle && !`${row.label} ${row.description}`.toLowerCase().includes(needle)) continue;
      if (keep && !keep(row)) continue;
      let current: ChoiceGridRow | undefined = row;
      while (current && !shown.has(current.id)) {
        shown.add(current.id);
        current = current.parent ? byId.get(current.parent) : undefined;
      }
    }
  }
  const result: VisibleRow[] = [];
  const visited = new Set<string>();
  const walk = (parent: string, depth: number) => {
    for (const row of children.get(parent) ?? []) {
      if (visited.has(row.id)) continue;
      visited.add(row.id);
      if (shown && !shown.has(row.id)) continue;
      result.push({ depth, row });
      if (shown || expanded.has(row.id)) walk(row.id, depth + 1);
    }
  };
  walk("", 0);
  return result;
}

/** Whether a row has child rows loaded, or says it has some to load. */
export function rowHasChildren(rows: readonly ChoiceGridRow[], row: ChoiceGridRow): boolean {
  return row.hasChildren || rows.some((candidate) => candidate.parent === row.id && candidate.id !== row.id);
}

/** The declared action of `placement` behind each offered key, in the offered order. */
export function offeredActions(
  declared: readonly ChoiceGridAction[],
  offered: readonly string[],
  placement: ChoiceGridPlacement,
  modeOn: boolean,
): ChoiceGridAction[] {
  return offered
    .map((key) => declared.find((action) => action.key === key && action.placement === placement))
    .filter(isTruthy)
    .filter((action) => !action.modeGated || modeOn);
}

/** An action with the module's texts for it (label, confirm, field labels and options). */
export function withActionTexts(action: ChoiceGridAction, texts: Readonly<Record<string, ChoiceGridActionText>>): ChoiceGridAction {
  const own = texts[action.key];
  if (!own) return action;
  return {
    ...action,
    confirm: own.confirm || action.confirm,
    fields: action.fields.map((field) => {
      const fieldText = own.fields[field.key];
      if (!fieldText) return field;
      return {
        ...field,
        label: fieldText.label || field.label,
        options: OPTION_FIELD_TYPES.has(field.type) && fieldText.options ? fieldText.options : field.options,
        defaultValue: fieldText.value === undefined || fieldText.value === null ? field.defaultValue : fieldValue(fieldText.value, field.type),
      };
    }),
    label: own.label || action.label,
    successText: own.successText || action.successText,
  };
}

/** The cell values and field values choosing `option` of `field` sets. */
export function fieldEffect(field: ChoiceGridFormField, option: ChoiceGridFieldValue): ChoiceGridEffect | null {
  return typeof option === "string" ? field.effects[option] ?? null : null;
}

/** Whether a field holds nothing: empty text or no chosen value. */
export function fieldValueEmpty(value: ChoiceGridFieldValue | undefined): boolean {
  return Array.isArray(value) ? value.length === 0 : !(value ?? "").trim();
}

/** The value as the reader sees it: the chosen options' labels, or the text. */
export function fieldValueText(field: ChoiceGridField, value: ChoiceGridFieldValue): string {
  if (Array.isArray(value)) return value.map((item) => choiceLabel(field.options, item)).join(", ");
  return field.type === "text" ? value : choiceLabel(field.options, value);
}

/** The items a search and the chosen filter values keep, in the module's order. */
export function matchingItems(items: readonly ChoiceGridItem[], search: string, filters: Readonly<Record<string, string>>): ChoiceGridItem[] {
  const needle = search.trim().toLowerCase();
  return items.filter((item) => {
    for (const [filter, value] of Object.entries(filters)) {
      if (value && item.filterValues[filter] !== value) return false;
    }
    if (!needle) return true;
    return [item.label, item.description, ...Object.values(item.values)].join(" ").toLowerCase().includes(needle);
  });
}

/** Rows paired with the number of rows their group label spans (0 when it continues one above). */
export function groupSpans(rows: readonly ChoiceGridRow[]): { row: ChoiceGridRow; span: number }[] {
  return rows.map((row, index) => {
    if (index > 0 && rows[index - 1].group === row.group) return { row, span: 0 };
    let span = 1;
    while (index + span < rows.length && rows[index + span].group === row.group) span += 1;
    return { row, span };
  });
}

/** The values the choice cells of the answer hold now (sections included), with unsaved changes. */
export function chosenValues(data: ChoiceGridData, changes: ReadonlyMap<string, boolean | string>): Set<string> {
  const values = new Set<string>();
  const add = (cells: ReadonlyMap<string, ChoiceGridCell>) =>
    cells.forEach((cell, key) => {
      if (cell.kind !== "choice") return;
      const value = changes.has(key) ? changes.get(key) : cell.value;
      if (typeof value === "string" && value) values.add(value);
    });
  add(data.cells);
  data.sections.forEach((section) => add(section.cells));
  return values;
}

/** Whether every choice cell of a section holds `value` now. */
export function sectionAllHold(data: ChoiceGridData, condition: ChoiceGridConfirmCondition, changes: ReadonlyMap<string, boolean | string>): boolean {
  const section = data.sections.find((candidate) => candidate.key === condition.section);
  if (!section) return false;
  let all = true;
  section.cells.forEach((cell, key) => {
    if (cell.kind !== "choice") return;
    const value = changes.has(key) ? changes.get(key) : cell.value;
    if ((typeof value === "string" ? value : "") !== condition.value) all = false;
  });
  return all;
}

/** The text a save answer asks to show instead of the default confirmation (`notice`). */
export function saveAnswerNotice(payload: unknown): string {
  return text(reportMapping(payload)?.notice);
}

/** A section's rows by group, in the module's order: one line of a checklist each. */
export function rowGroups(rows: readonly ChoiceGridRow[]): { label: string; rows: ChoiceGridRow[] }[] {
  const groups: { label: string; rows: ChoiceGridRow[] }[] = [];
  for (const row of rows) {
    const last = groups.at(-1);
    if (last && last.label === row.group) last.rows.push(row);
    else groups.push({ label: row.group, rows: [row] });
  }
  return groups;
}

/** The answered cells an effect cell names: the answer's own, or a section's. */
function effectTarget(data: ChoiceGridData, section: string): ReadonlyMap<string, ChoiceGridCell> | undefined {
  return section ? data.sections.find((candidate) => candidate.key === section)?.cells : data.cells;
}

/**
 * Apply an effect to the unsaved changes: each cell it names takes its value, kept as
 * a change only while it differs from the answered value. `columns`, when given,
 * limits it to the cells of those columns.
 */
export function applyEffect(
  data: ChoiceGridData,
  changes: Map<string, boolean | string>,
  effect: ChoiceGridEffect | null | undefined,
  columns?: ReadonlySet<string>,
): Map<string, boolean | string> {
  for (const cell of effect?.cells ?? []) {
    if (columns && !columns.has(cell.column)) continue;
    const key = cellKey(cell.row, cell.column, cell.section);
    const cells = effectTarget(data, cell.section);
    if (!cells?.has(key)) continue;
    if (cells.get(key)?.value === cell.value) changes.delete(key);
    else changes.set(key, cell.value);
  }
  return changes;
}

/** Every choice cell with effects whose value is changed now, with its effect. */
export function changedCellEffects(data: ChoiceGridData, changes: ReadonlyMap<string, boolean | string>): ChoiceGridEffect[] {
  const effects: ChoiceGridEffect[] = [];
  const collect = (cells: ReadonlyMap<string, ChoiceGridCell>) =>
    cells.forEach((cell, key) => {
      const value = changes.get(key);
      if (cell.kind === "choice" && typeof value === "string" && cell.effects[value]) effects.push(cell.effects[value]);
    });
  collect(data.cells);
  data.sections.forEach((section) => collect(section.cells));
  return effects;
}

/** The sections some row expands: each is shown only while that row is expanded. */
export function expandableSections(data: ChoiceGridData): Set<string> {
  const keys = new Set<string>();
  const add = (rows: readonly ChoiceGridRow[]) => rows.forEach((row) => row.expands.forEach((key) => keys.add(key)));
  add(data.rows);
  data.sections.forEach((section) => add(section.rows));
  return keys;
}

/**
 * The text an inherited `choice` cell shows: with `inheritParent`, the label of the
 * nearest row above whose same cell holds its own value (unsaved changes included),
 * in the answer's `inheritedTemplate`; else (or when no row above holds one) the
 * cell's own `inherited` text.
 */
export function inheritedText(
  data: ChoiceGridData,
  rows: readonly ChoiceGridRow[],
  cells: ReadonlyMap<string, ChoiceGridCell>,
  changes: ReadonlyMap<string, boolean | string>,
  section: string,
  row: ChoiceGridRow,
  column: string,
): string {
  const own = cells.get(cellKey(row.id, column, section));
  if (!own) return "";
  if (!own.inheritParent) return own.inherited;
  const byId = new Map(rows.map((candidate) => [candidate.id, candidate]));
  const seen = new Set<string>([row.id]);
  let parent = byId.get(row.parent);
  while (parent && !seen.has(parent.id)) {
    seen.add(parent.id);
    const key = cellKey(parent.id, column, section);
    const cell = cells.get(key);
    if (cell) {
      const value = changes.has(key) ? changes.get(key) : cell.value;
      if (value !== cell.inheritedWhen || !cell.inheritParent) {
        const label = choiceLabel(data.choices[cell.options] ?? [], String(value ?? ""));
        return (data.inheritedTemplate || "{value}").replace("{value}", label);
      }
    }
    parent = byId.get(parent.parent);
  }
  return own.inherited;
}

/** Whether a row holds its own value in a resettable cell, or has an unsaved change. */
export function rowChanged(
  row: ChoiceGridRow,
  cells: ReadonlyMap<string, ChoiceGridCell>,
  changes: ReadonlyMap<string, boolean | string>,
  section: string,
  columns: readonly ChoiceGridColumn[],
): boolean {
  return columns.some((column) => {
    const key = cellKey(row.id, column.id, section);
    if (changes.has(key)) return true;
    const cell = cells.get(key);
    return Boolean(cell?.resettable) && cell?.value !== cell?.inheritedWhen;
  });
}

/** Items in their groups, in the module's order; items without a group form one group "". */
export function itemGroups(items: readonly ChoiceGridItem[]): { label: string; items: ChoiceGridItem[] }[] {
  const groups: { label: string; items: ChoiceGridItem[] }[] = [];
  for (const item of items) {
    const found = groups.find((group) => group.label === item.group);
    if (found) found.items.push(item);
    else groups.push({ label: item.group, items: [item] });
  }
  return groups;
}

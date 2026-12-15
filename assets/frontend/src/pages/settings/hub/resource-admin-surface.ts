import { fallbackContext, type I18nContextValue } from "@/lib/i18n/context";
import { formatUserDateTime } from "@/lib/time/user-timezone";
import { firstStringFromUnknownValue, isTruthy, stringFromUnknownValue } from "@/lib/utils/unknown-values";
import { trimRepeatedEnd } from "@/lib/utils/string-normalization";
import { replaceDelimitedTokens } from "@/lib/utils/template-tokens";
import { choiceLabel, type ChoiceOption } from "@/pages/settings/hub/choice-options";
import {
  type ControlSurfaceField,
  type OptionsByPath,
  fieldOptions,
  normalizeField,
} from "@/pages/settings/hub/resource-admin-fields";
import { isSameOriginApiPath } from "@/pages/settings/hub/resource-report";

export type ControlSurfaceResource = {
  /** False hides the create action for resources with pre-defined records. */
  allowCreate: boolean;
  /** False hides the delete action: the module serves no delete for this resource. */
  allowDelete: boolean;
  /** False hides the edit action: the module serves no update for this resource. */
  allowEdit: boolean;
  collectionKey: string;
  description: string;
  displayField: string;
  emptyLabel?: string;
  fields: ControlSurfaceField[];
  idField: string;
  itemPath: string;
  key: string;
  listPath: string;
  recordKey: string;
  /**
   * Buttons that POST to a path built from a record's id: next to Edit and Delete,
   * or in the edit form of an existing record (`placement`).
   */
  rowActions: RowAction[];
  /** False keeps the record id out of the table (a generated key, a UUID). */
  showId: boolean;
  summaryFields: SummaryField[];
  title: string;
};

/**
 * A declared row action (ADR 0082): `pathTemplate` lies in the page's API tree and
 * carries one `{name}` token, which is filled with the row's record id. With
 * `fields` it opens a dialog whose values are the POST body; `resultLinkKey` names
 * a link in the answer that the dialog shows once to copy. `placement` puts the
 * button in each row or in the edit form of an existing record; `hiddenWhen` hides
 * it for a record whose field holds exactly that value.
 */
export type RowAction = {
  confirm: string;
  dialogTitle: string;
  fields: RowActionField[];
  hiddenWhen: RowActionCondition | null;
  key: string;
  label: string;
  pathTemplate: string;
  placement: RowActionPlacement;
  resultLinkKey: string;
  resultLinkText: string;
  submitLabel: string;
  successText: string;
};

export type RowActionPlacement = "edit_form" | "row";

/** A record value that hides a row action: `record[field] === equals`. */
export type RowActionCondition = { equals: boolean | number | string | null; field: string };

/** One input of a row action's dialog. */
export type RowActionField = {
  help: string;
  key: string;
  label: string;
  placeholder: string;
  required: boolean;
  type: "email" | "text";
};

/** A value the table summary shows, with an optional caption ("Linked: …"). */
type SummaryField = { key: string; label: string };

export type SettingsControlSurface = {
  description: string;
  kind: string;
  resources: ControlSurfaceResource[];
};

export type AdminRecord = Record<string, unknown>;

export type ResourceCollectionResponse = Record<string, unknown>;

function summaryFieldList(value: unknown): SummaryField[] {
  if (!Array.isArray(value)) {
    return [];
  }
  return value
    .map((item) => {
      if (item && typeof item === "object" && !Array.isArray(item)) {
        const entry = item as Record<string, unknown>;
        const key = firstStringFromUnknownValue([entry.key, ""]).trim();
        return key ? { key, label: firstStringFromUnknownValue([entry.label, ""]).trim() } : null;
      }
      const key = firstStringFromUnknownValue([item, ""]).trim();
      return key ? { key, label: "" } : null;
    })
    .filter(isTruthy);
}

const PATH_TOKEN = /\{[A-Za-z_]\w*\}/g;
const ROW_ACTION_KEY = /^[a-z][a-z0-9_]{0,63}$/;
const RESULT_LINK_KEY = /^[A-Za-z_]\w*$/;

function normalizeRowActionField(value: unknown): RowActionField | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    return null;
  }
  const record = value as Record<string, unknown>;
  const key = firstStringFromUnknownValue([record.key, ""]).trim();
  const label = firstStringFromUnknownValue([record.label, ""]).trim();
  const type = firstStringFromUnknownValue([record.type, "text"]).trim() || "text";
  if (!ROW_ACTION_KEY.test(key) || !label || (type !== "email" && type !== "text")) {
    return null;
  }
  return {
    help: firstStringFromUnknownValue([record.help, ""]).trim(),
    key,
    label,
    placeholder: firstStringFromUnknownValue([record.placeholder, ""]).trim(),
    required: record.required === true,
    type,
  };
}

/** The declared hiding condition, undefined when there is none, null when malformed. */
function normalizeRowActionCondition(value: unknown): RowActionCondition | null | undefined {
  if (value === undefined || value === null) return undefined;
  if (typeof value !== "object" || Array.isArray(value)) return null;
  const record = value as Record<string, unknown>;
  const field = typeof record.field === "string" ? record.field.trim() : "";
  const equals = record.equals;
  if (
    !RESULT_LINK_KEY.test(field)
    || !Object.hasOwn(record, "equals")
    || !(equals === null || ["boolean", "number", "string"].includes(typeof equals))
  ) {
    return null;
  }
  return { equals: equals as RowActionCondition["equals"], field };
}

/** The declared inputs, or null when any of them is one the page cannot show. */
function normalizeRowActionFields(value: unknown): RowActionField[] | null {
  if (value === undefined || value === null) return [];
  if (!Array.isArray(value)) return null;
  const fields = value.map(normalizeRowActionField);
  return fields.every(isTruthy) && fields.length > 0 ? fields.filter(isTruthy) : null;
}

function normalizeRowAction(value: unknown): RowAction | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    return null;
  }
  const record = value as Record<string, unknown>;
  const key = firstStringFromUnknownValue([record.key, ""]).trim();
  const label = firstStringFromUnknownValue([record.label, ""]).trim();
  const method = firstStringFromUnknownValue([record.method, "POST"]).trim().toUpperCase() || "POST";
  const pathTemplate = firstStringFromUnknownValue([record.path_template, ""]).trim();
  const tokens = pathTemplate.match(PATH_TOKEN) ?? [];
  const fields = normalizeRowActionFields(record.fields);
  const resultLinkKey = firstStringFromUnknownValue([record.result_link_key, ""]).trim();
  const declaredPlacement = firstStringFromUnknownValue([record.placement, "row"]).trim() || "row";
  const placement: RowActionPlacement | null =
    declaredPlacement === "row" || declaredPlacement === "edit_form" ? declaredPlacement : null;
  const hiddenWhen = normalizeRowActionCondition(record.hidden_when);
  // The server checked these when the page was registered; a row action that
  // still fails them is left out rather than sent anywhere.
  if (
    !key
    || !label
    || method !== "POST"
    || !isSameOriginApiPath(pathTemplate)
    || tokens.length !== 1
    || !pathTemplate.split("/").includes(tokens[0])
    || fields === null
    || (resultLinkKey !== "" && !RESULT_LINK_KEY.test(resultLinkKey))
    || placement === null
    || hiddenWhen === null
  ) {
    return null;
  }
  return {
    // An action that asks for input opens its own dialog instead of a confirmation.
    confirm: fields.length ? "" : firstStringFromUnknownValue([record.confirm, ""]).trim(),
    dialogTitle: firstStringFromUnknownValue([record.dialog_title, ""]).trim(),
    fields,
    hiddenWhen: hiddenWhen ?? null,
    key,
    label,
    pathTemplate,
    placement,
    resultLinkKey,
    resultLinkText: firstStringFromUnknownValue([record.result_link_text, ""]).trim(),
    submitLabel: firstStringFromUnknownValue([record.submit_label, ""]).trim(),
    successText: firstStringFromUnknownValue([record.success_text, ""]).trim(),
  };
}

/**
 * The link a row action answered under `resultLinkKey`, made absolute against the
 * page's origin when it is relative; empty for anything that is not an http(s) or
 * same-origin path link.
 */
export function rowActionResultLink(action: RowAction, payload: unknown, origin: string): string {
  if (!action.resultLinkKey || !payload || typeof payload !== "object" || Array.isArray(payload)) {
    return "";
  }
  const raw = firstStringFromUnknownValue([(payload as Record<string, unknown>)[action.resultLinkKey], ""]).trim();
  if (!raw) return "";
  if (raw.startsWith("/") && !raw.startsWith("//")) {
    return `${trimRepeatedEnd(origin, "/")}${raw}`;
  }
  try {
    const url = new URL(raw);
    return url.protocol === "https:" || url.protocol === "http:" ? url.toString() : "";
  } catch {
    return "";
  }
}

/** The actions placed in `placement` that this record does not hide. */
export function rowActionsFor(
  actions: RowAction[],
  placement: RowActionPlacement,
  record: Record<string, unknown>,
): RowAction[] {
  return actions.filter((action) => action.placement === placement
    && !(action.hiddenWhen && Object.hasOwn(record, action.hiddenWhen.field)
      && record[action.hiddenWhen.field] === action.hiddenWhen.equals));
}

function normalizeRowActions(value: unknown): RowAction[] {
  return Array.isArray(value) ? value.map(normalizeRowAction).filter(isTruthy) : [];
}

/** An ISO date-time a module returns; the summary shows it in the user's zone. */
const ISO_DATE_TIME = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/;

function normalizeResource(value: unknown): ControlSurfaceResource | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    return null;
  }
  const record = value as Record<string, unknown>;
  const key = firstStringFromUnknownValue([record.key, ""]).trim();
  const title = firstStringFromUnknownValue([record.title, key]).trim();
  const listPath = firstStringFromUnknownValue([record.list_path, ""]).trim();
  const itemPath = firstStringFromUnknownValue([record.item_path, ""]).trim();
  const idField = firstStringFromUnknownValue([record.id_field, ""]).trim();
  const fields = Array.isArray(record.fields)
    ? record.fields.map(normalizeField).filter(isTruthy)
    : [];
  if (!key || !title || !isSameOriginApiPath(listPath) || !idField || fields.length === 0) {
    return null;
  }
  if (itemPath && !isSameOriginApiPath(itemPath)) {
    return null;
  }
  return {
    allowCreate: record.allow_create !== false,
    allowDelete: record.allow_delete !== false,
    allowEdit: record.allow_edit !== false,
    collectionKey: firstStringFromUnknownValue([record.collection_key, "items"]).trim() || "items",
    description: firstStringFromUnknownValue([record.description, ""]).trim(),
    displayField: firstStringFromUnknownValue([record.display_field, idField]).trim() || idField,
    emptyLabel: typeof record.empty_label === "string" ? record.empty_label : undefined,
    fields,
    idField,
    itemPath,
    key,
    listPath,
    recordKey: firstStringFromUnknownValue([record.record_key, "item"]).trim() || "item",
    rowActions: normalizeRowActions(record.row_actions),
    showId: record.show_id !== false,
    summaryFields: summaryFieldList(record.summary_fields),
    title,
  };
}

export function normalizeControlSurface(value: unknown): SettingsControlSurface | undefined {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    return undefined;
  }
  const record = value as Record<string, unknown>;
  const kind = firstStringFromUnknownValue([record.kind, ""]).trim();
  const resources = Array.isArray(record.resources)
    ? record.resources
        .map(normalizeResource)
        .filter(isTruthy)
    : [];
  if (!kind || resources.length === 0) {
    return undefined;
  }
  return {
    description: firstStringFromUnknownValue([record.description, ""]).trim(),
    kind,
    resources,
  };
}

export function recordsFromPayload(payload: ResourceCollectionResponse, resource: ControlSurfaceResource): AdminRecord[] {
  const rows = payload[resource.collectionKey];
  if (!Array.isArray(rows)) {
    return [];
  }
  return rows
    .filter((row): row is AdminRecord => Boolean(row) && typeof row === "object" && !Array.isArray(row))
    .filter((row) => Boolean(firstStringFromUnknownValue([row[resource.idField], ""]).trim()));
}

export function recordLabel(record: AdminRecord, resource: ControlSurfaceResource): string {
  return (
    firstStringFromUnknownValue([record[resource.displayField], ""]).trim()
    || firstStringFromUnknownValue([record[resource.idField], ""]).trim()
    || "record"
  );
}

function summaryValue(
  value: unknown,
  options: readonly ChoiceOption[],
  timezone: string,
  t: I18nContextValue["t"],
): string {
  if (Array.isArray(value)) {
    return value.map((item) => choiceLabel(options, stringFromUnknownValue(item))).join(", ");
  }
  if (typeof value === "boolean") {
    return value ? t("react.settings.summary_enabled", "enabled") : t("react.settings.summary_disabled", "disabled");
  }
  const text = stringFromUnknownValue(value ?? "").trim();
  if (ISO_DATE_TIME.test(text)) {
    return formatUserDateTime(text, timezone);
  }
  return choiceLabel(options, text);
}

export function recordSummary(
  record: AdminRecord,
  resource: ControlSurfaceResource,
  optionsByPath: OptionsByPath = {},
  timezone = "",
  t: I18nContextValue["t"] = fallbackContext.t,
): string {
  return resource.summaryFields
    .map((field) => {
      const declared = resource.fields.find((item) => item.key === field.key);
      const options = declared ? fieldOptions(declared, optionsByPath) : [];
      const text = summaryValue(record[field.key], options, timezone, t);
      return text && field.label ? `${field.label}: ${text}` : text;
    })
    .filter(isTruthy)
    .join(" · ");
}

/** A required reference with nothing to choose: the record cannot be created yet. */
export function missingReference(resource: ControlSurfaceResource, optionsByPath: OptionsByPath): ControlSurfaceField | null {
  return (
    resource.fields.find(
      (field) =>
        field.required &&
        !field.visibleWhen &&
        Boolean(field.optionsPath) &&
        field.optionsPath in optionsByPath &&
        fieldOptions(field, optionsByPath).length === 0,
    ) ?? null
  );
}

const RECORD_ID_PATH_CHARACTERS = new Set(["/", "\\", "?", "#"]);

// A record id is substituted into a request path. "." and ".." survive
// encodeURIComponent and the browser would normalise them out of the resource
// tree; separators and control characters must never reach the path at all.
export function isUsableRecordId(id: string): boolean {
  if (!id || id === "." || id === "..") return false;
  for (const character of id) {
    const code = character.codePointAt(0) ?? 0;
    if (code < 0x20 || (code >= 0x7f && code <= 0x9f) || RECORD_ID_PATH_CHARACTERS.has(character)) return false;
  }
  try {
    // A lone UTF-16 surrogate cannot be percent-encoded.
    encodeURIComponent(id);
  } catch {
    return false;
  }
  return true;
}

export function resolveItemPath(resource: ControlSurfaceResource, id: string): string | null {
  if (!isUsableRecordId(id)) return null;
  const encodedId = encodeURIComponent(id);
  if (resource.itemPath) {
    return resource.itemPath.includes("{")
      ? replaceDelimitedTokens(resource.itemPath, "{", "}", () => encodedId)
      : `${trimRepeatedEnd(resource.itemPath, "/")}/${encodedId}`;
  }
  return `${trimRepeatedEnd(resource.listPath, "/")}/${encodedId}`;
}

export function resolveRowActionPath(action: RowAction, id: string): string | null {
  if (!isUsableRecordId(id)) return null;
  const encodedId = encodeURIComponent(id);
  return replaceDelimitedTokens(action.pathTemplate, "{", "}", () => encodedId);
}

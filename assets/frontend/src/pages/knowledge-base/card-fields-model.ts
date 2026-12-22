import { asList, asRecord, isEmptyValue, type FormFieldView } from "@/components/workflow-inputs/form-field";
import type { I18nContextValue } from "@/lib/i18n/context";
import { formatCalendarDay } from "@/lib/time/calendar-days";
import type { FieldProblem, FieldValues, TypeField } from "@/pages/knowledge-base/api";
import { valueProblemText } from "@/pages/knowledge-base/labels";
import { standardProblemText } from "@/pages/knowledge-base/standard-model";

type Translate = I18nContextValue["t"];

/** More columns than this do not fit side by side in a row. */
const MAX_TABLE_FIELDS = 3;

/**
 * A field as an input of the operator form. Yes or no is two buttons and not a switch: a
 * card can also say nothing, and an untouched switch would look like "no".
 */
export function toFormField(field: TypeField, t: Translate): FormFieldView {
  const view: FormFieldView = {
    name: field.key,
    kind: field.form_kind,
    widget: field.widget,
    label: field.label,
    required: field.required,
    options: field.options,
    ...(field.option_labels ? { option_labels: field.option_labels } : {}),
    ...(field.hint ? { instructions: field.hint } : {}),
    sub_fields: field.fields.map((item) => toFormField(item, t)),
    layout: field.fields.length > MAX_TABLE_FIELDS ? "block" : "table",
  };
  if (field.kind === "yes_no") {
    return { ...view, kind: "select", widget: "button_group", options: ["yes", "no"], option_labels: { yes: t("react.knowledge.yes", "Yes"), no: t("react.knowledge.no", "No") } };
  }
  if (field.kind === "choice" && !field.required) {
    return { ...view, options: ["", ...field.options], option_labels: { ...field.option_labels, "": t("react.knowledge.not_filled", "Not filled in") } };
  }
  return view;
}

function toFormValue(field: TypeField, value: unknown): unknown {
  if (field.kind === "yes_no" && typeof value === "boolean") return value ? "yes" : "no";
  if (field.kind === "group") return toFormFieldValues(field.fields, asRecord(value));
  if (field.kind === "rows") return asList(value).map((row) => toFormFieldValues(field.fields, asRecord(row)));
  return value;
}

export function toFormFieldValues(fields: readonly TypeField[], values: FieldValues): FieldValues {
  return Object.fromEntries(fields.filter((field) => values[field.key] !== undefined).map((field) => [field.key, toFormValue(field, values[field.key])]));
}

/** Zero and "no" are values; a text of spaces is not. */
function fromFormValue(field: TypeField, value: unknown): unknown {
  if (field.kind === "group") {
    const inside = fromFormValues(field.fields, asRecord(value));
    return Object.keys(inside).length ? inside : undefined;
  }
  if (field.kind === "rows") {
    const rows = asList(value).map((row) => fromFormValues(field.fields, asRecord(row))).filter((row) => Object.keys(row).length);
    return rows.length ? rows : undefined;
  }
  if (isEmptyValue(value)) return undefined;
  if (field.kind === "yes_no") return value === "yes" || value === true;
  return typeof value === "string" ? value.trim() : value;
}

export function fromFormValues(fields: readonly TypeField[], values: FieldValues): FieldValues {
  return Object.fromEntries(fields.map((field) => [field.key, fromFormValue(field, values[field.key])]).filter(([, value]) => value !== undefined));
}

/** Text that is not a number goes as it was typed: the server names the field. */
export function fieldsToSend(fields: readonly TypeField[], values: FieldValues, clearEmpty: boolean): FieldValues {
  const filled = fromFormValues(fields, values);
  return clearEmpty ? { ...Object.fromEntries(fields.map((field) => [field.key, null])), ...filled } : filled;
}

/** Messages by field, from paths such as `fields.prices[0].season`; those of the standard
 * start with `standard`. */
export function fieldMessages(fields: readonly TypeField[], problems: readonly FieldProblem[], t: Translate, part: "fields" | "standard" = "fields"): Record<string, string> {
  const messages: Record<string, string> = {};
  for (const problem of problems) {
    if (!problem.path.startsWith(`${part}.`)) continue;
    const [, key, row, inner] = /^\w+\.(\w+)(?:\[(\d+)\])?(?:\.(\w+))?/.exec(problem.path) ?? [];
    const field = fields.find((item) => item.key === key);
    if (!key || messages[key]) continue;
    const inside = field?.fields.find((item) => item.key === inner);
    const text = part === "standard" ? standardProblemText(problem, t) : valueProblemText(inside ?? field, problem, t);
    if (!inside) messages[key] = text;
    else messages[key] = row ? t("react.knowledge.problem_in_row", "Row {row}, {field}: {problem}", { row: Number(row) + 1, field: inside.label, problem: text }) : `${inside.label}: ${text}`;
  }
  return messages;
}

/** A value as one line of words, for a comparison and for a narrow place. */
export function valueText(field: TypeField, value: unknown, t: Translate): string {
  if (value === undefined || value === null) return "";
  if (typeof value === "boolean") return value ? t("react.knowledge.yes", "Yes") : t("react.knowledge.no", "No");
  if (field.kind === "date" && typeof value === "string") return formatCalendarDay(value);
  if (field.kind === "number" && typeof value === "number") return new Intl.NumberFormat(undefined, { maximumFractionDigits: 10 }).format(value);
  if (field.kind === "group") {
    const record = asRecord(value);
    return field.fields.filter((item) => record[item.key] !== undefined).map((item) => `${item.label}: ${valueText(item, record[item.key], t)}`).join(", ");
  }
  if (field.kind === "rows") return asList(value).map((row) => valueText({ ...field, kind: "group" }, row, t)).join("\n");
  return [value].flat().map((item) => field.option_labels?.[String(item)] ?? String(item)).join(", ");
}

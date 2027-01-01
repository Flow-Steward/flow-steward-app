/**
 * The structure of a JSON or list value: JSON Schema on the wire, rows on screen.
 *
 * Only shapes the rows can express are turned into rows. A schema with anything
 * else is kept exactly as it is and shown as text, so opening and saving a skill
 * never drops a rule the table cannot show.
 */

import type { I18nContextValue } from "@/lib/i18n/context";

export const STRUCTURE_FIELD_TYPES = [
  "text",
  "number",
  "integer",
  "boolean",
  "choice",
  "object",
  "list_text",
  "list_number",
  "list_object",
] as const;
export type StructureFieldType = (typeof STRUCTURE_FIELD_TYPES)[number];
export type StructureKind = "json" | "list";
export type StructureItemType = "object" | "text" | "number";
export type JsonSchema = Record<string, unknown>;

export type StructureField = {
  children: StructureField[];
  description: string;
  id: string;
  name: string;
  options: string;
  required: boolean;
  type: StructureFieldType;
};

export type StructureDraft = {
  fields: StructureField[];
  /** What one element of a list is; an object structure always has fields. */
  itemType: StructureItemType;
  /** The stored schema while it is unedited, or when the rows cannot show it. */
  schema: JsonSchema | null;
  /** False when `schema` has rules the rows cannot show. */
  editable: boolean;
};

export type StructureProblem = "field_name" | "duplicate_name" | "options" | "empty_object";
export type ExampleProblem = "invalid_json" | "list_for_json" | "no_fields";

/** Claude accepts at most this many values that may be null in one request. */
export const MAX_NULLABLE_FIELDS = 16;

let nextFieldId = 1;

export function newStructureField(patch: Partial<StructureField> = {}): StructureField {
  nextFieldId += 1;
  return {
    children: [],
    description: "",
    id: `field-${nextFieldId}`,
    name: "",
    options: "",
    required: true,
    type: "text",
    ...patch,
  };
}

export function emptyStructure(): StructureDraft {
  return { editable: true, fields: [], itemType: "object", schema: null };
}

/** A structure with one empty row to fill in by hand. */
export function structureWithOneField(): StructureDraft {
  return { ...emptyStructure(), fields: [newStructureField()] };
}

export function hasChildren(type: StructureFieldType): boolean {
  return type === "object" || type === "list_object";
}

export function isStructureSet(draft: StructureDraft): boolean {
  return Boolean(draft.schema) || draft.fields.length > 0 || draft.itemType !== "object";
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function hasOnlyKeys(node: JsonSchema, keys: string[]): boolean {
  return Object.keys(node).every((key) => keys.includes(key));
}

/** The commas of the options input; an option itself cannot contain one. */
export function optionValues(options: string): string[] {
  return [...new Set(options.split(",").map((option) => option.trim()).filter(Boolean))];
}

// ---------------------------------------------------------------- schema -> rows

const SIMPLE_TYPES: Record<string, StructureFieldType> = {
  boolean: "boolean",
  integer: "integer",
  number: "number",
  string: "text",
};
const LIST_TYPES: Record<string, StructureFieldType> = { number: "list_number", string: "list_text" };

/** `anyOf [schema, null]` is how an optional field is written; unwrap it. */
function unwrapNullable(node: JsonSchema): { node: JsonSchema; nullable: boolean } | null {
  if (!("anyOf" in node)) {
    return { node, nullable: false };
  }
  const variants = node.anyOf;
  if (!hasOnlyKeys(node, ["anyOf", "description"]) || !Array.isArray(variants) || variants.length !== 2) {
    return null;
  }
  const isNull = (variant: unknown) => isRecord(variant) && variant.type === "null" && Object.keys(variant).length === 1;
  const inner = variants.find((variant) => !isNull(variant));
  if (!variants.some(isNull) || !isRecord(inner) || "anyOf" in inner) {
    return null;
  }
  return {
    node: { ...inner, ...(node.description === undefined ? {} : { description: node.description }) },
    nullable: true,
  };
}

function objectFields(node: JsonSchema): StructureField[] | null {
  if (
    node.type !== "object" ||
    node.additionalProperties !== false ||
    !hasOnlyKeys(node, ["type", "properties", "required", "additionalProperties", "description"]) ||
    !isRecord(node.properties)
  ) {
    return null;
  }
  // The database keeps the order of `required`, not of `properties`. A key that
  // may be left out altogether is not in it and has no row to say so.
  const names = [...new Set(Array.isArray(node.required) ? node.required : [])];
  if (names.length !== Object.keys(node.properties).length) {
    return null;
  }
  const fields: StructureField[] = [];
  for (const name of names) {
    const property = typeof name === "string" ? node.properties[name] : undefined;
    const field = typeof name === "string" && isRecord(property) ? fieldFromSchema(name, property) : null;
    if (!field) {
      return null;
    }
    fields.push(field);
  }
  return fields.length ? fields : null;
}

function fieldFromSchema(name: string, property: JsonSchema): StructureField | null {
  const unwrapped = unwrapNullable(property);
  if (!unwrapped) {
    return null;
  }
  const { node, nullable } = unwrapped;
  const description = node.description ?? "";
  if (typeof description !== "string") {
    return null;
  }
  const base = { description, name, required: !nullable };
  if (node.type === "object") {
    const children = objectFields(node);
    return children && newStructureField({ ...base, children, type: "object" });
  }
  if (node.type === "array") {
    if (!hasOnlyKeys(node, ["type", "items", "description"]) || !isRecord(node.items)) {
      return null;
    }
    const itemType = typeof node.items.type === "string" ? node.items.type : "";
    if (itemType === "object") {
      const children = "description" in node.items ? null : objectFields(node.items);
      return children && newStructureField({ ...base, children, type: "list_object" });
    }
    const listType = LIST_TYPES[itemType];
    return listType && hasOnlyKeys(node.items, ["type"]) ? newStructureField({ ...base, type: listType }) : null;
  }
  if ("enum" in node) {
    const options = node.enum;
    const plain =
      node.type === "string" &&
      hasOnlyKeys(node, ["type", "enum", "description"]) &&
      Array.isArray(options) &&
      options.length > 0 &&
      options.every((option) => typeof option === "string" && option && option === option.trim() && !option.includes(","));
    return plain ? newStructureField({ ...base, options: options.join(", "), type: "choice" }) : null;
  }
  const simple = typeof node.type === "string" ? SIMPLE_TYPES[node.type] : undefined;
  return simple && hasOnlyKeys(node, ["type", "description"]) ? newStructureField({ ...base, type: simple }) : null;
}

export function structureFromSchema(schema: unknown, kind: StructureKind): StructureDraft {
  if (!isRecord(schema) || !Object.keys(schema).length) {
    return emptyStructure();
  }
  const unreadable: StructureDraft = { ...emptyStructure(), editable: false, schema };
  if (kind === "json") {
    const fields = "description" in schema ? null : objectFields(schema);
    return fields ? { ...emptyStructure(), fields, schema } : unreadable;
  }
  if (schema.type !== "array" || !hasOnlyKeys(schema, ["type", "items"]) || !isRecord(schema.items)) {
    return unreadable;
  }
  if (hasOnlyKeys(schema.items, ["type"]) && (schema.items.type === "string" || schema.items.type === "number")) {
    return { ...emptyStructure(), itemType: schema.items.type === "string" ? "text" : "number", schema };
  }
  const fields = "description" in schema.items ? null : objectFields(schema.items);
  return fields ? { ...emptyStructure(), fields, schema } : unreadable;
}

// ---------------------------------------------------------------- rows -> schema

function fieldValueSchema(field: StructureField): JsonSchema {
  switch (field.type) {
    case "text":
      return { type: "string" };
    case "choice":
      return { enum: optionValues(field.options), type: "string" };
    case "object":
      return objectSchema(field.children);
    case "list_text":
      return { items: { type: "string" }, type: "array" };
    case "list_number":
      return { items: { type: "number" }, type: "array" };
    case "list_object":
      return { items: objectSchema(field.children), type: "array" };
    default:
      return { type: field.type };
  }
}

function objectSchema(fields: StructureField[]): JsonSchema {
  return {
    additionalProperties: false,
    properties: Object.fromEntries(
      fields.map((field) => {
        const value = fieldValueSchema(field);
        const description = field.description.trim();
        // Every key is always present; an optional one may hold null. This is the
        // form every provider's structured output accepts.
        const property = field.required ? value : { anyOf: [value, { type: "null" }] };
        return [field.name.trim(), description ? { ...property, description } : property];
      }),
    ),
    required: fields.map((field) => field.name.trim()),
    type: "object",
  };
}

/** The schema to save, or null when no structure is set. */
export function structureToSchema(draft: StructureDraft, kind: StructureKind): JsonSchema | null {
  if (draft.schema) {
    return draft.schema;
  }
  if (kind === "list" && draft.itemType !== "object") {
    return { items: { type: draft.itemType === "text" ? "string" : "number" }, type: "array" };
  }
  if (!draft.fields.length) {
    return null;
  }
  const schema = objectSchema(draft.fields);
  return kind === "list" ? { items: schema, type: "array" } : schema;
}

function fieldsProblem(fields: StructureField[]): StructureProblem | null {
  const names = fields.map((field) => field.name.trim());
  if (names.some((name) => !name)) {
    return "field_name";
  }
  if (new Set(names).size !== names.length) {
    return "duplicate_name";
  }
  for (const field of fields) {
    if (field.type === "choice" && !optionValues(field.options).length) {
      return "options";
    }
    if (hasChildren(field.type)) {
      const problem = field.children.length ? fieldsProblem(field.children) : "empty_object";
      if (problem) {
        return problem;
      }
    }
  }
  return null;
}

export function structureProblem(draft: StructureDraft): StructureProblem | null {
  return draft.schema || draft.itemType !== "object" ? null : fieldsProblem(draft.fields);
}

export function structureProblemText(problem: StructureProblem, t: I18nContextValue["t"]): string {
  switch (problem) {
    case "field_name":
      return t("react.registry.structure_problem_field_name", "Give every field a name.");
    case "duplicate_name":
      return t("react.registry.structure_problem_duplicate_name", "Two fields next to each other have the same name.");
    case "options":
      return t("react.registry.structure_problem_options", "List the allowed values of every “One of…” field.");
    case "empty_object":
      return t("react.registry.structure_problem_empty_object", "Add at least one field inside every object.");
  }
}

export function countFields(fields: StructureField[]): number {
  return fields.reduce((total, field) => total + 1 + countFields(field.children), 0);
}

export function countNullableFields(fields: StructureField[]): number {
  return fields.reduce(
    (total, field) => total + (field.required ? 0 : 1) + countNullableFields(field.children),
    0,
  );
}

// ---------------------------------------------------------------- editing

/** Replace, change or remove (null) one field anywhere in the tree. */
export function updateField(
  fields: StructureField[],
  id: string,
  change: (field: StructureField) => StructureField | null,
): StructureField[] {
  return fields.flatMap((field) => {
    if (field.id === id) {
      const next = change(field);
      return next ? [next] : [];
    }
    return [field.children.length ? { ...field, children: updateField(field.children, id, change) } : field];
  });
}

// ---------------------------------------------------------------- example -> rows

function fieldFromExamples(name: string, values: unknown[], total: number): StructureField {
  const present = values.filter((value) => value !== null && value !== undefined);
  const first = present[0];
  const base = { name, required: present.length === total && total > 0 };
  if (typeof first === "number") {
    return newStructureField({ ...base, type: "number" });
  }
  if (typeof first === "boolean") {
    return newStructureField({ ...base, type: "boolean" });
  }
  if (Array.isArray(first)) {
    const elements = present.flatMap((value) => (Array.isArray(value) ? (value as unknown[]) : []));
    const records = elements.filter(isRecord).filter((element) => Object.keys(element).length);
    if (records.length) {
      return newStructureField({ ...base, children: fieldsFromExamples(records), type: "list_object" });
    }
    return newStructureField({ ...base, type: typeof elements[0] === "number" ? "list_number" : "list_text" });
  }
  if (isRecord(first) && Object.keys(first).length) {
    return newStructureField({ ...base, children: fieldsFromExamples(present.filter(isRecord)), type: "object" });
  }
  return newStructureField({ ...base, type: "text" });
}

/** Fields seen in any of the examples; one missing or null somewhere is optional. */
function fieldsFromExamples(records: Array<Record<string, unknown>>): StructureField[] {
  const names = [...new Set(records.flatMap((record) => Object.keys(record)))];
  return names.map((name) => fieldFromExamples(name, records.map((record) => record[name]), records.length));
}

export function exampleProblemText(problem: ExampleProblem, t: I18nContextValue["t"]): string {
  switch (problem) {
    case "invalid_json":
      return t("react.registry.structure_example_invalid", "This is not valid JSON. Check the brackets, commas and quotes.");
    case "list_for_json":
      return t("react.registry.structure_example_list_for_json", "This is a list, but the type is JSON. Paste one object, or change the type to List.");
    case "no_fields":
      return t("react.registry.structure_example_no_fields", "The example needs an object with at least one field.");
  }
}

export function structureExamplePlaceholder(kind: StructureKind): string {
  return kind === "list" ? '[\n  { "description": "Office chair", "quantity": 2 }\n]' : '{\n  "supplier": "ACME",\n  "total": 241.5\n}';
}

export function structureFromExample(
  text: string,
  kind: StructureKind,
): { draft: StructureDraft } | { problem: ExampleProblem } {
  // An example copied from a chat or a document often keeps its code fence.
  const source = text.trim().replace(/^```[a-z]*\s*/i, "").replace(/```$/, "");
  let value: unknown;
  try {
    value = JSON.parse(source);
  } catch {
    return { problem: "invalid_json" };
  }
  if (kind === "json" && Array.isArray(value)) {
    return { problem: "list_for_json" };
  }
  const elements: unknown[] = Array.isArray(value) ? value : [value];
  const records = elements.filter(isRecord).filter((element) => Object.keys(element).length);
  if (records.length && records.length === elements.length) {
    return { draft: { ...emptyStructure(), fields: fieldsFromExamples(records) } };
  }
  if (kind === "list" && Array.isArray(value) && value.length) {
    for (const [type, itemType] of [["string", "text"], ["number", "number"]] as const) {
      if (elements.every((element) => typeof element === type)) {
        return { draft: { ...emptyStructure(), itemType } };
      }
    }
  }
  return { problem: "no_fields" };
}

// ---------------------------------------------------------------- preview

function previewValue(field: StructureField, pad: string): string {
  switch (field.type) {
    case "text":
      return '"text"';
    case "number":
      return "0.5";
    case "integer":
      return "1";
    case "boolean":
      return "true | false";
    case "choice":
      return optionValues(field.options).map((option) => JSON.stringify(option)).join(" | ") || '"…"';
    case "list_text":
      return '["text", …]';
    case "list_number":
      return "[0.5, …]";
    case "object":
      return previewObject(field.children, pad);
    case "list_object":
      return `[${previewObject(field.children, pad)}, …]`;
  }
}

function previewObject(fields: StructureField[], pad: string): string {
  if (!fields.length) {
    return "{ }";
  }
  const inner = `${pad}  `;
  const lines = fields.map((field) => {
    const empty = field.required ? "" : " | null";
    return `${inner}${JSON.stringify(field.name || "…")}: ${previewValue(field, inner)}${empty}`;
  });
  return `{\n${lines.join(",\n")}\n${pad}}`;
}

/** What the model must return, for reading; it is not valid JSON. */
export function structurePreview(draft: StructureDraft, kind: StructureKind): string {
  if (!draft.editable) {
    return JSON.stringify(draft.schema, null, 2);
  }
  if (kind === "json") {
    return previewObject(draft.fields, "");
  }
  if (draft.itemType !== "object") {
    return draft.itemType === "text" ? '["text", …]' : "[0.5, …]";
  }
  return `[\n  ${previewObject(draft.fields, "  ")},\n  …\n]`;
}

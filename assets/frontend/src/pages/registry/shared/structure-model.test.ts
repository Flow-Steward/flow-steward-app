import {
  countNullableFields,
  newStructureField,
  structureFromExample,
  structureFromSchema,
  structurePreview,
  structureProblem,
  structureToSchema,
  emptyStructure,
  type StructureDraft,
} from "@/pages/registry/shared/structure-model";

const INVOICE = {
  additionalProperties: false,
  properties: {
    status: { enum: ["ok", "unreadable"], type: "string" },
    total: { anyOf: [{ type: "number" }, { type: "null" }], description: "Total to pay" },
    pages: { type: "integer" },
    supplier: {
      additionalProperties: false,
      properties: { name: { type: "string" }, vat: { anyOf: [{ type: "string" }, { type: "null" }] } },
      required: ["name", "vat"],
      type: "object",
    },
    notes: { items: { type: "string" }, type: "array" },
    lines: {
      items: { additionalProperties: false, properties: { sum: { type: "number" } }, required: ["sum"], type: "object" },
      type: "array",
    },
  },
  required: ["status", "total", "pages", "supplier", "notes", "lines"],
  type: "object",
};

function edited(draft: StructureDraft): StructureDraft {
  return { ...draft, schema: null };
}

function draftOf(result: ReturnType<typeof structureFromExample>): StructureDraft {
  if (!("draft" in result)) {
    throw new Error(result.problem);
  }
  return result.draft;
}

describe("structure model", () => {
  it("shows a schema as rows and writes the same schema back after an edit", () => {
    const draft = structureFromSchema(INVOICE, "json");
    expect(draft.editable).toBe(true);
    expect(draft.fields.map((field) => [field.name, field.type, field.required])).toEqual([
      ["status", "choice", true],
      ["total", "number", false],
      ["pages", "integer", true],
      ["supplier", "object", true],
      ["notes", "list_text", true],
      ["lines", "list_object", true],
    ]);
    expect(countNullableFields(draft.fields)).toBe(2);
    expect(structureToSchema(edited(draft), "json")).toEqual(INVOICE);
  });

  it.each([
    ["a rule the table has no column for", { ...INVOICE, properties: { ...INVOICE.properties, pages: { minimum: 1, type: "integer" } } }],
    ["a key that may be left out", { ...INVOICE, required: ["status"] }],
    ["an object open to other keys", { ...INVOICE, additionalProperties: true }],
    ["a title", { ...INVOICE, title: "Invoice" }],
  ])("keeps a schema with %s exactly as it is", (_name, schema) => {
    const draft = structureFromSchema(schema, "json");
    expect(draft.editable).toBe(false);
    expect(structureToSchema(draft, "json")).toBe(schema);
    expect(structureProblem(draft)).toBeNull();
  });

  it.each(["string", "number"])("reads and writes a list of plain %s values", (type) => {
    const schema = { items: { type }, type: "array" };
    const draft = structureFromSchema(schema, "list");
    expect(draft.editable).toBe(true);
    expect(structureToSchema(edited(draft), "list")).toEqual(schema);
  });

  it("shows the fields in the order of required, which the database keeps", () => {
    const schema = {
      additionalProperties: false,
      properties: { id: { type: "string" }, total: { type: "number" }, status: { type: "string" } },
      required: ["status", "total", "id"],
      type: "object",
    };
    expect(structureFromSchema(schema, "json").fields.map((field) => field.name)).toEqual(["status", "total", "id"]);
  });

  it("wraps the fields of a list item in an array", () => {
    const draft = { ...emptyStructure(), fields: [newStructureField({ name: "sum", type: "number" })] };
    const schema = structureToSchema(draft, "list");
    expect(schema).toMatchObject({ items: { properties: { sum: { type: "number" } } }, type: "array" });
    expect(structureFromSchema(schema, "list").fields).toHaveLength(1);
    expect(structurePreview(draft, "list")).toContain('"sum": 0.5');
  });

  it("takes fields from every example in a list, and makes a missing one optional", () => {
    const draft = draftOf(structureFromExample('```json\n[{"name":"Chair","qty":2},{"name":"Desk","tags":["a"],"qty":null}]\n```', "list"));
    expect(draft.fields.map((field) => [field.name, field.type, field.required])).toEqual([
      ["name", "text", true],
      ["qty", "number", false],
      ["tags", "list_text", false],
    ]);
  });

  it("reads nested examples and plain lists", () => {
    const nested = draftOf(structureFromExample('{"supplier":{"name":"ACME"},"lines":[{"sum":1}],"rates":[1.5]}', "json"));
    expect(nested.fields.map((field) => [field.type, field.children.length])).toEqual([["object", 1], ["list_object", 1], ["list_number", 0]]);
    expect(draftOf(structureFromExample('["a","b"]', "list")).itemType).toBe("text");
  });

  it.each([
    ['{"total": 1', "json", "invalid_json"],
    ['[{"total": 1}]', "json", "list_for_json"],
    ["{}", "json", "no_fields"],
    ["[]", "list", "no_fields"],
    ["12", "json", "no_fields"],
  ] as const)("explains why %s cannot be used", (text, kind, problem) => {
    expect(structureFromExample(text, kind)).toEqual({ problem });
  });

  it.each([
    [[newStructureField()], "field_name"],
    [[newStructureField({ name: "a" }), newStructureField({ name: " a " })], "duplicate_name"],
    [[newStructureField({ name: "a", options: " , ", type: "choice" })], "options"],
    [[newStructureField({ name: "a", type: "object" })], "empty_object"],
    [[newStructureField({ children: [newStructureField()], name: "a", type: "list_object" })], "field_name"],
  ])("finds the problem in the rows (%#)", (fields, problem) => {
    expect(structureProblem({ ...emptyStructure(), fields })).toBe(problem);
  });
});

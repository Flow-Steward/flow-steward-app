import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { MemoryRouter } from "react-router";

import {
  ContractEditorCard,
  normalizeContractDraftItems,
  normalizeDataContractOptions,
} from "@/pages/registry/skills/detail/contract-editor";
import { contractItemsPayload, itemsWithoutStructure, structuresProblem } from "@/pages/registry/skills/detail/contract-items";
import { fallbackContext } from "@/lib/i18n/context";

const TOTAL = {
  additionalProperties: false,
  properties: { total: { type: "number" } },
  required: ["total"],
  type: "object",
};
const SHARED = normalizeDataContractOptions([
  { contract_id: "contact.v1", display_name: "Contact", enabled: true, kind: "json", schema_json: TOTAL, skill_count: 4 },
  { contract_id: "auto.result.v1", display_name: "Result", enabled: true, kind: "json", schema_json: { type: "object" } },
  { contract_id: "tags.v1", display_name: "Tags", enabled: true, kind: "list", schema_json: { items: { type: "string" }, type: "array" } },
]);

const onSave = vi.fn();

function Editor({ of = "output", rows }: Readonly<{ of?: "input" | "output"; rows: Array<Record<string, unknown>> }>) {
  const [items, setItems] = useState(() => normalizeContractDraftItems(rows, true));
  return (
    <MemoryRouter>
      <ContractEditorCard
        addLabel="Add"
        contractOptions={SHARED}
        emptyMessage="Empty"
        fieldOptions={[]}
        items={items}
        onAdd={() => undefined}
        onChange={(index, next) => setItems((current) => current.map((item, position) => (position === index ? { ...item, ...next } : item)))}
        onRemove={(index) => setItems((current) => current.filter((_, position) => position !== index))}
        onSave={() => onSave(structuresProblem(items, fallbackContext.t) || contractItemsPayload(items), itemsWithoutStructure(items))}
        requiredByDefault
        saveLabel="Save"
        saveStatus=""
        saving={false}
        structureOf={of}
        title="Fields"
      />
    </MemoryRouter>
  );
}

const RESULT = { contract_id: "", name: "result", required: true, type: "json" };

function saved(): unknown {
  return onSave.mock.calls.at(-1)?.[0];
}

describe("structure of a skill output", () => {
  beforeEach(() => onSave.mockReset());

  it("warns that a structure is not set, and a derived one counts as not set", async () => {
    render(<Editor rows={[{ ...RESULT, contract_id: "auto.result.v1" }, { name: "note", type: "text" }]} />);
    expect(screen.getByText("The structure is not set.")).toBeInTheDocument();
    expect(screen.getAllByRole("region")).toHaveLength(1);
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(onSave.mock.calls[0]?.[1]).toBe(1);
  });

  it("creates the fields from an example, lets them be corrected and saves the schema", async () => {
    const user = userEvent.setup();
    render(<Editor rows={[RESULT]} />);
    await user.click(screen.getByRole("button", { name: "Paste example JSON" }));
    const example = screen.getByLabelText("Example of a correct answer");
    await user.click(example);
    await user.paste('{"total": 12.5');
    await user.click(screen.getByRole("button", { name: "Create fields" }));
    expect(screen.getByRole("alert")).toHaveTextContent("This is not valid JSON");
    await user.click(example);
    await user.paste(', "supplier": {"name": "ACME"}}');
    await user.click(screen.getByRole("button", { name: "Create fields" }));

    const supplier = screen.getByRole("group", { name: "supplier" });
    await user.click(within(supplier).getByRole("button", { name: "Add field inside supplier" }));
    await user.type(within(supplier).getAllByLabelText("Field").at(-1) as HTMLElement, "vat");
    await user.click(within(screen.getByRole("group", { name: "vat" })).getByText("Required"));
    await user.click(screen.getByRole("button", { name: "Save" }));

    expect(saved()).toEqual([{
      contract_id: "",
      description: "",
      name: "result",
      required: true,
      schema: {
        additionalProperties: false,
        properties: {
          total: { type: "number" },
          supplier: {
            additionalProperties: false,
            properties: { name: { type: "string" }, vat: { anyOf: [{ type: "string" }, { type: "null" }] } },
            required: ["name", "vat"],
            type: "object",
          },
        },
        required: ["total", "supplier"],
        type: "object",
      },
      type: "json",
    }]);
  });

  it("offers only shared structures of the same kind and links the chosen one", async () => {
    const user = userEvent.setup();
    render(<Editor rows={[RESULT]} />);
    await user.click(screen.getByRole("button", { name: "Use existing structure" }));
    expect(screen.queryByText("Tags")).not.toBeInTheDocument();
    expect(screen.queryByText("Result")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Contact/ }));
    expect(screen.getByRole("link", { name: "Contact" })).toHaveAttribute("href", "/registry/data-contracts/contact.v1");
    expect(screen.getByLabelText("Field")).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(saved()).toEqual([expect.objectContaining({ contract_id: "contact.v1" })]);
    expect(saved()).not.toEqual([expect.objectContaining({ schema: expect.anything() as unknown })]);

    await user.click(screen.getByRole("button", { name: "Make own copy" }));
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(saved()).toEqual([expect.objectContaining({ contract_id: "", schema: TOTAL })]);
  });

  it("saves an untouched structure unchanged, also one the table cannot show", async () => {
    const strict = { properties: { total: { minimum: 0, type: "number" } }, type: "object" };
    render(<Editor rows={[{ ...RESULT, contract_id: "skill_io:s:output:result", schema: strict }]} />);
    expect(screen.getByText(/shown as JSON Schema/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(saved()).toEqual([{ ...RESULT, description: "", schema: strict }]);
  });

  it("keeps the fields when JSON becomes a list and drops them for plain text", async () => {
    const user = userEvent.setup();
    render(<Editor rows={[{ ...RESULT, schema: TOTAL }]} />);
    const outputType = screen.getByRole("combobox", { name: "Type" });
    await user.click(outputType);
    await user.click(screen.getByRole("option", { name: "list" }));
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(saved()).toEqual([expect.objectContaining({ schema: { items: TOTAL, type: "array" }, type: "list" })]);
    await user.click(outputType);
    await user.click(screen.getByRole("option", { name: "text" }));
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(saved()).toEqual([{ ...RESULT, description: "", type: "text" }]);
  });

  it("does not save an unfinished structure", async () => {
    const user = userEvent.setup();
    render(<Editor rows={[RESULT]} />);
    await user.click(screen.getByRole("button", { name: "Add fields by hand" }));
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(saved()).toBe("result: Give every field a name.");
  });

  it("keeps the cursor in the output name while it is typed", async () => {
    const user = userEvent.setup();
    render(<Editor rows={[RESULT]} />);
    await user.type(screen.getByLabelText("Name"), "_v2");
    expect(screen.getByLabelText("Name")).toHaveValue("result_v2");
  });

  it("describes an input in its own words and saves the same schema", async () => {
    const user = userEvent.setup();
    render(<Editor of="input" rows={[{ ...RESULT, name: "order" }]} />);
    expect(screen.getByText(/The skill starts with anything here/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Paste example JSON" }));
    await user.click(screen.getByLabelText("Example of a correct input"));
    await user.paste('{"total": 1.5}');
    await user.click(screen.getByRole("button", { name: "Create fields" }));
    expect(screen.getByText("The skill expects")).toBeInTheDocument();
    expect(screen.queryByText(/model must return|Description for the model/)).not.toBeInTheDocument();
    await user.click(within(screen.getByRole("group", { name: "total" })).getByText("Required"));
    expect(screen.getByText("A field that is not required may be null or left out.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(saved()).toEqual([expect.objectContaining({
      name: "order",
      schema: { ...TOTAL, properties: { total: { anyOf: [{ type: "number" }, { type: "null" }] } } },
    })]);
  });

  it("says that a shared structure does not check an input", () => {
    render(<Editor of="input" rows={[{ ...RESULT, contract_id: "contact.v1" }]} />);
    expect(screen.getByText(/It only describes this input/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Make own copy" })).toBeInTheDocument();
  });
});

import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { SharedStructurePanel } from "@/pages/registry/data-contracts/detail/structure-panel";

const CONTACT = {
  contract_id: "contact.v1",
  kind: "json",
  schema_json: {
    additionalProperties: false,
    properties: { email: { type: "string" } },
    required: ["email"],
    type: "object",
  },
  skill_count: 4,
};

function setup(props: Partial<Parameters<typeof SharedStructurePanel>[0]> = {}) {
  const onSave = vi.fn(async () => true as boolean | null);
  render(
    <SharedStructurePanel contract={CONTACT} editable onEdit={vi.fn()} onSave={onSave} platformMade={false} saving={false} {...props} />,
  );
  return { onSave, user: userEvent.setup() };
}

describe("shared structure", () => {
  it("says how many skills an edit reaches and saves only the schema", async () => {
    const { onSave, user } = setup();
    expect(screen.getByText(/Skills using it: 4/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save structure" })).toBeDisabled();
    await user.type(screen.getByLabelText("Description for the model"), "Work address");
    await user.click(screen.getByRole("button", { name: "Save structure" }));
    expect(onSave).toHaveBeenCalledWith({
      ...CONTACT.schema_json,
      properties: { email: { description: "Work address", type: "string" } },
    });
    await waitFor(() => expect(screen.getByRole("button", { name: "Save structure" })).toBeDisabled());
  });

  it("replaces the fields with those of a pasted example", async () => {
    const { onSave, user } = setup();
    await user.click(screen.getByRole("button", { name: "Paste example JSON" }));
    await user.click(screen.getByLabelText("Example of a correct answer"));
    await user.paste('{"supplier": "ACME", "total": 2}');
    await user.click(screen.getByRole("button", { name: "Create fields" }));
    await user.click(screen.getByRole("button", { name: "Save structure" }));
    expect(onSave).toHaveBeenCalledWith(expect.objectContaining({ required: ["supplier", "total"] }));
  });

  it("keeps the edit when the save is refused", async () => {
    const { user } = setup({ onSave: async () => false });
    await user.type(screen.getByLabelText("Description for the model"), "Work address");
    await user.click(screen.getByRole("button", { name: "Save structure" }));
    expect(screen.getByLabelText("Description for the model")).toHaveValue("Work address");
    expect(screen.getByRole("button", { name: "Save structure" })).toBeEnabled();
  });

  it("offers an example or fields by hand while nothing is described", () => {
    setup({ contract: { ...CONTACT, schema_json: {} } });
    expect(screen.getByText("The structure is not set.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Paste example JSON" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add fields by hand" })).toBeInTheDocument();
  });

  it("is read-only when it cannot be edited", () => {
    setup({ editable: false });
    expect(screen.getByLabelText("Field")).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Save structure" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Paste example JSON" })).not.toBeInTheDocument();
  });
});

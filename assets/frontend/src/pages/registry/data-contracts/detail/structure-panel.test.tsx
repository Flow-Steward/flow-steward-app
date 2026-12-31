import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { useHasCapability } from "@/lib/auth/capabilities";
import { fetchJson } from "@/lib/http/client";
import { SharedStructurePanel } from "@/pages/registry/data-contracts/detail/structure-panel";

vi.mock("@/lib/auth/capabilities", () => ({ useHasCapability: vi.fn() }));
vi.mock("@/lib/http/client", () => ({ fetchJson: vi.fn() }));

const CONTACT = {
  contract_id: "contact.v1",
  derived_from_kind: "",
  kind: "json",
  projection_mode: "manual",
  schema_json: {
    additionalProperties: false,
    properties: { email: { type: "string" } },
    required: ["email"],
    type: "object",
  },
  skill_count: 4,
};

describe("shared structure", () => {
  beforeEach(() => {
    vi.mocked(useHasCapability).mockReturnValue(true);
    vi.mocked(fetchJson).mockReset().mockResolvedValue({});
  });

  it("says how many skills an edit reaches and saves only the schema", async () => {
    const user = userEvent.setup();
    const onSaved = vi.fn(async () => undefined);
    render(<SharedStructurePanel contract={CONTACT} onSaved={onSaved} />);
    expect(screen.getByText(/Skills using it: 4/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save structure" })).toBeDisabled();
    await user.type(screen.getByLabelText("Description for the model"), "Work address");
    await user.click(screen.getByRole("button", { name: "Save structure" }));
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    const [url, init] = vi.mocked(fetchJson).mock.calls[0] ?? [];
    expect(url).toBe("/api/data-contracts/contact.v1");
    expect(init?.method).toBe("PATCH");
    expect(JSON.parse(init?.body as string)).toEqual({
      schema: {
        ...CONTACT.schema_json,
        properties: { email: { description: "Work address", type: "string" } },
      },
    });
    expect(screen.getByRole("status")).toHaveTextContent("Saved.");
  });

  it.each([
    ["made by the platform", { ...CONTACT, projection_mode: "derived" }, true],
    ["seen by someone who cannot change it", CONTACT, false],
  ])("is read-only when %s", (_name, contract, allowed) => {
    vi.mocked(useHasCapability).mockReturnValue(allowed);
    render(<SharedStructurePanel contract={contract} onSaved={vi.fn()} />);
    expect(screen.getByLabelText("Field")).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Save structure" })).not.toBeInTheDocument();
  });
});

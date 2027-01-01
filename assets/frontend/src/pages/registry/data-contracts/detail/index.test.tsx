import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";

import { useHasCapability } from "@/lib/auth/capabilities";
import { fetchJson } from "@/lib/http/client";
import { appHref } from "@/lib/routing/app-href";
import { RegistryDataContractsDetailPage } from "@/pages/registry/data-contracts/detail";

vi.mock("@/lib/auth/capabilities", () => ({ useHasCapability: vi.fn() }));
vi.mock("@/lib/http/client", () => ({ fetchJson: vi.fn() }));

const CONTACT = {
  contract_id: "contact.v1",
  derived_from_kind: "",
  description: "A person to write to",
  display_name: "Contact",
  enabled: true,
  kind: "json",
  projection_mode: "manual",
  schema_json: { additionalProperties: false, properties: { email: { type: "string" } }, required: ["email"], type: "object" },
  skill_count: 1,
  uses: [
    { direction: "input", display_name: "Order check", entity_id: "order_check", entity_type: "skill", field: "customer" },
    { direction: "output", display_name: "Find contact", entity_id: "find_contact", entity_type: "workflow", field: "person" },
  ],
};

function open(contract: Record<string, unknown> = CONTACT, query = "") {
  vi.mocked(fetchJson).mockReset().mockImplementation(async (url) => (String(url).includes("/history") ? [] : contract));
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[`/registry/data-contracts/contact.v1${query}`]}>
        <Routes>
          <Route element={<RegistryDataContractsDetailPage />} path="/registry/data-contracts/:contractId" />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return userEvent.setup();
}

describe("structure page", () => {
  beforeEach(() => vi.mocked(useHasCapability).mockReturnValue(true));

  it("shows every place that uses the structure, with the field and a link", async () => {
    const user = open();
    await user.click(await screen.findByRole("tab", { name: "Used in" }));
    expect(screen.getByText("Input: customer")).toBeInTheDocument();
    expect(screen.getByText("Output: person")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Order check" })).toHaveAttribute("href", appHref("/registry/skills/order_check?tab=io"));
    expect(screen.getByRole("link", { name: "Find contact" })).toHaveAttribute("href", appHref("/registry/workflows/find_contact"));
  });

  it("keeps unsaved fields while another tab is open", async () => {
    const user = open();
    await user.type(await screen.findByLabelText("Description for the model"), "Work address");
    await user.click(screen.getByRole("tab", { name: "Used in" }));
    await user.click(screen.getByRole("tab", { name: "Structure" }));
    expect(screen.getByLabelText("Description for the model")).toHaveValue("Work address");
  });

  it("renames the structure without touching its fields", async () => {
    const user = open(CONTACT, "?tab=details");
    const name = await screen.findByLabelText("Display Name");
    await user.clear(name);
    await user.type(name, "Person");
    await user.click(screen.getByRole("button", { name: "Save details" }));
    const call = vi.mocked(fetchJson).mock.calls.find(([, init]) => init?.method === "PATCH");
    expect(call?.[0]).toBe("/api/data-contracts/contact.v1");
    expect(JSON.parse(call?.[1]?.body as string)).toEqual({ description: "A person to write to", display_name: "Person" });
  });

  it.each([
    ["made by the platform", { ...CONTACT, projection_mode: "derived" }, true],
    ["seen by someone who cannot change it", CONTACT, false],
  ])("is read-only when %s", async (_name, contract, allowed) => {
    vi.mocked(useHasCapability).mockReturnValue(allowed);
    open(contract);
    await waitFor(() => expect(screen.getByLabelText("Field")).toBeDisabled());
    expect(screen.queryByRole("button", { name: "Save structure" })).not.toBeInTheDocument();
  });
});

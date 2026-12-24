import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { MemoryRouter } from "react-router";

import { base, basesView, serve } from "@/test/knowledge-base";
import { KnowledgeBaseStepSetup } from "./detail-knowledge-base-step";

vi.mock("@/lib/http/client", () => ({ fetchJson: vi.fn() }));
beforeEach(() => vi.clearAllMocks());

const paint = { id: "t1", name: "Paint", fields: [{ key: "price", label: "Price", kind: "number", fields: [] }] };
const reads = { ...base, id: "r1", name: "Read me", workflow_read: true, types: [paint] };
const updates = { ...base, id: "u1", name: "Update me", workflow_update: true, types: [paint] };
const closed = { ...base, id: "c1", name: "Closed one", audience: "operators", workflow_read: true, workflow_update: true };

function setUpStep(initial: Record<string, unknown>, bases: object[] = [reads, updates], workflow: object = {}) {
  serve({ "GET ": basesView(false, bases), "GET /u1": updates, "GET /r1": reads });
  const saved = vi.fn();
  function Harness() {
    const [config, setConfig] = useState(initial);
    const ctx = {
      ...workflow,
      stepKindConfig: config,
      replaceStepKindConfigField: (_kind: string, field: string, value: unknown) => setConfig((current) => {
        const next = { ...current, [field]: value };
        saved(next);
        return next;
      }),
      renderWorkflowVariableInput: ({ ariaLabel, onChange, value }: { ariaLabel: string; onChange: (value: string) => void; value: string }) => (
        <input aria-label={ariaLabel} onChange={(event) => onChange(event.target.value)} value={value} />
      ),
    };
    return <KnowledgeBaseStepSetup ctx={ctx} inputClass="" />;
  }
  const { unmount } = render(<MemoryRouter><QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><Harness /></QueryClientProvider></MemoryRouter>);
  return Object.assign(saved, { close: unmount });
}

describe("the knowledge base step", () => {
  it("offers a reading step only the bases workflows may read", async () => {
    const saved = setUpStep({ action: "search", base_ids: [] });
    fireEvent.click(await screen.findByRole("checkbox", { name: "Read me" }));
    expect(screen.queryByText("Update me")).not.toBeInTheDocument();
    expect(saved).toHaveBeenLastCalledWith({ action: "search", base_ids: ["r1"] });
  });

  it("connects columns of a table with the fields of a card type", async () => {
    const saved = setUpStep({ action: "save_draft", base_ids: ["u1"], entity_type: "Paint", cards: "state.rows.rows" });
    fireEvent.change(await screen.findByLabelText("Price"), { target: { value: "Price EUR" } });
    fireEvent.change(screen.getByLabelText("Title"), { target: { value: "Name" } });
    expect(saved).toHaveBeenLastCalledWith(expect.objectContaining({ card: { title: "Name", fields: { price: "Price EUR" } } }));
    fireEvent.change(screen.getByLabelText("Price"), { target: { value: "" } });
    expect(saved).toHaveBeenLastCalledWith(expect.objectContaining({ card: { title: "Name", fields: {} } }));
  });

  it("keeps the file of the run with the cards, and forgets its places with it", async () => {
    const saved = setUpStep({ action: "save_draft", base_ids: ["u1"], cards: "state.rows.rows", original: { file: "state.inputs.prices" } });
    fireEvent.change(await screen.findByLabelText(/Row of the first card/), { target: { value: "2" } });
    expect(saved).toHaveBeenLastCalledWith(expect.objectContaining({ original: { file: "state.inputs.prices", first_row: 2 } }));
    fireEvent.change(screen.getByLabelText(/Name of the file/), { target: { value: "prices.xlsx" } });
    expect(saved).toHaveBeenLastCalledWith(expect.objectContaining({ original: { file: "state.inputs.prices", first_row: 2, name: "prices.xlsx" } }));
    fireEvent.change(screen.getByLabelText("File of the run"), { target: { value: "" } });
    expect(saved).toHaveBeenLastCalledWith(expect.objectContaining({ original: {} }));
  });

  it("asks what a missing record means before it compares", async () => {
    const saved = setUpStep({ action: "compare", base_ids: ["u1"], records: "state.rows" });
    fireEvent.change(await screen.findByLabelText("Column that names a record"), { target: { value: "id" } });
    fireEvent.click(screen.getByRole("combobox", { name: "What a missing record means" }));
    fireEvent.click(await screen.findByRole("option", { name: /This is the full list/ }));
    expect(saved).toHaveBeenLastCalledWith(expect.objectContaining({ record_key: "id", full_list: true }));
  });

  it("says that the records are all changes since the publication", async () => {
    const saved = setUpStep({ action: "compare", base_ids: ["u1"], records: "state.rows", full_list: false, replace_waiting: true });
    const missing = await screen.findByRole("combobox", { name: "What a missing record means" });
    expect(missing).toHaveTextContent("These are all changes since the publication");
    fireEvent.change(screen.getByLabelText(/When the source was like that/), { target: { value: "state.released_at" } });
    fireEvent.change(screen.getByLabelText(/Which state of the source it was/), { target: { value: "state.commit" } });
    expect(saved).toHaveBeenLastCalledWith(expect.objectContaining({ as_of: "state.released_at", source_version: "state.commit", replace_waiting: true }));
    fireEvent.click(missing);
    fireEvent.click(await screen.findByRole("option", { name: /This is the full list/ }));
    expect(saved).toHaveBeenLastCalledWith(expect.objectContaining({ full_list: true, replace_waiting: false }));
  });

  it("keeps the time and the state of the source together", async () => {
    const compare = { action: "compare", base_ids: ["u1"], records: "state.rows", full_list: false };
    const saved = setUpStep(compare);
    const time = await screen.findByLabelText(/When the source was like that/);
    const state = () => screen.getByLabelText(/Which state of the source it was/);
    expect(screen.queryByText(/is missing/)).not.toBeInTheDocument();
    fireEvent.change(time, { target: { value: "state.released_at" } });
    expect(screen.getByText("The state of the source is missing")).toBeInTheDocument();
    fireEvent.change(state(), { target: { value: "state.commit" } });
    expect(screen.queryByText(/is missing/)).not.toBeInTheDocument();
    fireEvent.change(time, { target: { value: "" } });
    expect(screen.getByText("The time of the source is missing")).toBeInTheDocument();
    fireEvent.change(time, { target: { value: "state.released_at" } });

    // Saved and opened again.
    const stored = JSON.parse(JSON.stringify(saved.mock.lastCall?.[0])) as Record<string, unknown>;
    saved.close();
    setUpStep(stored);
    await waitFor(() => expect(screen.getByLabelText(/When the source was like that/)).toHaveValue("state.released_at"));
    expect(state()).toHaveValue("state.commit");
    expect(screen.queryByText(/is missing/)).not.toBeInTheDocument();
  });

  it("takes the result of a comparison in the place of rows", async () => {
    const saved = setUpStep({ action: "save_draft", base_ids: ["u1"] });
    expect(screen.queryByLabelText(/Texts a model wrote/)).not.toBeInTheDocument();
    fireEvent.change(await screen.findByLabelText("or the result of a Compare step"), { target: { value: "state.changes" } });
    expect(screen.queryByLabelText("Rows or cards to save")).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/Texts a model wrote/), { target: { value: "state.texts" } });
    expect(saved).toHaveBeenLastCalledWith(expect.objectContaining({ comparison: "state.changes", texts: "state.texts" }));
  });

  it("counts links from a base it updates to one it only reads", async () => {
    const saved = setUpStep({ action: "save_links", base_ids: ["u1", "r1"], links: "state.pairs" });
    fireEvent.change(await screen.findByLabelText("Column with the number of cases"), { target: { value: "orders" } });
    expect(saved).toHaveBeenLastCalledWith(expect.objectContaining({ link: { cases: "orders" } }));
    fireEvent.change(screen.getByLabelText(/Leave out links weaker than/), { target: { value: "1.2" } });
    expect(saved).toHaveBeenLastCalledWith(expect.objectContaining({ min_strength: "1.2" }));
    await waitFor(() => expect(screen.getByRole("combobox", { name: "Knowledge base of the other card" })).toHaveTextContent("Read me"));
    expect(screen.queryByText("This step names a base it may not use")).not.toBeInTheDocument();
  });

  it("says that a chosen base may no longer be used", async () => {
    setUpStep({ action: "list", base_ids: ["u1"] });
    await waitFor(() => expect(screen.getByText("This step names a base it may not use")).toBeInTheDocument());
  });

  it("lets a base be unticked that a search may no longer use", async () => {
    const saved = setUpStep({ action: "search", base_ids: ["r1", "u1", "gone"] });
    fireEvent.click(await screen.findByRole("checkbox", { name: "Update me (may not be used)" }));
    expect(saved).toHaveBeenLastCalledWith({ action: "search", base_ids: ["r1", "gone"] });
    fireEvent.click(screen.getByRole("checkbox", { name: "Archived or deleted knowledge base (may not be used)" }));
    expect(saved).toHaveBeenLastCalledWith({ action: "search", base_ids: ["r1"] });
    expect(screen.queryByText("This step names a base it may not use")).not.toBeInTheDocument();
  });

  it("keeps one base when a search becomes an action with one base", async () => {
    const saved = setUpStep({ action: "search", base_ids: ["r1", "u1"] }, [reads, { ...updates, workflow_read: true }]);
    await screen.findByRole("checkbox", { name: "Read me" });
    fireEvent.click(screen.getByRole("combobox", { name: "What to do" }));
    fireEvent.click(await screen.findByRole("option", { name: "Save Draft: prepare cards" }));
    expect(saved).toHaveBeenLastCalledWith(expect.objectContaining({ base_ids: ["u1"] }));
  });

  it("says where to allow a base when there is none", async () => {
    setUpStep({ action: "publish", base_ids: [] }, [reads]);
    await waitFor(() => expect(screen.getByText("No knowledge base can be updated by workflows")).toBeInTheDocument());
    expect(screen.getByRole("link", { name: "Company knowledge" })).toHaveAttribute("href", "/knowledge");
  });

  it("says who sees the runs that use a closed base, and where its cards go", async () => {
    const step = (step_id: string, step_kind: string, more: object = {}) => ({ step_id, step_kind, display_name: step_id, ...more });
    setUpStep({ action: "get", base_ids: ["c1"], card_key: "state.inputs.sku", result_target: "state.card" }, [reads, closed], {
      workflowStepRows: [
        step("Write the offer", "agent", { input_mapping_jsonb: { cost: "state.cost" } }),
        step("Remember the cost", "set_variable", { override: { set_variable: { assignments: { "state.cost": { source: "state.card.card.fields.cost" } } } } }),
        step("Tell the shop", "http_request", { override: { http_request: { body: "{{ state.cardinal }}" } } }),
      ],
      workflowInterfaceOutputsDraft: [{ name: "price" }, { name: "cost" }],
    });
    await waitFor(() => expect(screen.getByText("Only administrators see these runs in full")).toBeInTheDocument());
    expect(screen.getByText("These steps receive what this step reads: Write the offer.")).toBeInTheDocument();
    expect(screen.getByText(/^Everybody who sees the run can read cost\./)).toBeInTheDocument();
  });

  it("says nothing of the kind about a base of all employees", async () => {
    setUpStep({ action: "get", base_ids: ["r1"], result_target: "state.card" }, [reads, closed], { workflowInterfaceOutputsDraft: [{ name: "card" }] });
    await waitFor(() => expect(screen.getByRole("combobox", { name: "Knowledge base" })).toHaveTextContent("Read me"));
    expect(screen.queryByText("Only administrators see these runs in full")).not.toBeInTheDocument();
    expect(screen.queryByText("An output shows the card as it is")).not.toBeInTheDocument();
  });
});

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { base, basesView, card, content, history, open, revision, sent, serve } from "@/test/knowledge-base";

vi.mock("@/lib/http/client", () => ({ fetchJson: vi.fn() }));
beforeEach(() => {
  vi.clearAllMocks();
  globalThis.localStorage.clear();
});

const NOTE = "The cards come from another system, and only workflows change them";
const fixed = { ...base, workflow_update: true, workflow_only: true, filled_at: "2026-12-29T09:00:00Z" };
const listed = { ...card, summary: "", relations: undefined };
const page = (value: object) => ({
  "GET ": basesView(true, [value]),
  "GET /b1": value,
  "GET /b1/cards?sort=title&limit=50": { cards: [listed], total: 1, next_cursor: null },
  "GET /b1/drafts": { drafts: [] },
  "GET /relation-kinds": { kinds: [], types: [] },
});
const crm = { workflow_id: "crm", name: "Suppliers from the CRM", reads: false, updates: true };

async function openDialog(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole("button", { name: /actions/i }));
  await user.click(await screen.findByRole("menuitem", { name: "Use in workflows" }));
  return screen.findByRole("dialog", { name: "Use in workflows" });
}

describe("a base that only workflows change", () => {
  it("is switched on beside the update, after saying what comes back", async () => {
    const access = { read: false, update: false, only: false, workflows: [crm], cards_of_people: { corrected: 3, withdrawn: 1, own: 2 } };
    serve({ ...page(base), "GET /b1/workflow-access": access, "PUT /b1/workflow-access": access });
    const user = userEvent.setup();
    open("/knowledge/b1", "admin");
    const dialog = await openDialog(user);
    expect(within(dialog).queryByRole("checkbox", { name: /Only workflows change/ })).not.toBeInTheDocument();
    await user.click(within(dialog).getByText("Workflows can update it"));
    await user.click(within(dialog).getByText("Only workflows change its cards"));
    await waitFor(() => expect(within(dialog).getByText(/Cards last changed by people: 3\. Cards unpublished by people: 1\./)).toBeInTheDocument());
    expect(within(dialog).getByText("Cards that no workflow fills: 2")).toBeInTheDocument();
    expect(within(dialog).queryByText("No workflow updates this knowledge base yet")).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(sent("PUT", "/b1/workflow-access")).toEqual([{ read: false, update: true, only: true }]));
  });

  it("opens to people again together with the update", async () => {
    const access = { read: false, update: true, only: true, workflows: [], cards_of_people: { corrected: 0, withdrawn: 0, own: 0 } };
    serve({ ...page(fixed), "GET /b1/workflow-access": access, "PUT /b1/workflow-access": access });
    const user = userEvent.setup();
    open("/knowledge/b1", "admin");
    const dialog = await openDialog(user);
    await user.click(within(dialog).getByText("Workflows can update it"));
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(sent("PUT", "/b1/workflow-access")).toEqual([{ read: false, update: false, only: false }]));
  });

  it("offers no writing on its page and says where the data is corrected", async () => {
    serve(page(fixed));
    open("/knowledge/b1", "admin");
    await waitFor(() => expect(screen.getByText(NOTE)).toBeInTheDocument());
    expect(screen.getByText(/Last checked by a workflow: /)).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "New card" })).not.toBeInTheDocument();
    // The structure stays with the administrator.
    expect(screen.getByRole("link", { name: "Entity types" })).toBeInTheDocument();
  });

  it("shows a card without Edit and Unpublish, but it can be erased", async () => {
    serve({ "GET /b1": fixed, "GET /b1/cards/c1": { ...card, updated_by: { workflow_id: "crm", name: crm.name } }, "GET /b1/cards/c1/files": { files: [] } });
    const user = userEvent.setup();
    open("/knowledge/b1/cards/c1", "admin");
    await waitFor(() => expect(screen.getByText("The workflow “Suppliers from the CRM” keeps this card up to date from another system")).toBeInTheDocument());
    expect(screen.queryByRole("link", { name: "Edit" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Report an error" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Actions for this card" }));
    expect(screen.queryByRole("menuitem", { name: "Unpublish" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("menuitem", { name: "Delete" }));
    await waitFor(() => expect(screen.getByText(/^Delete it in the system it comes from as well\./)).toBeInTheDocument());
  });

  it("does not open the editor from an old link", async () => {
    serve({ "GET ": basesView(true, [fixed]), "GET /b1": fixed, "GET /b1/cards/c1/revisions": history(revision(2, true)) });
    open("/knowledge/b1/cards/c1/edit", "admin");
    await waitFor(() => expect(screen.getByText(/^Only workflows change the cards of this knowledge base\./)).toBeInTheDocument());
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
  });

  it("keeps old versions readable, without publishing one again", async () => {
    serve({ "GET /b1": fixed, "GET /b1/cards/c1/revisions": history(revision(2, true), revision(1, false)) });
    const user = userEvent.setup();
    open("/knowledge/b1/cards/c1/history", "admin");
    await user.click(await screen.findByRole("button", { name: /Version 1/ }));
    expect(screen.queryByRole("button", { name: "Publish this version again" })).not.toBeInTheDocument();
  });
});

describe("a draft in a base that only workflows change", () => {
  const drafted = {
    card_id: "c1", card_key: "stay", base_revision: 2, published_revision: 2, conflict: false, change: "changed", errors: [],
    content: { ...content, description: "The fee is 20 EUR per night." }, published: content,
  };
  const draft = {
    id: "d1", base_id: "b1", base_name: "Services", status: "submitted", revision: 1, author: "workflow:crm", arrived_via: "workflow", comment: "",
    updated_at: "2026-12-29T09:00:00Z", can_publish: true, card_count: 1, counts: { new: 0, changed: 1, unchanged: 0 }, attention: 0,
    cards: [drafted], next_after: null, batch: null, proposals: { relation_kinds: [], types: [] }, gone: [], held: false,
  };
  const pages = (value: object) => ({ "GET ": basesView(true, [fixed]), "GET /b1": fixed, "GET /b1/drafts/d1": value });

  it("of the workflow is looked at and published as it is", async () => {
    serve({ ...pages(draft), "POST /b1/drafts/d1/publish": {} });
    const user = userEvent.setup();
    open("/knowledge/b1/drafts/d1", "admin");
    await user.click(await screen.findByRole("button", { name: "Stay with a dog" }));
    expect(screen.getByText("The fee is 20 EUR per night.")).toBeInTheDocument();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Back to all cards of the draft" }));
    expect(screen.queryByRole("button", { name: /^Remove / })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Publish" }));
    await waitFor(() => expect(sent("POST", "/b1/drafts/d1/publish")).toHaveLength(1));
  });

  it("of a person can only be discarded", async () => {
    serve(pages({ ...draft, arrived_via: "interface", author: "rasa" }));
    open("/knowledge/b1/drafts/d1", "admin");
    await waitFor(() => expect(screen.getByText(/this draft can only be discarded$/)).toBeInTheDocument());
    expect(screen.getByRole("button", { name: "Discard draft" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Publish" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Return" })).not.toBeInTheDocument();
  });
});

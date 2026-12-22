import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchJson } from "@/lib/http/client";
import { HttpError } from "@/lib/http/errors";
import { changedLines } from "@/pages/knowledge-base/changed-lines";
import { base, basesView, card, content, history, open, revision, sent, serve } from "@/test/knowledge-base";

vi.mock("@/lib/http/client", async (original) => ({ ...(await original<object>()), fetchJson: vi.fn() }));

beforeEach(() => {
  vi.mocked(fetchJson).mockReset();
});

describe("company knowledge", () => {
  it("shows a reader the bases and the search, and nothing to administer", async () => {
    const user = userEvent.setup();
    serve({
      "GET ": basesView(false),
      "POST /search": { status: "found", warnings: [], results: [{ card_id: "c1", base_id: "b1", base_name: "Services", title: "Stay with a dog", path: "/knowledge/b1/cards/c1", notices: ["review_overdue"], columns: [], passage: { heading: "", text: "The fee is 15 EUR per night." } }] },
    });
    open("/knowledge", "viewer");
    await waitFor(() => expect(screen.getByRole("link", { name: "Services" })).toHaveAttribute("href", "/knowledge/b1"));
    expect(screen.queryByRole("button", { name: "New knowledge base" })).not.toBeInTheDocument();
    expect(screen.queryByText("Search by meaning is off")).not.toBeInTheDocument();
    // Typing asks nothing: every question without an answer is kept for the administrator.
    await user.type(screen.getByRole("searchbox", { name: "Ask the knowledge base" }), "dog fee");
    expect(sent("POST", "/search")).toHaveLength(0);
    await user.keyboard("{Enter}");
    const results = await screen.findByRole("list", { name: "Search results" });
    expect(within(results).getByText("The fee is 15 EUR per night.")).toBeInTheDocument();
    expect(within(results).getByText("Due for review")).toBeInTheDocument();
    expect(sent("POST", "/search")).toEqual([{ query: "dog fee", base_ids: [], entity_type: "", category: "", tags: [], fields: {} }]);
  });

  it("says when the provider fails and still shows what the words found", async () => {
    const user = userEvent.setup();
    const view = basesView(true);
    serve({
      "GET ": { ...view, search: { ...view.search, state: "unavailable", waiting: 2 } },
      "GET /review": { drafts: [], reports: [] },
      "GET /unanswered": { questions: [] },
      "POST /search": { status: "found", warnings: [{ code: "semantic_unavailable", message: "" }], results: [{ card_id: "c1", base_id: "b1", base_name: "Services", title: "Stay with a dog", path: "/knowledge/b1/cards/c1", notices: [], columns: [], passage: { heading: "", text: "15 EUR" } }] },
    });
    open("/knowledge", "admin");
    await waitFor(() => expect(screen.getByRole("link", { name: "Open Chat Models" })).toHaveAttribute("href", "/settings/providers"));
    await user.type(screen.getByRole("searchbox", { name: "Ask the knowledge base" }), "dog{Enter}");
    await waitFor(() => expect(screen.getByText(/An administrator can check the provider and its key/)).toBeInTheDocument());
    expect(screen.getByText("15 EUR")).toBeInTheDocument();
  });

  it("turns an unanswered question into a card and takes it off the list", async () => {
    const user = userEvent.setup();
    serve({
      "GET ": basesView(true),
      "GET /review": { drafts: [], reports: [] },
      "GET /unanswered": { questions: [{ id: "q1", question: "Is there parking?", times: 3, last_asked_at: "2026-12-22T09:00:00Z" }] },
      "GET /b1": base,
      "POST /b1/publish": { cards: [{ card_id: "c9", revision: 1, change: "new" }] },
      "DELETE /unanswered/q1": {},
      "GET /b1/cards/c9": { ...card, card_id: "c9", title: "Parking" },
    });
    const router = open("/knowledge", "admin");
    await user.click(await screen.findByRole("button", { name: "Create card" }));
    await waitFor(() => expect(screen.getByText("Answers the question: Is there parking?")).toBeInTheDocument());
    // What a person asked never becomes part of an address.
    expect(router.state.location.search).toBe("");
    await user.type(screen.getByLabelText("Title"), "Parking");
    await user.type(screen.getByLabelText("Text"), "Free for guests.");
    await user.click(screen.getByRole("button", { name: "Publish" }));
    await waitFor(() => expect(screen.getByRole("heading", { name: "Parking" })).toBeInTheDocument());
    expect(sent("POST", "/b1/publish")[0].cards[0]).toMatchObject({ title: "Parking", description: "Free for guests." });
    expect(sent("DELETE", "/unanswered/q1")).toHaveLength(1);
  });

  it("shows the most frequent questions first and the rest on request", async () => {
    const user = userEvent.setup();
    const questions = Array.from({ length: 7 }, (_, index) => ({ id: `q${index}`, question: `Question ${index}`, times: 9 - index, last_asked_at: "2026-12-22T09:00:00Z" }));
    serve({ "GET ": basesView(true), "GET /review": { drafts: [], reports: [] }, "GET /unanswered": { questions } });
    open("/knowledge", "admin");
    await waitFor(() => expect(screen.getByText("Question 4")).toBeInTheDocument());
    expect(screen.queryByText("Question 5")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Show all" }));
    expect(screen.getByText("Question 6")).toBeInTheDocument();
  });

  it("lets an operator only send a card for review", async () => {
    const user = userEvent.setup();
    serve({
      "GET /b1": base,
      "GET /b1/drafts": { drafts: [] },
      "POST /b1/drafts": { draft_id: "d1", revision: 1, status: "open", cards: [{ card_id: "c9" }] },
      "POST /b1/drafts/d1/submit": {},
      "GET /b1/cards": { total: 0, cards: [], next_cursor: null },
    });
    const router = open("/knowledge/b1/cards/new", "operator");
    await user.type(await screen.findByLabelText("Title"), "Parking");
    expect(screen.queryByRole("button", { name: "Publish" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save draft" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Send for review" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/knowledge/b1"));
    expect(sent("POST", "/b1/drafts/d1/submit")).toEqual([{ expected_revision: 1 }]);
  });

  it("sends the same draft again after sending it failed", async () => {
    const user = userEvent.setup();
    let failed = false;
    serve({
      "GET /b1": base,
      "GET /b1/drafts": { drafts: [] },
      "POST /b1/drafts": (body: { expected_revision: number | null }) => ({ draft_id: "d1", revision: (body.expected_revision ?? 0) + 1, status: "open", cards: [{ card_id: "c9" }] }),
      "POST /b1/drafts/d1/submit": () => {
        if (failed) return {};
        failed = true;
        throw new HttpError({ status: 503, url: "", payload: {} });
      },
      "GET /b1/cards": { total: 0, cards: [], next_cursor: null },
    });
    const router = open("/knowledge/b1/cards/new", "operator");
    await user.type(await screen.findByLabelText("Title"), "Parking");
    await user.click(screen.getByRole("button", { name: "Send for review" }));
    await waitFor(() => expect(sent("POST", "/b1/drafts/d1/submit")).toHaveLength(1));
    await waitFor(() => expect(screen.getByRole("button", { name: "Send for review" })).toBeEnabled());
    await user.click(screen.getByRole("button", { name: "Send for review" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/knowledge/b1"));
    expect(sent("POST", "/b1/drafts").map((body) => body.draft_id)).toEqual([null, "d1"]);
    const [first, second] = sent("POST", "/b1/drafts").map((body) => body.cards[0].card_key);
    expect(first).toMatch(/^card-[0-9a-f]{12}$/);
    expect(second).toBe(first);
  });

  it("asks before unsaved text is lost", async () => {
    const user = userEvent.setup();
    serve({ "GET /b1": base, "GET ": basesView(true) });
    const router = open("/knowledge/b1/cards/new", "admin");
    await user.type(await screen.findByLabelText("Title"), "Parking");
    void router.navigate("/knowledge");
    await waitFor(() => expect(screen.getByText("Leave without saving?")).toBeInTheDocument());
    await user.click(screen.getByRole("button", { name: "Stay" }));
    expect(screen.getByLabelText("Title")).toHaveValue("Parking");
  });

  it("shows what differs after a conflict and publishes over the version the person has seen", async () => {
    const user = userEvent.setup();
    let published = history(revision(2, true));
    serve({
      "GET /b1": base,
      "GET ": basesView(true),
      "GET /b1/cards/c1/revisions": () => published,
      "POST /b1/publish": (body: { cards: { base_revision: number }[] }) => {
        if (body.cards[0].base_revision === 3) return { cards: [{ card_id: "c1", revision: 4, change: "changed" }] };
        published = history(revision(3, true, "Dogs are welcome.\nThe fee is 20 EUR per night."), revision(2, false));
        throw new HttpError({ status: 409, url: "", payload: { code: "knowledge_card_conflict" } });
      },
      "GET /b1/cards/c1": card,
    });
    const router = open("/knowledge/b1/cards/c1/edit", "admin");
    await user.type(await screen.findByLabelText("Text"), "\nMaximum two dogs.");
    await user.click(screen.getByRole("button", { name: "Publish" }));
    await waitFor(() => expect(screen.getByText("This card was published again after you started")).toBeInTheDocument());
    const differences = screen.getByLabelText("Differences");
    expect(within(differences).getByText("The fee is 20 EUR per night.")).toBeInTheDocument();
    // The author's text stays in the form.
    expect(screen.getByLabelText("Text")).toHaveValue(`${content.description}\nMaximum two dogs.`);
    await user.click(screen.getByRole("button", { name: "Publish" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/knowledge/b1/cards/c1"));
    expect(sent("POST", "/b1/publish").map((body) => body.cards[0].base_revision)).toEqual([2, 3]);
  });

  it("says in the editor that a workflow may replace the correction", async () => {
    const updated_by = { workflow_id: "nightly", name: "Nightly hotels" };
    serve({ "GET /b1": base, "GET ": basesView(true), "GET /b1/cards/c1/revisions": { ...history(revision(2, true)), updated_by }, "GET /b1/cards/c1": { ...card, updated_by } });
    open("/knowledge/b1/cards/c1/edit", "admin");
    await waitFor(() => expect(screen.getByText(/The workflow “Nightly hotels” keeps this card up to date/)).toBeInTheDocument());
  });

  it("does not silently replace the version an answer was based on", async () => {
    serve({ "GET /b1/cards/c1?revision=1": { ...card, status: "replaced", revision: 1 } });
    open("/knowledge/b1/cards/c1?revision=1", "viewer");
    await waitFor(() => expect(screen.getByText("This version of the card was replaced")).toBeInTheDocument());
    expect(screen.queryByText(/15 EUR/)).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open the current version" })).toHaveAttribute("href", "/knowledge/b1/cards/c1");
  });

  it("lets a reader report an error, and only an administrator withdraw the card", async () => {
    const user = userEvent.setup();
    serve({ "GET /b1/cards/c1": card, "POST /b1/cards/c1/report": {} });
    open("/knowledge/b1/cards/c1", "viewer");
    await waitFor(() => expect(screen.getByRole("link", { name: "No animals" })).toHaveAttribute("href", "/knowledge/b1/cards/c2"));
    expect(screen.queryByRole("link", { name: "Edit" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Actions for this card" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Report an error" }));
    await user.type(screen.getByLabelText("What is wrong"), "The fee is 20 EUR now.");
    await user.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(screen.getByText("Thank you. An administrator will see your message.")).toBeInTheDocument());
    expect(sent("POST", "/b1/cards/c1/report")).toEqual([{ message: "The fee is 20 EUR now." }]);
  });

  it("publishes a draft of several cards as a whole", async () => {
    const user = userEvent.setup();
    const row = (id: string, title: string) => ({ card_id: id, card_key: id, owner_user_id: null, base_revision: 0, published_revision: 0, conflict: false, change: "new", content: { ...content, title }, published: null, errors: [] });
    serve({
      "GET ": basesView(true),
      "GET /b1": base,
      "GET /b1/drafts/d1": { id: "d1", base_id: "b1", base_name: "Services", status: "submitted", revision: 3, author: "jonas", arrived_via: "mcp", comment: "", updated_at: "2026-12-22T09:00:00Z", can_publish: true, card_count: 2, batch: null, next_after: null, proposals: { relation_kinds: [], types: [] }, cards: [row("c1", "Parking"), row("c2", "Breakfast")] },
      "GET /b1/drafts": { drafts: [] },
      "GET /b1/cards": { total: 0, cards: [], next_cursor: null },
      "GET /b1/cards?withdrawn=true": { cards: [] },
      "POST /b1/drafts/d1/publish": { cards: [] },
    });
    const router = open("/knowledge/b1/drafts/d1", "admin");
    const table = await screen.findByRole("table", { name: "Cards" });
    expect(within(table).getByRole("button", { name: "Breakfast" })).toBeInTheDocument();
    expect(screen.getByText(/Prepared by an assistant for jonas/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Return" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Publish 2 cards" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/knowledge/b1"));
    expect(sent("POST", "/b1/drafts/d1/publish")).toEqual([{ expected_revision: 3 }]);
  });

  it("says which cards a draft unpublishes, and leaves the decision to an administrator", async () => {
    const user = userEvent.setup();
    serve({
      "GET ": basesView(true),
      "GET /b1": base,
      "GET /b1/drafts/d1": { id: "d1", base_id: "b1", base_name: "Services", status: "submitted", revision: 4, author: "workflow:nightly", arrived_via: "workflow", comment: "", updated_at: "2026-12-22T09:00:00Z", can_publish: true, proposals: { relation_kinds: [], types: [] }, card_count: 0, counts: { new: 0, changed: 0, unchanged: 0 }, next_after: null, batch: null, cards: [], gone: [{ card_id: "c1", title: "Parking" }], held: true },
      "GET /b1/drafts": { drafts: [] },
      "GET /b1/cards": { total: 0, cards: [], next_cursor: null },
      "GET /b1/cards?withdrawn=true": { cards: [] },
      "POST /b1/drafts/d1/publish": { cards: [] },
    });
    open("/knowledge/b1/drafts/d1", "admin");
    await waitFor(() => expect(screen.getByText(/unpublishes 1 cards/)).toBeInTheDocument());
    expect(screen.getByText(/nothing was published without you/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Parking", hidden: true })).toBeInTheDocument();
    // There is no person to return it to.
    expect(screen.queryByRole("button", { name: "Return" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Publish" }));
    await waitFor(() => expect(sent("POST", "/b1/drafts/d1/publish")).toEqual([{ expected_revision: 4 }]));
  });

  it("shows the values of a draft of one type, so that they are checked in the list", async () => {
    const field = (key: string, label: string, kind: string, column = true) => ({ key, label, kind, column, required: false, options: [], fields: [], form_kind: "text", widget: "text", filter_type: "", filter: false, sort: false });
    const tool = { id: "t1", name: "Tool", revision: 1, card_count: 0, list: { columns: [], filters: [], sort: "", chosen: false }, fields: [field("price", "Price per day", "number"), field("group", "Group", "text"), field("notes", "Notes", "long_text", false), field("stock", "In stock", "number")] };
    const row = (id: string, key: string, title: string, fields: object) => ({ card_id: id, card_key: key, owner_user_id: null, base_revision: 0, published_revision: 0, conflict: false, change: "new", content: { ...content, title, entity_type: "Tool", fields }, published: null, errors: [] });
    serve({
      "GET ": basesView(true),
      "GET /b1": { ...base, types: [tool] },
      "GET /b1/drafts/d1": { id: "d1", base_id: "b1", base_name: "Services", status: "open", revision: 1, author: "jonas", arrived_via: "mcp", comment: "", updated_at: "2026-12-22T09:00:00Z", can_publish: true, card_count: 2, batch: null, next_after: null, proposals: { relation_kinds: [], types: [] }, cards: [row("c1", "00071", "Core drill", { price: 9.5, notes: "Heavy" }), row("c2", "card-68aaf9840ee2", "Belt sander", { price: 4.95, group: "Wood" })] },
    });
    open("/knowledge/b1/drafts/d1", "admin");
    const table = await screen.findByRole("table", { name: "Cards" });
    expect(within(table).getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual(expect.arrayContaining(["Price per day", "Group"]));
    expect(within(table).queryByText("Notes")).not.toBeInTheDocument();
    expect(within(table).queryByText("In stock")).not.toBeInTheDocument();
    expect(within(table).getByText("9.5")).toBeInTheDocument();
    expect(within(table).getByText("4.95")).toBeInTheDocument();
    expect(within(table).getByText("00071")).toBeInTheDocument();
    expect(within(table).queryByText("card-68aaf9840ee2")).not.toBeInTheDocument();
  });

  it("restores an old version from the history", async () => {
    const user = userEvent.setup();
    serve({
      "GET /b1": base,
      "GET /b1/cards/c1/revisions": history(revision(2, true), revision(1, false, "Dogs are not allowed.")),
      "POST /b1/cards/c1/restore": {},
      "GET /b1/cards/c1": card,
    });
    const router = open("/knowledge/b1/cards/c1/history", "admin");
    await user.click(await screen.findByRole("button", { name: /Version 1/ }));
    await user.click(screen.getByRole("button", { name: "Publish this version again" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/knowledge/b1/cards/c1"));
    expect(sent("POST", "/b1/cards/c1/restore")).toEqual([{ revision: 1 }]);
  });
});

describe("changedLines", () => {
  it("keeps the common lines and marks the rest", () => {
    expect(changedLines("a\nb\nc", "a\nx\nc\nd")).toEqual([
      { kind: "same", text: "a" },
      { kind: "del", text: "b" },
      { kind: "ins", text: "x" },
      { kind: "same", text: "c" },
      { kind: "ins", text: "d" },
    ]);
  });
});

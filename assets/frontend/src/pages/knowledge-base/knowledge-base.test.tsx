import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchJson } from "@/lib/http/client";
import { HttpError } from "@/lib/http/errors";
import { toContent, toFormValues } from "@/pages/knowledge-base/card-values";
import { changedLines } from "@/pages/knowledge-base/changed-lines";
import { base, basesView, card, content, history, open, revision, sent, serve } from "@/test/knowledge-base";

vi.mock("@/lib/http/client", async (original) => ({ ...(await original<object>()), fetchJson: vi.fn() }));

beforeEach(() => {
  vi.mocked(fetchJson).mockReset();
});

describe("company knowledge", () => {
  it("filters All bases by name alone without asking the semantic search", async () => {
    const user = userEvent.setup();
    serve({ "GET ": basesView(false, [{ ...base, description: "demo" }, { ...base, id: "b2", name: "Sales DEMO" }]) });
    open("/knowledge", "viewer");
    const search = await screen.findByRole("searchbox", { name: "Search by name" });
    expect(screen.getByRole("heading", { name: "Knowledge Base" })).toBeVisible();
    await user.type(search, " demo ");
    expect(screen.queryByText("Services")).not.toBeInTheDocument();
    expect(screen.getByText("Sales DEMO")).toBeVisible();
    await user.clear(search);
    expect(screen.getByText("Services")).toBeVisible();
    expect(sent("POST", "/search")).toHaveLength(0);
  });

  it("pages bases and returns to the first page for a name search", async () => {
    const user = userEvent.setup();
    serve({ "GET ": basesView(false, Array.from({ length: 21 }, (_, i) => ({ ...base, id: String(i), name: "Item " + i }))) });
    open("/knowledge", "viewer");
    await user.click(await screen.findByRole("button", { name: "Next page" }));
    expect(screen.getByText("Item 20")).toBeVisible();
    await user.type(screen.getByRole("searchbox", { name: "Search by name" }), "Item 0");
    expect(screen.getByText("Item 0")).toBeVisible();
    expect(screen.getByRole("button", { name: "Previous page" })).toBeDisabled();
  });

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
    await user.click(await screen.findByRole("button", { name: "Ask the knowledge base" }));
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
    await user.click(await screen.findByRole("button", { name: "Ask the knowledge base" }));
    await user.type(screen.getByRole("searchbox", { name: "Ask the knowledge base" }), "dog{Enter}");
    await waitFor(() => expect(screen.getByText(/An administrator can check the provider and its key/)).toBeInTheDocument());
    expect(screen.getByText("15 EUR")).toBeInTheDocument();
  });

  it("turns an unanswered question into a card and takes it off the list", async () => {
    const user = userEvent.setup();
    serve({
      "GET ": basesView(true),
      "GET /review": { drafts: [], reports: [] },
      "GET /unanswered?page=1&per_page=20": { total: 1, questions: [{ id: "q1", question: "Is there parking?", times: 3, last_asked_at: "2026-12-22T09:00:00Z" }] },
      "GET /b1": base,
      "POST /b1/publish": { cards: [{ card_id: "c9", revision: 1, change: "new" }] },
      "DELETE /unanswered/q1": {},
      "GET /b1/cards/c9": { ...card, card_id: "c9", title: "Parking" },
    });
    const router = open("/knowledge/unanswered", "admin");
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

  it("keeps the question on the list until the card that answers it is published", async () => {
    const user = userEvent.setup();
    const row = { card_id: "c9", card_key: "card-1", owner_user_id: null, base_revision: 0, published_revision: 0, conflict: false, change: "new", content: { ...content, title: "Parking" }, published: null, errors: [] };
    serve({
      "GET ": basesView(true),
      "GET /b1": base,
      "GET /b1/drafts": { drafts: [] },
      "POST /b1/drafts": { draft_id: "d1", revision: 1, status: "open", cards: [{ card_id: "c9" }] },
      "GET /b1/drafts/d1": { id: "d1", base_id: "b1", base_name: "Services", status: "open", revision: 1, author: "rasa", arrived_via: "web", comment: "", updated_at: "2026-12-22T09:00:00Z", can_publish: true, card_count: 1, batch: null, next_after: null, proposals: { relation_kinds: [], types: [] }, cards: [row] },
      "POST /b1/publish": { cards: [{ card_id: "c9", revision: 1, change: "new" }] },
      "DELETE /unanswered/q1": {},
      "GET /b1/cards/c9": { ...card, card_id: "c9", title: "Parking" },
    });
    const router = open("/knowledge/b1/cards/new", "admin", { question: { id: "q1", text: "Is there parking?" } });
    await user.type(await screen.findByLabelText("Title"), "Parking");
    await user.click(screen.getByRole("button", { name: "Save draft" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/knowledge/b1/drafts/d1"));
    expect(sent("DELETE", "/unanswered/q1")).toHaveLength(0);
    // The form the draft was made in has a button of the same name.
    await screen.findByText("Draft by rasa");
    await user.click(screen.getByRole("button", { name: "Publish" }));
    await waitFor(() => expect(sent("DELETE", "/unanswered/q1")).toHaveLength(1));
  });

  it("says how many cards the chosen drafts unpublish before it publishes them", async () => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    const waiting = (id: string, first_title: string, card_count: number, gone_count: number) => ({ id, base_id: "b1", base_name: "Services", status: "submitted", revision: 2, author: "jonas", arrived_via: "workflow", comment: "", updated_at: "2026-12-22T09:00:00Z", card_count, first_title, gone_count });
    serve({
      "GET ": basesView(true),
      "GET /review": { drafts: [waiting("d1", "Parking", 2, 40), waiting("d2", "Breakfast", 1, 0)], reports: [] },
      "GET /unanswered": { questions: [] },
    });
    open("/knowledge/review", "admin");
    await waitFor(() => expect(screen.getByText("Unpublishes cards: 40")).toBeInTheDocument());
    expect(screen.queryByText("Unpublishes cards: 0")).not.toBeInTheDocument();
    await user.click(screen.getByRole("checkbox", { name: "Select Parking and 1 more" }));
    await user.click(screen.getByRole("checkbox", { name: "Select Breakfast" }));
    await user.click(screen.getByRole("button", { name: /^Publish selected/ }));
    const question = await screen.findByRole("alertdialog");
    expect(within(question).getByText("Cards that this unpublishes: 40")).toBeInTheDocument();
  });

  it("shows every report that Resolved closes in one row, and says when closing failed", async () => {
    const user = userEvent.setup();
    const report = (id: string, message: string, reported_by: string) => ({ id, base_id: "b1", base_name: "Services", card_id: "c1", title: "Stay with a dog", message, reported_by, created_at: "2026-12-22T09:00:00Z" });
    serve({
      "GET ": basesView(true),
      "GET /review": { drafts: [], reports: [report("r1", "The fee is 20 EUR.", "Jonas"), report("r2", "Cats too?", "Ona")] },
      "GET /unanswered": { questions: [] },
      "DELETE /b1/cards/c1/report?report=r1&report=r2": () => {
        throw new HttpError({ status: 403, url: "", payload: { code: "knowledge_permission_missing" } });
      },
    });
    open("/knowledge/review", "admin");
    const row = await screen.findByRole("row", { name: /The fee is 20 EUR\./ });
    expect(within(row).getByText("Cats too?")).toBeInTheDocument();
    expect(within(row).getByText("Jonas, Ona")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Resolved" }));
    await waitFor(() => expect(screen.getByText("Your role does not allow this.")).toBeInTheDocument());
  });

  it("asks before a base opens to more people, and names the documents that open with it", async () => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    const closed = { ...base, audience: "administrators" };
    const document = (name: string, admins_only: boolean) => ({ file_id: name, name, admins_only, latest_version: 1, can_open: true, card_count: 0, older_card_count: 0, versions: [] });
    serve({
      "GET ": basesView(true, [closed]),
      "GET /b1": closed,
      "GET /b1/drafts": { drafts: [] },
      "GET /b1/cards?sort=title&limit=50": { cards: [{ ...card, summary: "", relations: undefined }], total: 1, next_cursor: null },
      "GET /relation-kinds": { kinds: [], types: [] },
      "GET /b1/files": { files: [document("price-list.pdf", false), document("margins.xlsx", true)], unused_days: 30, can_add_version: true },
      "PATCH /b1": closed,
    });
    open("/knowledge/b1", "admin");
    await user.click(await screen.findByRole("button", { name: "Actions for Services" }));
    await user.click(screen.getByRole("menuitem", { name: "Knowledge base settings" }));
    const settings = await screen.findByRole("dialog", { name: "Knowledge base settings" });
    expect(within(settings).getByRole("spinbutton", { name: /Passage size/ })).toBeVisible();
    await user.click(within(settings).getByRole("radio", { name: "Operators and administrators" }));
    await user.click(within(settings).getByRole("button", { name: "Save" }));
    const question = await screen.findByRole("alertdialog", { name: "Open “Services” to operators?" });
    await waitFor(() => expect(within(question).getByText("Documents that open too: 1")).toBeInTheDocument());
    expect(within(question).getByText("price-list.pdf")).toBeInTheDocument();
    expect(within(question).queryByText("margins.xlsx")).not.toBeInTheDocument();
    expect(sent("PATCH", "/b1")).toHaveLength(0);
    await user.click(within(question).getByRole("button", { name: "Open to operators" }));
    await waitFor(() => expect(sent("PATCH", "/b1")).toEqual([expect.objectContaining({ audience: "operators" })]));
  });

  it("says that a deleted base goes to Trash, with everything in it", async () => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    serve({
      "GET ": basesView(true),
      "DELETE /b1": { status: "trashed" },
      "GET /b1": base,
      "GET /b1/drafts": { drafts: [] },
      "GET /b1/cards?sort=title&limit=50": { cards: [{ ...card, summary: "", relations: undefined }], total: 1, next_cursor: null },
      "GET /relation-kinds": { kinds: [], types: [] },
    });
    open("/knowledge/b1", "admin");
    await user.click(await screen.findByRole("button", { name: "Actions for Services" }));
    await user.click(screen.getByRole("menuitem", { name: "Delete" }));
    const question = await screen.findByRole("alertdialog", { name: "Delete “Services”?" });
    expect(within(question).getByText(/^It goes to Trash with everything in it \(published cards: \d+\)/)).toBeInTheDocument();
    expect(within(question).getByText(/^An administrator can restore it from Trash as it was/)).toBeInTheDocument();
    expect(within(question).queryByText("This cannot be undone.")).not.toBeInTheDocument();
    await user.click(within(question).getByRole("button", { name: "Move to Trash" }));
    await waitFor(() => expect(sent("DELETE", "/b1")).toHaveLength(1));
  });

  it("says why the settings of a base do not open", async () => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    serve({
      "GET ": () => {
        throw new HttpError({ status: 403, url: "", payload: { code: "knowledge_permission_missing" } });
      },
      "GET /b1": base,
      "GET /b1/drafts": { drafts: [] },
      "GET /b1/cards?sort=title&limit=50": { cards: [{ ...card, summary: "", relations: undefined }], total: 1, next_cursor: null },
      "GET /relation-kinds": { kinds: [], types: [] },
    });
    open("/knowledge/b1", "admin");
    await user.click(await screen.findByRole("button", { name: "Actions for Services" }));
    await user.click(screen.getByRole("menuitem", { name: "Knowledge base settings" }));
    const dialog = await screen.findByRole("dialog", { name: "Knowledge base settings" });
    await waitFor(() => expect(within(dialog).getByText("Your role does not allow this.")).toBeInTheDocument());
  });

  it("links a card to its workflows only for people who can open them", async () => {
    const used = { ...card, updated_by: { workflow_id: "nightly", name: "Nightly update" }, workflows: [{ workflow_id: "answers", name: "Answer guests" }] };
    serve({ "GET /b1/cards/c1": used, "GET /b1": base });
    open("/knowledge/b1/cards/c1", "operator");
    await waitFor(() => expect(screen.getByText(/Answer guests/)).toBeInTheDocument());
    expect(screen.queryByRole("link", { name: /Answer guests|Nightly update/ })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open the knowledge base" })).toHaveAttribute("href", "/knowledge/b1");
  });

  it("pages questions on the server, resets selection and dismisses only confirmed IDs", async () => {
    const user = userEvent.setup();
    const question = (id: string) => ({ id, question: "Question " + id, times: 1, last_asked_at: "2026-12-22T09:00:00Z" });
    serve({ "GET ": basesView(true),
      "GET /unanswered?page=1&per_page=20": { total: 1000, questions: [question("1")] },
      "GET /unanswered?page=2&per_page=20": { total: 1000, questions: [question("21")] },
      "GET /unanswered?page=1&per_page=20&search=999": { total: 2, questions: [question("999"), question("999a")] },
      "POST /unanswered/dismiss": { dismissed: 2 },
    });
    open("/knowledge/unanswered", "admin");
    (await screen.findByRole("checkbox", { name: "Select Question 1" })).focus();
    await user.keyboard(" ");
    expect(screen.getByRole("button", { name: "Dismiss selected" })).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Next page" }));
    await screen.findByText("Question 21");
    expect(screen.queryByRole("button", { name: "Dismiss selected" })).not.toBeInTheDocument();
    await user.type(screen.getByRole("searchbox", { name: "Search questions" }), "999");
    await screen.findByText("Question 999");
    screen.getByRole("checkbox", { name: "Select visible rows" }).focus();
    await user.keyboard(" ");
    await user.click(screen.getByRole("button", { name: "Dismiss selected" }));
    const dialog = await screen.findByRole("alertdialog", { name: "Dismiss selected questions (2)?" });
    expect(sent("POST", "/unanswered/dismiss")).toEqual([]);
    await user.click(within(dialog).getByRole("button", { name: "Dismiss selected" }));
    await waitFor(() => expect(sent("POST", "/unanswered/dismiss")).toEqual([{ ids: ["999", "999a"] }]));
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
    const leave = () => act(async () => {
      await router.navigate("/knowledge");
    });
    await leave();
    const question = await screen.findByRole("dialog", { name: "Leave without saving?" });
    await user.click(within(question).getByRole("button", { name: "Stay" }));
    await waitFor(() => expect(screen.queryByText("Leave without saving?")).not.toBeInTheDocument());
    expect(router.state.location.pathname).toBe("/knowledge/b1/cards/new");
    // Back in the field the person was writing in.
    expect(screen.getByLabelText("Title")).toHaveValue("Parking");
    await waitFor(() => expect(screen.getByLabelText("Title")).toHaveFocus());
    await leave();
    await user.click(await screen.findByRole("button", { name: "Leave and discard" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/knowledge"));
    await waitFor(() => expect(screen.getByRole("heading", { level: 1, name: "Knowledge Base" })).toBeInTheDocument());
    await waitFor(() => expect(screen.getByRole("link", { name: "Services" })).toBeInTheDocument());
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

  it.each([
    ["admin", "Drafts", ["Author", "jonas through an assistant", "Returned to the author"], []],
    ["operator", "Your drafts", [], ["Author"]],
  ] as const)("shows the unfinished drafts of a base to a person with the role %s", async (role, title, shown, hidden) => {
    const waiting = { id: "d1", base_id: "b1", base_name: "Services", status: "returned", revision: 1, author: "jonas", arrived_via: "mcp", comment: "", updated_at: "2026-12-22T09:00:00Z", card_count: 34, gone_count: 0, first_title: "Parking" };
    serve({ "GET ": basesView(role === "admin"), "GET /b1": { ...base, card_count: 0 }, "GET /b1/drafts": { drafts: [waiting] }, "GET /b1/cards?withdrawn=true": { cards: [] } });
    open("/knowledge/b1", role);
    const table = await screen.findByRole("table", { name: title });
    expect(within(table).getByRole("link", { name: "Parking" })).toHaveAttribute("href", "/knowledge/b1/drafts/d1");
    for (const text of shown) expect(within(table).getByText(text)).toBeVisible();
    for (const text of hidden) expect(within(table).queryByText(text)).not.toBeInTheDocument();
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

describe("tags with a comma", () => {
  it("stay whole when something else is edited", () => {
    const typed = { types: [] };
    const values = toFormValues({ ...content, tags: ["Vilnius, old town", "dogs"] }, typed);
    expect(toContent({ ...values, title: "New" }, typed).tags).toEqual(["Vilnius, old town", "dogs"]);
    expect(toContent({ ...values, tags: [...values.tags, "cats"] }, typed).tags).toEqual(["Vilnius, old town", "dogs", "cats"]);
    expect(toContent({ ...values, tags: ["dogs", "cats"] }, typed).tags).toEqual(["dogs", "cats"]);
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

describe("the list of cards", () => {
  const listed = (number: number) => ({ ...card, card_id: `c${number}`, title: `Room ${number}`, summary: "", relations: undefined });
  const list = (query: string, first: number, total = 45) => ({ [`GET /b1/cards?${query}`]: { cards: [listed(first)], total } });
  const page = { "GET /b1": { ...base, card_count: 45 }, "GET ": basesView(true), "GET /b1/drafts": { drafts: [] }, "GET /b1/cards?withdrawn=true": { cards: [] } };
  const shown = (number: number) => screen.findByRole("link", { name: `Room ${number}` });

  it("turns its pages, changes their size and starts again with a filter or another order", async () => {
    const user = userEvent.setup();
    serve({
      ...page,
      ...list("sort=title&limit=20&page=1", 1),
      ...list("sort=title&limit=20&page=2", 21),
      ...list("sort=title&limit=50&page=1", 50),
      ...list("sort=title&limit=5&page=1", 5),
      ...list("sort=title&limit=5&page=2", 6),
      ...list("sort=-title&limit=5&page=1", 45),
      ...list("sort=-title&limit=5&page=2", 40),
      ...list("text=x&sort=-title&limit=5&page=1", 7, 1),
    });
    const router = open("/knowledge/b1", "admin");
    await shown(1);
    expect(screen.queryByRole("button", { name: "Show more" })).not.toBeInTheDocument();
    expect(screen.getByText("1–20 of 45")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Next page" }));
    await shown(21);
    expect(screen.queryByRole("link", { name: "Room 1" })).not.toBeInTheDocument();
    expect(router.state.location.search).toBe("?page=2");
    const size = async (value: string) => {
      await user.click(screen.getByRole("combobox", { name: "Rows per page" }));
      await user.click(screen.getByRole("option", { name: value }));
    };
    await size("50");
    await shown(50);
    await size("5");
    await shown(5);
    await user.click(screen.getByRole("button", { name: "Next page" }));
    await shown(6);
    await user.click(screen.getByRole("button", { name: "Card" }));
    await shown(45);
    await user.click(screen.getByRole("button", { name: "Next page" }));
    await shown(40);
    await user.type(screen.getByRole("searchbox", { name: /^Filter cards/ }), "x");
    await shown(7);
    expect(router.state.location.search).toBe("?per_page=5");
  });

  it("opens on the page of its address", async () => {
    serve({ ...page, ...list("sort=title&limit=20&page=3", 41) });
    open("/knowledge/b1?page=3", "admin");
    await shown(41);
    expect(screen.getByText("41–45 of 45")).toBeInTheDocument();
  });

  it("goes to the last page when the asked one has no rows any more", async () => {
    serve({ ...page, "GET /b1/cards?sort=title&limit=20&page=9": { cards: [], total: 45 }, ...list("sort=title&limit=20&page=3", 41) });
    const router = open("/knowledge/b1?page=9", "admin");
    await shown(41);
    expect(router.state.location.search).toBe("?page=3");
  });
});

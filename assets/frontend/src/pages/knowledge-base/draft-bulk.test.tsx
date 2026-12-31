import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchJson } from "@/lib/http/client";
import { HttpError } from "@/lib/http/errors";
import { base, basesView, content, open, sent, serve } from "@/test/knowledge-base";

vi.mock("@/lib/http/client", async (original) => ({ ...(await original<object>()), fetchJson: vi.fn() }));

beforeEach(() => {
  vi.mocked(fetchJson).mockReset();
});

const refused = (status: number, code: string, more: object = {}) => new HttpError({ status, url: "", payload: { code, ...more } });
const setup = () => userEvent.setup({ pointerEventsCheck: 0 });
const row = (title: string) => ({ card_id: title, card_key: title, owner_user_id: null, base_revision: 0, published_revision: 0, conflict: false, change: "new", content: { ...content, title }, published: null, errors: [] });
const draft = (revision: number, titles: string[], more: object = {}) => ({
  id: "d1", base_id: "b1", base_name: "Services", status: "open", revision, author: "jonas", arrived_via: "mcp", comment: "", updated_at: "2026-12-22T09:00:00Z",
  can_publish: true, can_publish_part: true, can_remove_cards: true, card_count: titles.length, batch: null, next_after: null,
  proposals: { relation_kinds: [], types: [] }, counts: { new: titles.length, changed: 0, unchanged: 0 }, cards: titles.map(row), ...more,
});
const page = { "GET ": basesView(true), "GET /b1": base, "GET /b1/drafts": { drafts: [] }, "GET /b1/cards": { total: 0, cards: [], next_cursor: null }, "GET /b1/cards?withdrawn=true": { cards: [] } };
const select = (name: string) => screen.findByRole("checkbox", { name: `Select ${name}` });
const bar = () => screen.getByRole("region", { name: "Bulk actions" });

describe("selected cards of a draft", () => {
  it("are published while the others stay on the page", async () => {
    const user = setup();
    let stored = draft(3, ["Parking", "Breakfast", "Pets"]);
    serve({ ...page, "GET /b1/drafts/d1": () => stored, "POST /b1/drafts/d1/publish": () => { stored = draft(4, ["Breakfast", "Pool"]); return { cards: [] }; } });
    const router = open("/knowledge/b1/drafts/d1", "admin");
    await user.click(await select("Parking"));
    await user.click(await select("Pets"));
    // A look at one card does not lose what was chosen.
    await user.click(screen.getByRole("button", { name: "Breakfast" }));
    await user.click(await screen.findByRole("button", { name: "Back to all cards of the draft" }));
    expect(within(bar()).getByText("2 selected")).toBeVisible();
    expect(screen.queryByRole("button", { name: /^Remove Parking/ })).not.toBeInTheDocument();
    await user.click(within(bar()).getByRole("button", { name: "Publish selected" }));
    const question = await screen.findByRole("alertdialog", { name: "Publish selected cards (2)?" });
    expect(within(question).getByText(/The other cards stay in the draft/)).toBeVisible();
    await user.click(within(question).getByRole("button", { name: "Publish" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(sent("POST", "/b1/drafts/d1/publish")).toEqual([{ expected_revision: 3, card_ids: ["Parking", "Pets"] }]);
    expect(screen.getByRole("button", { name: "Breakfast" })).toBeVisible();
    expect(screen.queryByRole("region", { name: "Bulk actions" })).not.toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/knowledge/b1/drafts/d1");
  });

  it("are removed after a question, and the page closes with the last one", async () => {
    const user = setup();
    serve({ ...page, "GET /b1/drafts/d1": draft(3, ["Parking", "Breakfast"]), "POST /b1/drafts/d1/remove-cards": { status: "discarded" } });
    const router = open("/knowledge/b1/drafts/d1", "operator");
    await user.click(await screen.findByRole("checkbox", { name: "Select visible rows" }));
    await user.click(within(bar()).getByRole("button", { name: "Remove from the draft" }));
    const question = await screen.findByRole("alertdialog", { name: "Remove selected cards from the draft (2)?" });
    expect(sent("POST", "/b1/drafts/d1/remove-cards")).toEqual([]);
    await user.click(within(question).getByRole("button", { name: "Remove from the draft" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/knowledge/b1"));
    expect(sent("POST", "/b1/drafts/d1/remove-cards")).toEqual([{ expected_revision: 3, card_ids: ["Parking", "Breakfast"] }]);
  });

  it("have to be chosen again in a version somebody changed meanwhile", async () => {
    const user = setup();
    let stored = draft(3, ["Parking", "Breakfast"]);
    serve({ ...page, "GET /b1/drafts/d1": () => stored, "POST /b1/drafts/d1/publish": () => { throw refused(409, "knowledge_draft_changed"); } });
    open("/knowledge/b1/drafts/d1", "admin");
    await user.click(await select("Parking"));
    await user.click(within(bar()).getByRole("button", { name: "Publish selected" }));
    const question = await screen.findByRole("alertdialog");
    stored = draft(4, ["Parking", "Breakfast", "Pets"]);
    await user.click(within(question).getByRole("button", { name: "Publish" }));
    await waitFor(() => expect(within(question).getByText(/Someone changed this draft after you looked at it/)).toBeVisible());
    await user.click(within(question).getByRole("button", { name: "Cancel" }));
    expect(await select("Pets")).not.toBeChecked();
    expect(await select("Parking")).not.toBeChecked();
  });

  it.each([
    ["one links to a card that would stay behind", { path: "cards[Parking].relations[0].card_id", code: "not_published" }, /these cards link to cards that are not published: Parking\./],
    ["the values of one name such a card", { path: "cards[Parking].standard.entities[0].entity", code: "not_found" }, /these cards link to cards that are not published: Parking\./],
    ["the main card of a system would stay behind", { path: "cards[Parking].standard.manifest", code: "required" }, /its main card, which says what was studied/],
    ["one is not complete", { path: "cards[Parking].title", code: "required" }, "Some of these cards are not complete, so none of them was published."],
  ])("say when %s", async (_name, problem, reason) => {
    const user = setup();
    serve({
      ...page,
      "GET /b1/drafts/d1": draft(3, ["Parking", "Breakfast"]),
      "POST /b1/drafts/d1/publish": () => { throw refused(422, "knowledge_card_incomplete", { errors: [{ ...problem, message: "" }] }); },
    });
    open("/knowledge/b1/drafts/d1", "admin");
    await user.click(await select("Parking"));
    await user.click(within(bar()).getByRole("button", { name: "Publish selected" }));
    const question = await screen.findByRole("alertdialog");
    await user.click(within(question).getByRole("button", { name: "Publish" }));
    await waitFor(() => expect(within(question).getByText(reason)).toBeVisible());
  });

  it("of an older file are published only by a person who was told so", async () => {
    const user = setup();
    const batch = { unchanged: 0, exported_on: "2026-12-01", problems: [], missing_count: 0, missing: [], older_cards: 1 };
    serve({ ...page, "GET /b1/drafts/d1": draft(3, ["Parking", "Breakfast"], { batch }), "POST /b1/drafts/d1/publish": { cards: [] } });
    open("/knowledge/b1/drafts/d1", "admin");
    await user.click(await select("Parking"));
    await user.click(within(bar()).getByRole("button", { name: "Publish selected" }));
    const question = await screen.findByRole("alertdialog");
    expect(within(question).getByText("Is the older file right?")).toBeVisible();
    await user.click(within(question).getByRole("button", { name: "Publish" }));
    await waitFor(() => expect(sent("POST", "/b1/drafts/d1/publish")).toEqual([{ expected_revision: 3, older_confirmed: true, card_ids: ["Parking"] }]));
  });

  it.each([
    ["that a workflow left can only be removed", { can_publish_part: false }, ["Remove from the draft"]],
    ["of a system description cannot be chosen", { can_publish_part: false, can_remove_cards: false }, []],
  ])("%s", async (_name, more, actions) => {
    const user = setup();
    serve({ ...page, "GET /b1/drafts/d1": draft(3, ["Parking", "Breakfast"], more) });
    open("/knowledge/b1/drafts/d1", "admin");
    await screen.findByRole("table", { name: "Cards" });
    expect(screen.queryAllByRole("checkbox")).toHaveLength(actions.length ? 3 : 0);
    if (!actions.length) return;
    await user.click(await select("Parking"));
    expect(within(bar()).getAllByRole("button").map((button) => button.textContent).filter(Boolean)).toEqual(actions);
  });
});

describe("drafts that are published as a whole", () => {
  const listed = (id: string, first_title: string, revision: number) => ({ id, base_id: "b1", base_name: "Services", status: "open", revision, author: first_title, arrived_via: "interface", comment: "", updated_at: "2026-12-22T09:00:00Z", card_count: 2, gone_count: 0, first_title, whole: true });
  const name = (author: string) => new RegExp(`^(Select )?${author}, .*, cards: 2$`);

  it("are discarded together, and one that failed stays selected with its reason", async () => {
    const user = setup();
    let drafts = [listed("d1", "Parking", 2), listed("d2", "Breakfast", 7)];
    serve({
      ...page,
      "GET /b1": { ...base, card_count: 0 },
      "GET /b1/drafts": () => ({ drafts }),
      "POST /b1/drafts/d1/discard": () => { throw refused(409, "knowledge_draft_changed"); },
      "POST /b1/drafts/d2/discard": () => { drafts = [listed("d1", "Parking", 3)]; return { status: "discarded" }; },
    });
    open("/knowledge/b1", "admin");
    await user.click(await screen.findByRole("checkbox", { name: "Select visible rows" }));
    expect(within(bar()).getByRole("button", { name: "Publish selected" })).toBeVisible();
    await user.click(within(bar()).getByRole("button", { name: "Discard selected" }));
    const question = await screen.findByRole("alertdialog", { name: "Discard selected drafts (2)?" });
    expect(within(question).getByText(name("Breakfast"))).toBeVisible();
    await user.click(within(question).getByRole("button", { name: "Discard selected" }));
    await waitFor(() => expect(screen.getByText("Some drafts were not discarded")).toBeVisible());
    expect(screen.getByText(/^Parking, .*, cards: 2: The draft has changed/)).toBeVisible();
    await waitFor(() => expect(screen.queryByRole("link", { name: name("Breakfast") })).not.toBeInTheDocument());
    await waitFor(() => expect(screen.getByRole("checkbox", { name: name("Parking") })).toBeChecked());
    expect(sent("POST", "/b1/drafts/d1/discard")).toEqual([{ expected_revision: 2 }]);
    expect(sent("POST", "/b1/drafts/d2/discard")).toEqual([{ expected_revision: 7 }]);
  });

  it("of an operator can only be discarded", async () => {
    const user = setup();
    serve({ ...page, "GET /b1": { ...base, card_count: 0 }, "GET /b1/drafts": { drafts: [listed("d1", "Parking", 2)] } });
    open("/knowledge/b1", "operator");
    await user.click(await screen.findByRole("checkbox", { name: name("Parking") }));
    expect(within(bar()).getByRole("button", { name: "Discard selected" })).toBeVisible();
    expect(within(bar()).queryByRole("button", { name: "Publish selected" })).not.toBeInTheDocument();
  });
});

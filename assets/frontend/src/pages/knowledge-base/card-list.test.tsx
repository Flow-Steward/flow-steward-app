import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchJson } from "@/lib/http/client";
import { HttpError } from "@/lib/http/errors";
import type { CardState } from "@/pages/knowledge-base/api";
import { base, basesView, card, content, open, sent, serve } from "@/test/knowledge-base";

vi.mock("@/lib/http/client", async (original) => ({ ...(await original<object>()), fetchJson: vi.fn() }));

beforeEach(() => {
  vi.mocked(fetchJson).mockReset();
});

const setup = () => userEvent.setup({ pointerEventsCheck: 0 });
const refused = (code: string) => new HttpError({ status: 409, url: "", payload: { code } });
const upload = (id: string, more: object = {}) => ({ id, base_id: "b1", base_name: "Services", status: "open", revision: 3, author: "jonas", arrived_via: "mcp", comment: "", updated_at: "2026-12-22T09:00:00Z", card_count: 2, gone_count: 0, first_title: "Zebra", whole: false, questions: 0, ...more });
const listed = (title: string, state: CardState = "published", draft: object | null = null) => ({
  ...card, relations: undefined, summary: "", card_id: title, title, state,
  draft: state === "published" ? null : { id: "d1", revision: 3, status: "open", author: "jonas", arrived_via: "mcp", conflict: false, incomplete: false, ...draft },
});
/** Parameters are sent in the order the page builds them. */
const cards = (query: string) => `GET /b1/cards?${query}`;
const page = { "GET ": basesView(true), "GET /b1": base, "GET /b1/drafts": { drafts: [upload("d1")] }, "GET /b1/cards?withdrawn=true": { cards: [] } };
const mixed = { total: 3, waiting: 2, cards: [listed("Parking", "draft"), listed("Pets", "changed"), listed("Wifi")] };
const bar = () => screen.getByRole("region", { name: "Bulk actions" });
const select = (name: string) => screen.findByRole("checkbox", { name: `Select ${name}` });
const row = (title: string) => screen.findByRole("row", { name: new RegExp(`\\b${title}\\b`) });

describe("the cards of a base", () => {
  it("are in one list with their state, and no draft is named after a card", async () => {
    serve({ ...page, "GET /b1": { ...base, card_count: 0 }, [cards("state=all&sort=title")]: mixed });
    open("/knowledge/b1", "admin");
    expect(within(await row("Parking")).getByText("Draft")).toBeVisible();
    expect(within(await row("Pets")).getByText("Changed")).toBeVisible();
    expect(within(await row("Wifi")).getByText("Published")).toBeVisible();
    expect(screen.getByRole("link", { name: "Parking" })).toHaveAttribute("href", "/knowledge/b1/drafts/d1?card=Parking");
    expect(screen.getByRole("link", { name: "Wifi" })).toHaveAttribute("href", "/knowledge/b1/cards/Wifi");
    expect(screen.queryByText(/Zebra/)).not.toBeInTheDocument();
    // One upload needs no choice between uploads, and a published card nothing to decide.
    expect(screen.queryByRole("combobox", { name: "Who sent the cards and when" })).not.toBeInTheDocument();
    expect(await select("Wifi")).toBeDisabled();
  });

  it("say what keeps a waiting one from being published", async () => {
    serve({ ...page, [cards("state=all&sort=title")]: { total: 2, waiting: 2, cards: [listed("Parking", "draft", { incomplete: true }), listed("Pets", "changed", { conflict: true, status: "returned" })] } });
    open("/knowledge/b1", "admin");
    expect(within(await row("Parking")).getByText("Not complete")).toBeVisible();
    expect(within(await row("Pets")).getByText("Published again since")).toBeVisible();
    expect(within(await row("Pets")).getByText("Returned to the author")).toBeVisible();
  });

  it("are published by draft, and what was refused stays selected with its reason", async () => {
    const user = setup();
    const two = { total: 3, waiting: 3, cards: [listed("Parking", "draft"), listed("Pets", "changed"), listed("Sauna", "draft", { id: "d2", revision: 7, author: "ona" })] };
    serve({
      ...page,
      "GET /b1/drafts": { drafts: [upload("d1"), upload("d2", { author: "ona" })] },
      [cards("state=all&sort=title")]: two,
      "POST /b1/drafts/d1/publish": { cards: [] },
      "POST /b1/drafts/d2/publish": () => { throw refused("knowledge_batch_older"); },
    });
    open("/knowledge/b1", "admin");
    await user.click(await screen.findByRole("checkbox", { name: "Select visible rows" }));
    expect(within(bar()).queryByRole("button", { name: /^Select all/ })).not.toBeInTheDocument();
    await user.click(within(bar()).getByRole("button", { name: "Publish selected" }));
    const question = await screen.findByRole("alertdialog", { name: "Publish selected cards (3)?" });
    expect(sent("POST", "/b1/drafts/d1/publish")).toEqual([]);
    await user.click(within(question).getByRole("button", { name: "Publish" }));
    await waitFor(() => expect(screen.getByText("Some cards were not published")).toBeVisible());
    expect(sent("POST", "/b1/drafts/d1/publish")).toEqual([{ expected_revision: 3, card_ids: ["Parking", "Pets"] }]);
    expect(sent("POST", "/b1/drafts/d2/publish")).toEqual([{ expected_revision: 7, card_ids: ["Sauna"] }]);
    // The others were published, so the refusal says whose it is.
    expect(screen.getByText("Sauna", { selector: "strong" })).toBeVisible();
    expect(screen.getByRole("link", { name: "Open the draft" })).toHaveAttribute("href", "/knowledge/b1/drafts/d2");
    expect(await select("Sauna")).toBeChecked();
    expect(await select("Parking")).not.toBeChecked();
  });

  it("are chosen again when somebody changed their draft meanwhile", async () => {
    const user = setup();
    serve({ ...page, [cards("state=all&sort=title")]: mixed, "POST /b1/drafts/d1/remove-cards": () => { throw refused("knowledge_draft_changed"); } });
    open("/knowledge/b1", "admin");
    await user.click(await select("Parking"));
    await user.click(within(bar()).getByRole("button", { name: "Discard selected" }));
    const question = await screen.findByRole("alertdialog", { name: "Discard selected cards (1)?" });
    await user.click(within(question).getByRole("button", { name: "Discard selected" }));
    await waitFor(() => expect(screen.getByText("Some cards were not discarded")).toBeVisible());
    expect(sent("POST", "/b1/drafts/d1/remove-cards")).toEqual([{ expected_revision: 3, card_ids: ["Parking"] }]);
    expect(await select("Parking")).not.toBeChecked();
  });

  it("can be selected all at once, and only those of the filter", async () => {
    const user = setup();
    const named = ["Parking", "Pool", "Sauna"].map((title) => ({ card_id: title, title, draft_id: "d1", draft_revision: 3 }));
    serve({
      ...page,
      [cards("state=all&sort=title")]: { ...mixed, total: 60, waiting: 40 },
      [cards("state=draft&sort=title")]: { total: 3, waiting: 3, cards: [listed("Parking", "draft")] },
      [cards("state=draft&sort=title&select=true")]: { cards: named },
      "POST /b1/drafts/d1/publish": { cards: [] },
    });
    open("/knowledge/b1", "admin");
    await user.click(await select("Pets"));
    expect(within(bar()).getByRole("button", { name: "Select all that wait (40)" })).toBeVisible();
    await user.click(screen.getByRole("combobox", { name: "Which status to show" }));
    await user.click(screen.getByRole("option", { name: "Draft" }));
    // What was chosen before another filter is not decided about unseen.
    await waitFor(() => expect(screen.queryByRole("region", { name: "Bulk actions" })).not.toBeInTheDocument());
    await waitFor(() => expect(screen.queryByRole("link", { name: "Pets" })).not.toBeInTheDocument());
    await user.click(await select("Parking"));
    await user.click(within(bar()).getByRole("button", { name: "Select all that wait (3)" }));
    await waitFor(() => expect(within(bar()).getByText("3 selected")).toBeVisible());
    await user.click(within(bar()).getByRole("button", { name: "Publish selected" }));
    await user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Publish" }));
    await waitFor(() => expect(sent("POST", "/b1/drafts/d1/publish")).toEqual([{ expected_revision: 3, card_ids: ["Parking", "Pool", "Sauna"] }]));
  });

  it("of an operator are sent for review", async () => {
    const user = setup();
    serve({ ...page, "GET ": basesView(false), [cards("state=all&sort=title")]: mixed, "POST /b1/drafts/d1/submit": {} });
    open("/knowledge/b1", "operator");
    await user.click(await select("Parking"));
    expect(within(bar()).queryByRole("button", { name: "Publish selected" })).not.toBeInTheDocument();
    await user.click(within(bar()).getByRole("button", { name: "Send for review" }));
    await user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Send for review" }));
    await waitFor(() => expect(sent("POST", "/b1/drafts/d1/submit")).toEqual([{ expected_revision: 3, card_ids: ["Parking"] }]));
  });

  it("can be narrowed to one upload by who sent it and when", async () => {
    const user = setup();
    serve({
      ...page,
      "GET /b1/drafts": { drafts: [upload("d1"), upload("d2", { author: "ona", arrived_via: "interface" })] },
      [cards("state=all&sort=title")]: mixed,
      [cards("state=all&upload=d2&sort=title")]: { total: 1, waiting: 1, cards: [listed("Sauna", "draft", { id: "d2", author: "ona", arrived_via: "interface" })] },
    });
    const router = open("/knowledge/b1", "admin");
    expect(within(await row("Parking")).getByText("jonas through an assistant")).toBeVisible();
    await user.click(screen.getByRole("combobox", { name: "Who sent the cards and when" }));
    await user.click(screen.getByRole("option", { name: /^ona, / }));
    expect(within(await row("Sauna")).getByText("ona")).toBeVisible();
    expect(router.state.location.search).toBe("?upload=d2");
  });

  it("are listed as before for a person who only reads", async () => {
    serve({ "GET ": basesView(false), "GET /b1": base, [cards("sort=title")]: { total: 1, cards: [{ ...listed("Wifi"), state: undefined, draft: undefined }] } });
    open("/knowledge/b1", "viewer");
    await row("Wifi");
    expect(screen.queryByRole("columnheader", { name: "Status" })).not.toBeInTheDocument();
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
  });

  it("leave an import and open questions beside them, one line each", async () => {
    serve({
      ...page,
      "GET /b1/drafts": { drafts: [upload("d7", { arrived_via: "import", whole: true, card_count: 34 }), upload("d8", { questions: 2 })] },
      [cards("state=all&sort=title")]: mixed,
    });
    open("/knowledge/b1", "admin");
    const whole = await screen.findByRole("table", { name: "Waiting to be published as a whole" });
    expect(within(whole).getByRole("link", { name: /^Import, .*, cards: 34$/ })).toHaveAttribute("href", "/knowledge/b1/drafts/d7");
    expect(within(whole).queryByRole("link", { name: /cards: 2$/ })).not.toBeInTheDocument();
    expect(screen.getByText(/questions: 2/)).toBeVisible();
    expect(screen.getByRole("link", { name: /^jonas through an assistant, / })).toHaveAttribute("href", "/knowledge/b1/drafts/d8");
  });
});

describe("one card opened from the list", () => {
  const shown = (title: string) => ({ card_id: title, card_key: title, owner_user_id: null, base_revision: 0, published_revision: 0, conflict: false, change: "new", content: { ...content, title }, published: null, errors: [] });
  const draft = (titles: string[], more: object = {}) => ({
    ...upload("d1"), can_publish: true, can_publish_part: true, can_remove_cards: true, card_count: 34, batch: null, next_after: null,
    proposals: { relation_kinds: [], types: [] }, counts: { new: 34, changed: 0, unchanged: 0 }, cards: titles.map(shown), ...more,
  });
  const at = "/knowledge/b1/drafts/d1?card=Parking";

  it("is published alone and leads back to the list", async () => {
    const user = setup();
    serve({ ...page, [cards("state=all&sort=title")]: mixed, "GET /b1/drafts/d1?card=Parking": draft(["Parking"]), "POST /b1/drafts/d1/publish": { cards: [] } });
    const router = open(at, "admin");
    await waitFor(() => expect(screen.getByRole("heading", { level: 1, name: "Parking" })).toBeVisible());
    // Nothing here is about the other cards that came with it.
    expect(screen.queryByRole("button", { name: "Discard draft" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to the list of cards" })).toHaveAttribute("href", "/knowledge/b1");
    await user.click(screen.getByRole("button", { name: "Publish" }));
    await user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Publish" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/knowledge/b1"));
    expect(sent("POST", "/b1/drafts/d1/publish")).toEqual([{ expected_revision: 3, card_ids: ["Parking"] }]);
  });

  it("is not published with changes that are not saved", async () => {
    const user = setup();
    serve({ ...page, "GET /b1/drafts/d1?card=Parking": draft(["Parking"]) });
    open(at, "admin");
    await user.type(await screen.findByDisplayValue("Parking"), " lot");
    expect(screen.getByRole("button", { name: "Publish" })).toBeDisabled();
  });

  it("says when it is gone", async () => {
    serve({ ...page, "GET /b1/drafts/d1?card=Parking": draft([]) });
    open(at, "admin");
    await waitFor(() => expect(screen.getByText("This card is not in the draft any more")).toBeVisible());
  });

  it.each([
    ["the list of the base with its cards", {}, "/knowledge/b1"],
    ["its own page when it was sent for review", { status: "submitted" }, "/knowledge/b1/drafts/d1"],
    ["its own page when it is published as a whole", { whole: true }, "/knowledge/b1/drafts/d1"],
  ])("a link to the draft opens %s", async (_name, more, path) => {
    serve({ ...page, [cards("state=all&upload=d1&sort=title")]: mixed, "GET /b1/drafts/d1": draft(["Parking", "Pets"], more) });
    const router = open("/knowledge/b1/drafts/d1", "admin");
    await screen.findByRole("table", { name: "Cards" });
    expect(router.state.location.pathname).toBe(path);
  });
});

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { base, basesView, card, content, kinds, open, sent, serve } from "@/test/knowledge-base";

vi.mock("@/lib/http/client", () => ({ fetchJson: vi.fn() }));
beforeEach(() => {
  vi.clearAllMocks();
  globalThis.localStorage.clear();
});

const screwType = { id: "t2", name: "Screw", base_id: "b2", base_name: "Fasteners" };
const fixed = {
  kind: "k1",
  name: "Usually fixed with",
  reverse_name: "Used to fix",
  meaning: "The screw we take most often",
  from_types: [],
  to_types: [screwType],
  built_in: false,
  hidden: false,
  revision: 3,
  link_count: 2,
};
const view = { kinds: [...kinds, fixed], types: [{ id: "t1", name: "Board", base_id: "b1", base_name: "Services" }, screwType] };
const listed = { ...card, summary: "", relations: undefined };

describe("kinds of links", () => {
  it("shows what every link says, and only the own ones can be changed", async () => {
    serve({ "GET /relation-kinds": view });
    open("/knowledge/relation-kinds", "admin");
    const row = await screen.findByRole("row", { name: /Usually fixed with/ });
    expect(within(row).getByRole("link", { name: "Usually fixed with" })).toHaveAttribute("href", "/knowledge/relation-kinds/k1");
    expect(within(row).getByText("Used to fix")).toBeInTheDocument();
    expect(within(row).getByText("Any card → Screw")).toBeInTheDocument();
    expect(screen.getAllByText("Built in")).toHaveLength(4);
    expect(screen.queryByRole("link", { name: "Contradicts" })).not.toBeInTheDocument();
  });

  it("is only read by an operator", async () => {
    serve({ "GET /relation-kinds": { kinds: view.kinds.map((kind) => ({ ...kind, link_count: undefined })) } });
    open("/knowledge/relation-kinds", "operator");
    await waitFor(() => expect(screen.getByText("Usually fixed with")).toBeInTheDocument());
    expect(screen.queryByRole("link", { name: "Usually fixed with" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "New kind of link" })).not.toBeInTheDocument();
  });

  it("creates a kind for the chosen card types", async () => {
    serve({ "GET /relation-kinds": view, "POST /relation-kinds": fixed });
    const user = userEvent.setup();
    const router = open("/knowledge/relation-kinds/new", "admin");
    await user.type(await screen.findByLabelText(/^Name/), "Suits");
    await user.type(screen.getByLabelText("From the other card"), "Suitable");
    await user.type(screen.getByLabelText(/^What it means/), "An easy choice for this group");
    await user.click(screen.getByRole("combobox", { name: "Cards it leads to" }));
    await user.click(await screen.findByRole("option", { name: /Screw/ }));
    await user.click(screen.getByRole("button", { name: "Save kind" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/knowledge/relation-kinds"));
    expect(sent("POST", "/relation-kinds")).toEqual([
      { name: "Suits", reverse_name: "Suitable", meaning: "An easy choice for this group", from_types: [], to_types: ["t2"], hidden: false },
    ]);
  });

  it("hides a used kind and does not offer to delete it", async () => {
    serve({ "GET /relation-kinds": view, "PATCH /relation-kinds/k1": fixed });
    const user = userEvent.setup();
    open("/knowledge/relation-kinds/k1", "admin");
    await user.click(await screen.findByText("Do not offer this kind for new links"));
    expect(screen.queryByRole("button", { name: "Delete kind" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Save kind" }));
    await waitFor(() => expect(sent("PATCH", "/relation-kinds/k1")).toHaveLength(1));
    expect(sent("PATCH", "/relation-kinds/k1")[0]).toMatchObject({ hidden: true, revision: 3, to_types: ["t2"] });
  });
});

describe("links of a card", () => {
  const link = (kind: string, relation: string, title: string, baseId = "b1") => ({ relation, kind, direction: "in", card_id: title, base_id: baseId, base_name: baseId === "b1" ? "Services" : "Fasteners", title, path: `/knowledge/${baseId}/cards/${title}` });

  it("are grouped by kind, and a long group leads to its whole list", async () => {
    const more = { relation: "Used to fix", base_id: "b1", base_name: "Services", total: 30, linked_to: { card_id: "c1", kinds: ["k1:in"], hops: 1 } };
    serve({ "GET /b1/cards/c1": { ...card, relations: [link("k1", "Used to fix", "Oak board"), link("k1", "Used to fix", "Pine board"), link("related", "related", "Glue", "b2")], more_relations: [more] } });
    open("/knowledge/b1/cards/c1", "viewer");
    const group = await screen.findByRole("list", { name: "Used to fix" });
    expect(within(group).getByRole("link", { name: "Pine board" })).toBeInTheDocument();
    expect(within(group).getByRole("link", { name: "Show all: 30" })).toHaveAttribute("href", "/knowledge/b1?linked_to=c1&link_kind=k1%3Ain&link_hops=1");
    expect(screen.getByRole("list", { name: "Related to" })).toHaveTextContent("Glue · Fasteners");
  });

  it("are written with a kind that fits the card and a card found by its title", async () => {
    const suits = { ...fixed, kind: "k2", name: "Suits", to_types: [], from_types: [screwType] };
    const hidden = { ...fixed, kind: "k3", name: "Old way", hidden: true };
    serve({
      "GET /b1": { ...base, relation_kinds: [...kinds, fixed, suits, hidden] },
      "GET ": basesView(true),
      "GET /b1/link-targets?kind=k1&text=": { cards: [] },
      "GET /b1/link-targets?kind=k1&text=4x40": { cards: [{ card_id: "s1", base_id: "b2", base_name: "Fasteners", title: "Screw 4x40", entity_type: "Screw" }] },
      "POST /b1/drafts": { draft_id: "d1", revision: 1, status: "open", cards: [{ card_id: "c9" }] },
    });
    const user = userEvent.setup();
    open("/knowledge/b1/cards/new", "admin");
    await user.type(await screen.findByLabelText("Title"), "Oak board");
    await user.click(screen.getByText("Validity and links"));
    await user.click(screen.getByRole("button", { name: "Add a link" }));
    await user.click(screen.getByRole("combobox", { name: "How it is linked" }));
    expect(screen.queryByRole("option", { name: "Suits" })).not.toBeInTheDocument();
    expect(screen.queryByRole("option", { name: "Old way" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("option", { name: "Usually fixed with" }));
    expect(screen.getByText("The screw we take most often")).toBeInTheDocument();
    await user.type(screen.getByRole("combobox", { name: "Linked card" }), "4x40");
    await user.click(await screen.findByRole("option", { name: /Screw 4x40/ }));
    expect(screen.getByRole("combobox", { name: "Linked card" })).toHaveValue("Screw 4x40");
    await user.click(screen.getByRole("button", { name: /Save/ }));
    await waitFor(() => expect(sent("POST", "/b1/drafts")).toHaveLength(1));
    expect(sent("POST", "/b1/drafts")[0].cards[0].relations).toEqual([{ kind: "k1", card_id: "s1" }]);
  });

  it("of a proposed kind wait for an administrator, who adds it or picks another", async () => {
    const proposal = { kind: "p1", name: "Suits", reverse_name: "Good choices", meaning: "Offer it first", link_count: 2 };
    const row = (id: string) => ({ card_id: id, card_key: id, owner_user_id: null, base_revision: 0, published_revision: 0, conflict: false, change: "new", content: { ...content, title: id }, published: null, errors: [] });
    const draft = { id: "d1", base_id: "b1", base_name: "Services", status: "submitted", revision: 3, author: "jonas", arrived_via: "mcp", comment: "", updated_at: "2026-12-22T09:00:00Z", can_publish: true, card_count: 2, batch: null, next_after: null, cards: [row("Walk"), row("Group")] };
    let left = [proposal, { ...proposal, kind: "p2", name: "Fits" }];
    serve({
      "GET ": basesView(true),
      "GET /b1": { ...base, relation_kinds: [...kinds, fixed] },
      "GET /b1/drafts/d1": () => ({ ...draft, proposals: { relation_kinds: left, types: [] } }),
      "POST /b1/drafts/d1/relation-kinds/p1": () => {
        left = left.slice(1);
        return {};
      },
      "POST /b1/drafts/d1/relation-kinds/p2": () => {
        left = [];
        return {};
      },
    });
    const user = userEvent.setup();
    open("/knowledge/b1/drafts/d1", "admin");
    const first = await screen.findByRole("region", { name: "New kind of link: Suits" });
    expect(within(first).getByText("Offer it first")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Publish 2 cards" })).toBeDisabled();
    await user.click(within(first).getByRole("button", { name: "Add this kind" }));
    await waitFor(() => expect(screen.queryByRole("region", { name: "New kind of link: Suits" })).not.toBeInTheDocument());
    const second = screen.getByRole("region", { name: "New kind of link: Fits" });
    expect(within(second).getByRole("button", { name: "Use it instead" })).toBeDisabled();
    await user.click(within(second).getByRole("combobox", { name: "Or use one you have" }));
    await user.click(screen.getByRole("option", { name: "Usually fixed with" }));
    await user.click(within(second).getByRole("button", { name: "Use it instead" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Publish 2 cards" })).toBeEnabled());
    expect(sent("POST", "/b1/drafts/d1/relation-kinds/p1")).toEqual([{ expected_revision: 3, replace_with: "" }]);
    expect(sent("POST", "/b1/drafts/d1/relation-kinds/p2")).toEqual([{ expected_revision: 3, replace_with: "k1" }]);
  });

  it("narrow the list and the search of a base, one step or two", async () => {
    const start = { linked_to: { card_id: "c7", title: "Marlwick Coatings", path: "/knowledge/b1/cards/c7", kinds: [], hops: 1 } };
    const page = { total: 1, cards: [listed], next_cursor: null, ...start };
    serve({
      "GET /b1": { ...base, relation_kinds: [...kinds, fixed] },
      "GET /b1/drafts": { drafts: [] },
      "GET /b1/cards?linked_to=c7&limit=1": page,
      "GET /b1/cards?linked_to=c7&link_kind=k1%3Ain&link_hops=1&sort=title": page,
      "GET /b1/cards?linked_to=c7&link_kind=k1%3Ain&link_kind=*&link_hops=2&sort=title": page,
      "GET /b1/cards?sort=title": { ...page, linked_to: undefined },
      "POST /search": { status: "found", narrowed: true, results: [], warnings: [] },
    });
    const user = userEvent.setup();
    const router = open("/knowledge/b1?linked_to=c7&link_kind=k1%3Ain&link_hops=1", "operator");
    const condition = await screen.findByRole("region", { name: "Only linked cards" });
    await waitFor(() => expect(within(condition).getByRole("link", { name: "Marlwick Coatings" })).toBeInTheDocument());
    expect(within(condition).getByRole("combobox", { name: "Link" })).toHaveTextContent("Used to fix");
    await user.click(within(condition).getByRole("combobox", { name: "How far" }));
    await user.click(screen.getByRole("option", { name: "Through one card between them" }));
    await waitFor(() => expect(within(condition).getByRole("combobox", { name: "Then" })).toHaveTextContent("Any link"));
    await user.click(screen.getByRole("button", { name: "Ask the knowledge base" }));
    await user.type(screen.getByRole("searchbox", { name: "Ask the knowledge base" }), "enamel{Enter}");
    await waitFor(() => expect(sent("POST", "/search")).toHaveLength(1));
    expect(sent("POST", "/search")[0].linked_to).toEqual({ card_id: "c7", kinds: ["k1:in", "*"], hops: 2 });
    await user.click(within(condition).getByRole("button", { name: "Show all cards" }));
    expect(router.state.location.search).toBe("");
  });

  it("shows the list columns of the type beside a search result", async () => {
    const price = { key: "price", label: "Price", kind: "number", required: false, options: [], fields: [], filter_type: "", column: true, value: 12.5 };
    const hit = { card_id: "c1", base_id: "b1", base_name: "Services", title: "Iron Shield", path: "/x", notices: [], passage: { heading: "", text: content.description }, columns: [price] };
    serve({ "GET ": basesView(false), "POST /search": { status: "found", narrowed: false, results: [hit], warnings: [] } });
    open("/knowledge", "viewer");
    await userEvent.click(await screen.findByRole("button", { name: "Ask the knowledge base" }));
    await userEvent.type(screen.getByRole("searchbox", { name: "Ask the knowledge base" }), "paint{Enter}");
    await waitFor(() => expect(screen.getByText(/^Price:/)).toHaveTextContent("Price: 12.5"));
  });
});

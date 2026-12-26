import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import sharedStyles from "@/components/shared/design-system.css?raw";
import { fetchJson } from "@/lib/http/client";
import { KnowledgeSettingsPage } from "@/pages/knowledge-base/search-settings";
import { GlobalKnowledgeSearch } from "@/pages/knowledge-base/search";
import knowledgeStyles from "@/pages/knowledge-base/knowledge-base.css?raw";
import { base, basesView, open, sent, serve } from "@/test/knowledge-base";

vi.mock("@/lib/http/client", async (original) => ({ ...(await original<object>()), fetchJson: vi.fn() }));

beforeEach(() => {
  vi.mocked(fetchJson).mockReset();
});

const travel = { ...base, categories: [{ name: "Tours", cards: 2 }, { name: "Hotels", cards: 1 }] };
const noCards = { total: 0, cards: [], next_cursor: null };
const hit = { card_id: "c1", base_id: "b1", base_name: "Services", title: "Trakai weekend", path: "/knowledge/b1/cards/c1", notices: [], columns: [], passage: { heading: "", text: "Free until 48 hours before." } };

function serveBase(answer: object) {
  serve({
    "GET /b1": travel,
    "GET ": basesView(false),
    "GET /b1/drafts": { drafts: [] },
    "GET /b1/cards?sort=title": noCards,
    "GET /b1/cards?linked_to=c1&link_kind=contradicts&link_hops=1&sort=title": noCards,
    "GET /b1/cards?linked_to=c1&limit=1": { ...noCards, linked_to: { card_id: "c1", title: "Stay with a dog", path: "/knowledge/b1/cards/c1" } },
    "POST /search": answer,
  });
}

async function choose(user: ReturnType<typeof userEvent.setup>, category: string) {
  const inside = screen.getByRole("group", { name: "Search only inside" });
  await user.click(within(inside).queryByRole("button", { name: /^Category ·/ }) ?? within(inside).getByRole("button", { name: "Add filter" }));
  const field = screen.queryByRole("menuitem", { name: "Category" });
  if (field) await user.click(field);
  await user.click(await screen.findByRole("menuitem", { name: category }));
}

it("saves search sizes only for the chosen base, requiring the context to fit a passage", async () => {
  const user = userEvent.setup();
  const second = { ...base, id: "b2", name: "Tours", passage_chars: 600, context_chars: 1200 };
  const catalog = basesView(true, [base, second]);
  serve({
    "GET ": catalog,
    "PATCH /b2": (body: Record<string, unknown>) => Object.assign(second, body),
  });
  render(<QueryClientProvider client={new QueryClient()}><MemoryRouter>
    <KnowledgeSettingsPage />
  </MemoryRouter></QueryClientProvider>);
  const passage = () => screen.getByRole("spinbutton", { name: /Passage size/ });
  await user.click(await screen.findByRole("combobox", { name: "Knowledge base" }));
  await user.click(await screen.findByRole("option", { name: /Tours/ }));
  expect(passage()).toHaveValue(600);
  await user.clear(passage());
  await user.type(passage(), "1300");
  const save = screen.getByRole("button", { name: "Save" });
  expect(save).toBeDisabled();
  await user.click(screen.getByRole("button", { name: "Restore defaults" }));
  expect(passage()).toHaveValue(1500);
  expect(screen.getByRole("spinbutton", { name: /Context per result/ })).toHaveValue(2500);
  await user.click(save);
  await screen.findByText("Settings saved.");
  expect(sent("PATCH", "/b2")).toEqual([{ passage_chars: 1500, context_chars: 2500 }]);
  expect(sent("PATCH", "/b1")).toHaveLength(0);
});

it("submits a question only on request, preserving it when switching between one base and all bases", async () => {
  const user = userEvent.setup();
  const onOpen = vi.fn();
  serveBase({ status: "found", narrowed: false, warnings: [], results: [hit] });
  render(<QueryClientProvider client={new QueryClient()}><MemoryRouter>
    <GlobalKnowledgeSearch initial="week" onOpen={onOpen} />
  </MemoryRouter></QueryClientProvider>);
  const ask = () => screen.getByRole("searchbox", { name: "Ask the knowledge base" });
  const scope = screen.getByRole("combobox", { name: "Knowledge base" });
  await user.type(ask(), "end");
  await user.selectOptions(scope, await screen.findByRole("option", { name: "Services" }));
  expect(ask()).toHaveValue("weekend");
  expect(sent("POST", "/search")).toHaveLength(0);
  await user.type(ask(), "{Enter}");
  await screen.findByRole("link", { name: hit.title });
  await user.selectOptions(scope, "");
  expect(screen.queryByRole("link", { name: hit.title })).not.toBeInTheDocument();
  await user.type(ask(), "{Enter}");
  await user.click(await screen.findByRole("link", { name: hit.title }));
  expect(onOpen).toHaveBeenCalledOnce();
  expect(sent("POST", "/search")).toEqual([
    expect.objectContaining({ query: "weekend", base_ids: ["b1"] }),
    expect.objectContaining({ query: "weekend", base_ids: [] }),
  ]);
});

describe("the question and the list on a knowledge base page", () => {
  it("names each, and keeps with an answer the filters it was found with", async () => {
    const user = userEvent.setup();
    serveBase({ status: "found", narrowed: true, warnings: [], results: [hit] });
    open("/knowledge/b1", "viewer");
    await user.click(await screen.findByRole("button", { name: "Ask the knowledge base" }));
    await waitFor(() => expect(screen.getByRole("heading", { level: 2, name: "Ask the knowledge base" })).toBeInTheDocument());
    expect(screen.getByRole("heading", { level: 2, name: "List of cards" })).toBeInTheDocument();

    await choose(user, "Tours");
    await user.type(screen.getByRole("searchbox", { name: "Ask the knowledge base" }), "can I cancel{Enter}");
    await waitFor(() => expect(screen.getByRole("heading", { level: 3, name: "Answer to “can I cancel”" })).toBeInTheDocument());
    const used = screen.getByRole("group", { name: "Filters of this answer:" });
    expect(within(used).getByText("Category · Tours")).toBeInTheDocument();
    expect(sent("POST", "/search")).toEqual([expect.objectContaining({ query: "can I cancel", category: "Tours" })]);

    // The answer on the page is still the one for Tours and for the question that was asked.
    await choose(user, "Hotels");
    await user.type(screen.getByRole("searchbox", { name: "Ask the knowledge base" }), " tomorrow");
    expect(within(screen.getByRole("group", { name: "Search only inside" })).getByText("Category · Hotels")).toBeInTheDocument();
    expect(within(used).getByText("Category · Tours")).toBeInTheDocument();
    expect(within(used).queryByText("Category · Hotels")).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 3, name: "Answer to “can I cancel”" })).toBeInTheDocument();
    expect(sent("POST", "/search")).toHaveLength(1);
  });

  it("says that an answer used no filters, also when nothing was found", async () => {
    const user = userEvent.setup();
    serveBase({ status: "not_found", narrowed: false, warnings: [], results: [] });
    open("/knowledge/b1", "viewer");
    await user.click(await screen.findByRole("button", { name: "Ask the knowledge base" }));
    await user.type(await screen.findByRole("searchbox", { name: "Ask the knowledge base" }), "parking{Enter}");
    await waitFor(() => expect(screen.getByText("Nothing found")).toBeInTheDocument());
    expect(screen.getByRole("heading", { level: 3, name: "Answer to “parking”" })).toBeInTheDocument();
    expect(screen.getByText("This answer used no filters.")).toBeInTheDocument();
  });

  it("names the linked card an answer was limited to, also after that condition is taken off", async () => {
    const user = userEvent.setup();
    serveBase({ status: "found", narrowed: true, warnings: [], results: [hit] });
    open("/knowledge/b1?linked_to=c1&link_kind=contradicts&link_hops=1", "viewer");
    await screen.findByRole("link", { name: "Stay with a dog" });
    await user.click(await screen.findByRole("button", { name: "Ask the knowledge base" }));
    await user.type(screen.getByRole("searchbox", { name: "Ask the knowledge base" }), "fee{Enter}");
    const used = await screen.findByRole("group", { name: "Filters of this answer:" });
    expect(within(used).getByText("Only cards linked to: Stay with a dog · Contradicts")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Show all cards" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Show all cards" })).not.toBeInTheDocument());
    expect(within(used).getByText("Only cards linked to: Stay with a dog · Contradicts")).toBeInTheDocument();
  });
});

describe("knowledge base page layout", () => {
  it("gives the list's search room for its whole hint", () => {
    expect(knowledgeStyles).toMatch(/@media \(width > 720px\)\s*\{\s*\.fs-knowledge-data \.fs-table-toolbar \.fs-search\s*\{\s*width:\s*min\(18rem, 100%\);/);
  });

  it("wraps the headings of a table inside a card", () => {
    // Shared headings stay on one line, which pushed the matching fields of two systems out of sight.
    expect(knowledgeStyles).toMatch(/\.fs-knowledge-layout \.fs-kv \.fs-table th\s*\{\s*white-space:\s*normal;/);
  });

  it("keeps the Search button in line with the field above it on a touch screen", () => {
    // The shared margin of a button on a touch screen is what pushed it aside.
    expect(sharedStyles).toMatch(/@media \(pointer: coarse\)\s*\{\s*\.fs-button\s*\{\s*margin:/);
    expect(knowledgeStyles).toMatch(/\.fs-knowledge-search > \.fs-button\s*\{\s*margin-inline:\s*0;/);
  });
});

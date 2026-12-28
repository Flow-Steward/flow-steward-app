import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent, { type UserEvent } from "@testing-library/user-event";

import { fetchJson } from "@/lib/http/client";
import { HttpError } from "@/lib/http/errors";
import type { CardType, Taxonomies, Taxonomy } from "@/pages/knowledge-base/api";
import { GlobalKnowledgeSearch } from "@/pages/knowledge-base/search";
import { base, basesView, kinds, open, sent, serve } from "@/test/knowledge-base";

vi.mock("@/lib/http/client", async (original) => ({ ...(await original<object>()), fetchJson: vi.fn() }));

/** What a person typed stays while the page behind it is read again, fails to load, or was
 * changed by somebody else. */
const type = (id: string, name: string, more: Partial<CardType> = {}): CardType => ({
  id, name, revision: 4, card_count: 0, fields: [], removed_fields: [],
  list: { columns: [], filters: [], sort: "title", chosen: false }, ...more,
});
const tree = (id: string, name: string, type_ids: string[], terms: string[] = []): Taxonomy => ({ id, name, type_ids, terms });
const taxonomies = (revision: number, ...groups: Taxonomy[]): Taxonomies => ({ revision, groups, tags: [] });
const service = type("t1", "Service");
const product = type("t2", "Product");
const shop = (taxonomy: Taxonomies, types = [service, product]) => ({ ...base, types, field_kinds: [], taxonomy });
const refused = (status: number, code: string) => new HttpError({ status, url: "", payload: { code } });

beforeEach(() => {
  vi.mocked(fetchJson).mockReset();
  sessionStorage.clear();
  localStorage.clear();
});

const comeBack = () => window.dispatchEvent(new Event("visibilitychange"));

async function pick(user: UserEvent, select: string, option: string | RegExp) {
  await user.click(await screen.findByRole("combobox", { name: select }));
  await user.click(await screen.findByRole("option", { name: option }));
  await user.keyboard("{Escape}");
}

describe("forms that are open", () => {
  it("keeps a new taxonomy that is being typed when the page cannot be read again", async () => {
    const user = userEvent.setup();
    let offline = false;
    serve({ "GET /structure": () => {
      if (offline) throw refused(503, "unavailable");
      return { bases: [shop(taxonomies(1))] };
    } });
    open("/knowledge/taxonomies", "admin");
    await user.click(await screen.findByRole("button", { name: "New taxonomy" }));
    await user.type(screen.getByRole("textbox", { name: "Name" }), "Regions");
    offline = true;
    comeBack();
    await waitFor(() => expect(vi.mocked(fetchJson)).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.getAllByRole("alert").length).toBeGreaterThan(0));
    expect(screen.getByRole("textbox", { name: "Name" })).toHaveValue("Regions");
  });

  it("lets a type be saved after its last taxonomy was given to another type in the other tab", async () => {
    const user = userEvent.setup();
    let now = taxonomies(3, tree("g1", "Work", ["t1"]), tree("g2", "Regions", ["t2"]));
    serve({ "GET /b1": () => shop(now), "PATCH /b1/types/t1": service });
    // The application does not read a page again on return unless the page asks for it.
    const client = new QueryClient({ defaultOptions: { queries: { refetchOnWindowFocus: false } } });
    open("/knowledge/b1/types/t1", "admin", undefined, client);
    await user.type(await screen.findByLabelText(/Type name/), "s");
    await user.click(await screen.findByRole("button", { name: "Remove Work" }));
    await pick(user, "Taxonomies", "Regions");
    const save = screen.getByRole("button", { name: "Save type" });
    expect(save).toBeDisabled();
    expect(screen.getByText(/This is the only type assigned to Work/)).toBeVisible();

    now = taxonomies(4, tree("g1", "Work", ["t1", "t2"]), tree("g2", "Regions", ["t2"]));
    comeBack();
    await waitFor(() => expect(save).toBeEnabled());
    await user.click(save);
    await waitFor(() => expect(sent("PATCH", "/b1/types/t1")).toMatchObject([
      { name: "Services", taxonomies: [{ base_id: "b1", revision: 4, ids: ["g2"] }] },
    ]));
  });

  it("saves a type again after somebody changed the taxonomies, with what was typed kept", async () => {
    const user = userEvent.setup();
    let now = taxonomies(3, tree("g1", "Work", ["t2"]));
    let first = true;
    serve({ "GET /b1": () => shop(now), "PATCH /b1/types/t1": () => {
      if (!first) return service;
      first = false;
      now = taxonomies(5, tree("g1", "Work", ["t2"]), tree("g2", "Regions", ["t1"]));
      throw refused(409, "knowledge_taxonomy_changed");
    } });
    open("/knowledge/b1/types/t1", "admin");
    await user.type(await screen.findByLabelText(/Type name/), "s");
    await pick(user, "Taxonomies", "Work");
    await user.click(screen.getByRole("button", { name: "Save type" }));
    // What a colleague added meanwhile is there, and is not taken away again.
    await waitFor(() => expect(screen.getByRole("button", { name: "Remove Regions" })).toBeVisible());
    expect(screen.getByText(/check your change and save it again/)).toBeVisible();
    expect(screen.getByLabelText(/Type name/)).toHaveValue("Services");
    await user.click(screen.getByRole("button", { name: "Save type" }));
    await waitFor(() => expect(sent("PATCH", "/b1/types/t1")).toHaveLength(2));
    expect(sent("PATCH", "/b1/types/t1")[1]).toMatchObject({ taxonomies: [{ base_id: "b1", revision: 5, ids: ["g1", "g2"] }] });
  });

  it("names the revision a type was opened with, so that a colleague's field is not lost", async () => {
    const user = userEvent.setup();
    let revision = 4;
    serve({ "GET /b1": () => shop(taxonomies(1), [{ ...service, revision }]), "PATCH /b1/types/t1": service });
    const client = new QueryClient();
    open("/knowledge/b1/types/t1", "admin", undefined, client);
    await user.type(await screen.findByLabelText(/Type name/), "s");
    revision = 5;
    await client.refetchQueries({ queryKey: ["knowledge", "base", "b1", "types"] });
    await user.click(screen.getByRole("button", { name: "Save type" }));
    await waitFor(() => expect(sent("PATCH", "/b1/types/t1")).toMatchObject([{ name: "Services", revision: 4 }]));
  });

  it("names the revision a kind of link was opened with", async () => {
    const user = userEvent.setup();
    let revision = 3;
    const kind = () => ({ ...kinds[0], kind: "k1", name: "Fits", built_in: false, revision, link_count: 0 });
    serve({ "GET /relation-kinds": () => ({ kinds: [kind()], types: [] }), "PATCH /relation-kinds/k1": kind() });
    const client = new QueryClient();
    open("/knowledge/relation-kinds/k1", "admin", undefined, client);
    await user.type(await screen.findByLabelText(/^Name/), "!");
    revision = 4;
    await client.refetchQueries({ queryKey: ["knowledge"] });
    await user.click(screen.getByRole("button", { name: /^Save/ }));
    await waitFor(() => expect(sent("PATCH", "/relation-kinds/k1")).toMatchObject([{ name: "Fits!", revision: 3 }]));
  });

  it("saves a renamed category again after somebody changed the taxonomies", async () => {
    const user = userEvent.setup();
    let now = taxonomies(3, tree("g1", "Work", [], ["Roofs"]));
    let first = true;
    serve({ "GET /structure": () => ({ bases: [shop(now)] }), "PATCH /b1/taxonomy": () => {
      if (!first) return now;
      first = false;
      now = taxonomies(8, tree("g1", "Work", [], ["Roofs", "Walls"]));
      throw refused(409, "knowledge_taxonomy_changed");
    } });
    open("/knowledge/b1/taxonomies?base=b1&taxonomy=g1", "admin");
    await user.click(await screen.findByRole("button", { name: "Rename Roofs" }));
    await user.type(screen.getByRole("textbox", { name: "Name" }), " and gutters");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.getByText(/check your change and save it again/)).toBeVisible());
    expect(screen.getByRole("textbox", { name: "Name" })).toHaveValue("Roofs and gutters");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(sent("PATCH", "/b1/taxonomy").map((body) => body.revision)).toEqual([3, 8]));
  });
});

describe("what a change takes away", () => {
  it("says so before a taxonomy of all types is limited to some", async () => {
    const user = userEvent.setup();
    serve({ "GET /structure": { bases: [shop(taxonomies(1, tree("g1", "Work", [])))] } });
    open("/knowledge/b1/taxonomies?base=b1&taxonomy=g1", "admin");
    await user.click(await screen.findByRole("button", { name: "Edit taxonomy" }));
    const warning = /will no longer be able to select categories from this taxonomy/;
    expect(screen.queryByText(warning)).not.toBeInTheDocument();
    await pick(user, "Entity types", "Service");
    expect(screen.getByText(warning)).toBeVisible();
  });

  it("counts and deletes a category with those under it, and not one that only begins alike", async () => {
    const user = userEvent.setup();
    const taxonomy = taxonomies(3, tree("g1", "Work", [], ["Roofs", "Roofs / Flat", "Roofs2"]));
    serve({ "GET /structure": { bases: [shop(taxonomy)] }, "PATCH /b1/taxonomy": taxonomy });
    open("/knowledge/b1/taxonomies?base=b1&taxonomy=g1", "admin");
    await user.click(await screen.findByRole("button", { name: "Delete Roofs" }));
    expect(screen.getByText("This removes the category and its subcategories (2 in total).")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Delete category" }));
    await waitFor(() => expect(sent("PATCH", "/b1/taxonomy")).toEqual([
      { revision: 3, kind: "category", group_id: "g1", name: "Roofs", operation: "delete" },
    ]));
  });

  it("does not offer to delete a type that a taxonomy names", async () => {
    const user = userEvent.setup();
    serve({ "GET /structure": { bases: [shop(taxonomies(1, tree("g1", "Work", ["t1"])))] } });
    open("/knowledge/types", "admin");
    await user.click(await screen.findByRole("button", { name: "Delete type Service" }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText(/Remove this type from its taxonomies/)).toBeVisible();
    expect(within(dialog).queryByRole("button", { name: "Delete type" })).not.toBeInTheDocument();
  });
});

describe("who may do what", () => {
  it.each(["/knowledge/types", "/knowledge/taxonomies", "/knowledge/review", "/knowledge/unanswered", "/knowledge/b1/types/t1"])("sends an operator from %s to the bases", async (path) => {
    serve({ "GET ": basesView(false), "GET /computed-links?status=waiting": { sets: [] } });
    const router = open(path, "operator");
    await waitFor(() => expect(router.state.location.pathname).toBe("/knowledge"));
  });

  it("shows an administrator the way to the tags of a base without any", async () => {
    serve({ "GET /b1": shop(taxonomies(1)), "GET ": basesView(true) });
    open("/knowledge/b1/cards/new", "admin");
    await waitFor(() => expect(screen.getByRole("link", { name: /Open Taxonomies/ })).toHaveAttribute("href", "/knowledge/b1/taxonomies"));
  });

  it("tells everybody else who adds tags", async () => {
    serve({ "GET /b1": shop(taxonomies(1)), "GET ": basesView(false) });
    open("/knowledge/b1/cards/new", "operator");
    await waitFor(() => expect(screen.getByText("An administrator adds tags and categories.")).toBeVisible());
    expect(screen.queryByRole("link", { name: /Open Taxonomies/ })).not.toBeInTheDocument();
  });
});

describe("lists", () => {
  it("publishes the drafts as they were listed, and names the one that failed", async () => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    const waiting = (id: string, first_title: string, revision: number) => ({ id, base_id: "b1", base_name: "Services", status: "submitted", revision, author: "jonas", arrived_via: "web", comment: "", updated_at: "2026-12-22T09:00:00Z", card_count: 1, first_title, gone_count: 0 });
    serve({
      "GET ": basesView(true),
      "GET /review": { drafts: [waiting("d1", "Parking", 2), waiting("d2", "Breakfast", 7)], reports: [] },
      "POST /b1/drafts/d1/publish": () => { throw refused(403, "knowledge_permission_missing"); },
      "POST /b1/drafts/d2/publish": { cards: [] },
    });
    open("/knowledge/review", "admin");
    await user.click(await screen.findByRole("checkbox", { name: "Select Parking" }));
    await user.click(screen.getByRole("checkbox", { name: "Select Breakfast" }));
    await user.click(screen.getByRole("button", { name: /^Publish selected/ }));
    const question = await screen.findByRole("alertdialog");
    await user.click(within(question).getByRole("button", { name: /^Publish/ }));
    await waitFor(() => expect(screen.getByText("Parking: Your role does not allow this.")).toBeVisible());
    expect(sent("POST", "/b1/drafts/d1/publish")).toEqual([{ expected_revision: 2 }]);
    expect(sent("POST", "/b1/drafts/d2/publish")).toEqual([{ expected_revision: 7 }]);
  });

  it("returns to a page that exists after the last question of the last one is dismissed", async () => {
    const user = userEvent.setup();
    const question = (id: string) => ({ id, question: `Question ${id}`, times: 1, last_asked_at: "2026-12-22T09:00:00Z" });
    let total = 21;
    serve({
      "GET ": basesView(true),
      "GET /unanswered?page=1&per_page=20": () => ({ total, questions: [question("1")] }),
      "GET /unanswered?page=2&per_page=20": () => ({ total, questions: total > 20 ? [question("21")] : [] }),
      "DELETE /unanswered/21": () => { total = 20; return {}; },
    });
    open("/knowledge/unanswered", "admin");
    await user.click(await screen.findByRole("button", { name: /next page/i }));
    const row = await screen.findByRole("row", { name: /Question 21/ });
    await user.click(within(row).getByRole("button", { name: "Dismiss" }));
    await waitFor(() => expect(screen.getByRole("row", { name: /Question 1/ })).toBeVisible());
  });

  it("does not speak of filters when there is nothing yet", async () => {
    serve({ "GET /structure": { bases: [] } });
    open("/knowledge/types", "admin");
    await waitFor(() => expect(screen.getByText("No knowledge bases yet")).toBeVisible());
    expect(screen.queryByText("No matching entries")).not.toBeInTheDocument();
  });
});

it("leaves the person in the list of bases after choosing one", async () => {
  const user = userEvent.setup();
  serve({ "GET ": basesView(false) });
  render(<QueryClientProvider client={new QueryClient()}><MemoryRouter>
    <GlobalKnowledgeSearch initial="" onOpen={vi.fn()} />
  </MemoryRouter></QueryClientProvider>);
  expect(screen.getByRole("searchbox")).toHaveFocus();
  const scope = screen.getByRole("combobox", { name: "Knowledge base" });
  await user.selectOptions(scope, await screen.findByRole("option", { name: "Services" }));
  await waitFor(() => expect(scope).toHaveValue("b1"));
  expect(screen.getByRole("searchbox")).not.toHaveFocus();
});

import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent, { type UserEvent } from "@testing-library/user-event";

import { fetchJson } from "@/lib/http/client";
import { HttpError } from "@/lib/http/errors";
import type { CardType, FieldKind, Taxonomies, TypeField } from "@/pages/knowledge-base/api";
import { toTypeDraft, toTypeInput } from "@/pages/knowledge-base/type-editor-model";
import { base, basesView, card, content, open, sent, serve } from "@/test/knowledge-base";

vi.mock("@/lib/http/client", async (original) => ({ ...(await original<object>()), fetchJson: vi.fn() }));

const INPUTS: Partial<Record<FieldKind, Pick<TypeField, "form_kind" | "widget" | "filter_type">>> = {
  text: { form_kind: "string", widget: "text", filter_type: "search" },
  number: { form_kind: "number", widget: "number", filter_type: "number_range" },
  date: { form_kind: "string", widget: "date", filter_type: "date_range" },
  yes_no: { form_kind: "boolean", widget: "true_false", filter_type: "boolean" },
  choice: { form_kind: "select", widget: "select", filter_type: "choice_multi" },
};
const field = (key: string, label: string, kind: FieldKind = "text", more: Partial<TypeField> = {}): TypeField => {
  const input = { form_kind: "string", widget: "text", filter_type: "" as const, ...INPUTS[kind] };
  return { key, label, kind, required: false, options: [], fields: [], search: true, meaning: true, filter: true, sort: true, import_key: false, column: true, ...input, ...more };
};
const cardType = (id: string, name: string, fields: TypeField[], more: Partial<CardType> = {}): CardType => {
  const names = fields.map((item) => `f.${item.key}`);
  return { id, name, revision: 4, card_count: 2, fields, list: { columns: names, filters: ["category", ...names], sort: "title", chosen: false }, removed_fields: [], ...more };
};
const rules = (["text", "number", "date", "choice"] as FieldKind[]).map((kind) => ({
  kind,
  filter: true,
  sort: true,
  column: true,
  search: kind === "text" || kind === "choice",
  meaning: kind === "text" || kind === "choice",
  filter_default: kind !== "text",
  sort_default: kind === "number" || kind === "date",
}));
const supplier = cardType("t1", "Supplier", [field("city", "City"), field("contract_end", "Contract end", "date"), field("contact", "Contact", "text", { required: true })]);
const product = cardType("t2", "Product", [field("price", "Price", "number"), field("matt", "Matt", "yes_no")]);
const typed = { ...base, categories: [{ name: "Paints", cards: 1250 }, { name: "Paints / For metal", cards: 400 }], tags: [{ name: "sale", cards: 9 }], more_tags: 700, types: [supplier, product], field_kinds: rules };

beforeEach(() => {
  vi.mocked(fetchJson).mockReset();
  sessionStorage.clear();
  localStorage.clear();
});

async function choose(user: UserEvent, select: string | RegExp, option: string | RegExp) {
  await user.click(await screen.findByRole("combobox", { name: select }));
  await user.click(await screen.findByRole("option", { name: option }));
}

const noTaxonomies: Taxonomies = { revision: 0, groups: [], tags: [] };

describe("card types", () => {
  it("only offers assigned categories and keeps common tags after a type change", async () => {
    const user = userEvent.setup();
    const taxonomy = { revision: 3, groups: [
      { id: "g1", name: "Travel", type_ids: [supplier.id], terms: ["Hotels"] },
      { id: "g2", name: "Goods", type_ids: [product.id], terms: ["Paint"] },
      { id: "g3", name: "Shared", type_ids: [supplier.id, product.id], terms: ["Local"] },
    ], tags: ["Sale"] };
    serve({ "GET /b1": { ...typed, taxonomy }, "GET ": basesView(true) });
    open("/knowledge/b1/cards/new", "admin");
    await choose(user, "Type", "Supplier");
    await user.click(screen.getByRole("combobox", { name: "Travel" }));
    await waitFor(() => expect(screen.getByRole("option", { name: "Hotels" })).toBeVisible());
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("combobox", { name: "Goods" })).not.toBeInTheDocument();
    await choose(user, "Shared", "Local");
    await user.keyboard("{Escape}");
    await choose(user, "Tags", "Sale");
    await user.keyboard("{Escape}");
    await choose(user, "Type", "Product");
    await choose(user, "Goods", "Paint");
    expect(screen.queryByRole("combobox", { name: "Travel" })).not.toBeInTheDocument();
    // A choice in one taxonomy leaves the choices in the others.
    expect(screen.getByRole("button", { name: "Remove Paint" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Remove Local" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Remove Sale" })).toBeVisible();
  });

  it("offers only the assigned tree of a service and keeps the category picker usable after selection", async () => {
    const user = userEvent.setup();
    const service = cardType("s", "Service", []);
    const taxonomy = { revision: 3, groups: [
      { id: "g1", name: "Service categories", type_ids: [service.id], terms: ["Local", "Local / Pickup"] },
      { id: "g2", name: "Products", type_ids: [product.id], terms: ["Paint"] },
    ], tags: [] };
    serve({ "GET /b1": { ...base, types: [service, product], taxonomy }, "GET ": basesView(true) });
    open("/knowledge/b1/cards/new", "admin");
    await waitFor(() => expect(screen.getByText("Choose a type to select from: Service categories, Products")).toBeVisible());
    expect(screen.queryByRole("combobox", { name: "Service categories" })).not.toBeInTheDocument();
    await choose(user, "Type", "Service");
    expect(screen.queryByText(/Choose a type to select from/)).not.toBeInTheDocument();
    const picker = screen.getByRole("combobox", { name: "Service categories" });
    await user.click(picker);
    expect(screen.queryByRole("option", { name: /Paint/ })).not.toBeInTheDocument();
    const entries = await screen.findAllByRole("option");
    expect(entries.map(entry => entry.textContent)).toEqual(["Local", "Local / Pickup"]);
    await user.click(entries[0]);
    await user.type(picker, "Pickup");
    await user.click(await screen.findByRole("option", { name: /Pickup/ }));
    expect(screen.getByRole("button", { name: "Remove Local" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Remove Local / Pickup" })).toBeVisible();
  });

  it("lists one row per taxonomy, then shows only its entries and keeps the list search", async () => {
    const user = userEvent.setup();
    const taxonomy = { revision: 3, groups: [{ id: "g1", name: "Travel", type_ids: [supplier.id], terms: ["Hotels", "Hotels / Europe"] }], tags: [] };
    serve({ "GET /structure": { bases: [{ ...typed, taxonomy }, { ...base, id: "b2", name: "Stock", taxonomy: { revision: 4, groups: [], tags: ["Sale"] } }] } });
    open("/knowledge/taxonomies", "admin");
    const table = await screen.findByRole("table", { name: "Taxonomies" });
    expect(within(table).getByRole("row", { name: /Travel.*Services.*Tree.*Supplier.*2/ })).toBeVisible();
    const tags = within(table).getByRole("row", { name: /Tags.*Stock.*Flat list.*All types.*1/ });
    const unused = within(table).getByRole("row", { name: /Tags.*Services.*Flat list.*All types.*0/ });
    expect(within(table).getAllByRole("row").slice(-2)).toEqual([tags, unused]);
    expect(within(table).queryByText("Hotels")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /New category|New tag/ })).not.toBeInTheDocument();
    await user.click(within(tags).getByRole("link", { name: "Tags" }));
    expect(screen.getByText("Sale")).toBeVisible();
    expect(screen.getByRole("button", { name: "New tag" })).toBeVisible();
    expect(screen.queryByRole("columnheader", { name: "Parent category" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("link", { name: "Taxonomies" }));
    await user.type(screen.getByRole("searchbox", { name: "Search by name" }), "TRAV");
    expect(screen.queryByText("Stock")).not.toBeInTheDocument();
    await user.click(screen.getByRole("link", { name: "Travel" }));
    expect(screen.getByRole("row", { name: "Europe Hotels" })).toBeVisible();
    expect(screen.queryByText("Sale")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Rename Hotels" }));
    expect(screen.getByLabelText("Name")).toHaveValue("Hotels");
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await user.click(screen.getByRole("link", { name: "Taxonomies" }));
    expect(screen.getByRole("searchbox")).toHaveValue("TRAV");
  });

  it("keeps the name but resets the required type selection when switching bases in one dialog", async () => {
    const user = userEvent.setup();
    const taxonomy = { revision: 2, groups: [], tags: [] };
    serve({
      "GET /structure": { bases: [{ ...typed, taxonomy }, { ...base, id: "b2", name: "Stock", taxonomy, types: [] }] },
      "PATCH /b2/taxonomy": taxonomy,
    });
    open("/knowledge/taxonomies", "admin");
    await user.click(await screen.findByRole("button", { name: "New taxonomy" }));
    const dialog = await screen.findByRole("dialog", { name: "New taxonomy" });
    await user.type(within(dialog).getByRole("textbox", { name: "Name" }), "Service categories");
    const save = within(dialog).getByRole("button", { name: "Save" });
    expect(save).toBeDisabled();
    await choose(user, "Knowledge base", "Services");
    expect(save).toBeDisabled();
    await choose(user, "Entity types", "Product");
    expect(save).toBeEnabled();
    await user.click(screen.getByRole("option", { name: "Product" }));
    expect(save).toBeDisabled();
    await user.click(screen.getByRole("option", { name: "Product" }));
    await user.keyboard("{Escape}");
    await choose(user, "Knowledge base", "Stock");
    expect(within(dialog).getByRole("textbox", { name: "Name" })).toHaveValue("Service categories");
    expect(screen.queryByRole("button", { name: "Remove Product" })).not.toBeInTheDocument();
    expect(save).toBeDisabled();
    await choose(user, "Entity types", "All types in Stock");
    await user.keyboard("{Escape}");
    await user.click(save);
    await waitFor(() => expect(sent("PATCH", "/b2/taxonomy")).toEqual([
      { revision: 2, kind: "group", name: "Service categories", type_ids: [], all_types: true },
    ]));
  });

  it("extends a taxonomy to another existing type without replacing the first", async () => {
    const user = userEvent.setup();
    const taxonomy = { revision: 3, groups: [{ id: "g1", name: "Travel", type_ids: ["t1"], terms: [] }], tags: [] };
    serve({ "GET /structure": { bases: [{ ...typed, taxonomy }] }, "PATCH /b1/taxonomy": taxonomy });
    open("/knowledge/b1/taxonomies?base=b1&taxonomy=g1", "admin");
    await user.click(await screen.findByRole("button", { name: "Edit taxonomy" }));
    expect(screen.getByRole("button", { name: "Remove Supplier" })).toBeVisible();
    const picker = screen.getByRole("combobox", { name: "Entity types" });
    await user.type(picker, "prod");
    await user.click(await screen.findByRole("option", { name: "Product" }));
    expect(picker).toHaveValue("");
    await user.keyboard("{Escape}");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(sent("PATCH", "/b1/taxonomy")).toEqual([
      { revision: 3, kind: "group", name: "Travel", group_id: "g1", type_ids: ["t1", "t2"] },
    ]));
  });

  it.each(["new", "t1"])("assigns scoped trees from the type editor (%s) in the same save", async id => {
    const user = userEvent.setup();
    const taxonomy = { revision: 8, groups: [
      { id: "all", name: "Shared", type_ids: [], terms: [] },
      { id: "own", name: "Travel", type_ids: ["t1"], terms: [] },
      { id: "another", name: "Goods", type_ids: ["t2"], terms: [] },
      { id: "both", name: "Both", type_ids: ["t1", "t2"], terms: [] },
    ], tags: [] };
    serve({ "GET /b1": { ...typed, taxonomy },
      "POST /b1/types": supplier, "PATCH /b1/types/t1": supplier });
    open("/knowledge/b1/types/" + id, "admin");
    const section = await screen.findByRole("region", { name: "Taxonomies" });
    const picker = within(section).getByRole("combobox", { name: "Taxonomies" });
    expect(screen.getByText(/Already available to all types: Shared/)).toBeVisible();
    if (id === "new") await user.type(screen.getByLabelText(/Type name/), "Tour");
    else {
      expect(screen.getByRole("button", { name: "Remove Travel" })).toBeVisible();
      await user.click(screen.getByRole("button", { name: "Remove Both" }));
    }
    await user.click(picker);
    await user.click(await screen.findByRole("option", { name: "Goods" }));
    await user.keyboard("{Escape}");
    await user.click(screen.getByRole("button", { name: "Save type" }));
    await waitFor(() => expect(id === "new" ? sent("POST", "/b1/types") : sent("PATCH", "/b1/types/t1")).toMatchObject([
      { taxonomies: [{ base_id: "b1", revision: 8, ids: id === "new" ? ["another"] : ["own", "another"] }] },
    ]));
    expect(sent("PATCH", "/b1/taxonomy")).toEqual([]);
  });

  it("requires confirmation before limiting a shared taxonomy to the first type", async () => {
    const user = userEvent.setup();
    const taxonomy = { revision: 5, groups: [{ id: "g1", name: "Service categories", type_ids: [], terms: ["Local"] }], tags: [] };
    const services = { ...base, field_kinds: rules, types: [], taxonomy };
    serve({ "GET /b1": services, "POST /b1/types": cardType("s", "Service", []) });
    open("/knowledge/b1/types/new", "admin");
    await user.type(await screen.findByLabelText(/Type name/), "Service");
    await choose(user, "Taxonomies", /^Service categories/);
    await user.keyboard("{Escape}");
    await user.click(screen.getByRole("button", { name: "Save type" }));
    const confirmation = await screen.findByRole("alertdialog");
    expect(within(confirmation).getByText("Service categories")).toBeVisible();
    await user.click(within(confirmation).getByRole("button", { name: "Cancel" }));
    expect(sent("POST", "/b1/types")).toEqual([]);
    await user.click(screen.getByRole("button", { name: "Save type" }));
    await user.click(screen.getByRole("button", { name: "Limit and save" }));
    await waitFor(() => expect(sent("POST", "/b1/types")).toMatchObject([
      { name: "Service", taxonomies: [{ base_id: "b1", revision: 5, ids: ["g1"], restrict_ids: ["g1"] }] },
    ]));
  });

  it("says where to create a taxonomy and offers it on return, with what was typed kept", async () => {
    const user = userEvent.setup();
    const none: Taxonomies = { revision: 0, groups: [{ id: "default", name: "", type_ids: [], terms: [] }], tags: [] };
    const made: Taxonomies = { revision: 1, groups: [{ id: "g1", name: "Service categories", type_ids: ["t2"], terms: [] }], tags: [] };
    let taxonomy = none;
    serve({ "GET /b1": () => ({ ...typed, taxonomy }), "PATCH /b1/types/t1": supplier });
    open("/knowledge/b1/types/t1", "admin");
    const section = await screen.findByRole("region", { name: "Taxonomies" });
    expect(within(section).getByRole("link", { name: /Open Taxonomies/ })).toHaveAttribute("href", "/knowledge/b1/taxonomies");
    await user.type(screen.getByLabelText(/Type name/), "s");
    taxonomy = made;
    window.dispatchEvent(new Event("visibilitychange"));
    await choose(user, "Taxonomies", "Service categories");
    await user.keyboard("{Escape}");
    await user.click(screen.getByRole("button", { name: "Save type" }));
    await waitFor(() => expect(sent("PATCH", "/b1/types/t1")).toMatchObject([{ name: "Suppliers", taxonomies: [{ base_id: "b1", revision: 1, ids: ["g1"] }] }]));
  });

  it("shows in the list which taxonomies each type uses", async () => {
    const taxonomy = { revision: 1, groups: [
      { id: "g1", name: "Travel", type_ids: ["t1"], terms: [] }, { id: "g2", name: "Regions", type_ids: [], terms: [] },
    ], tags: [] };
    serve({ "GET /structure": { bases: [{ ...typed, taxonomy }] } });
    open("/knowledge/types", "admin");
    await waitFor(() => expect(screen.getByRole("row", { name: /Supplier.*Travel, Regions/ })).toBeVisible());
    expect(screen.queryByRole("row", { name: /Product.*Travel/ })).not.toBeInTheDocument();
  });

  it("opens a newly created tree and adds its first category in the right group", async () => {
    const user = userEvent.setup();
    const first = { id: "default", name: "", terms: ["Other"], type_ids: [] };
    const second = { id: "product", name: "Product categories", terms: [], type_ids: ["t2"] };
    const created = { revision: 4, groups: [first, second], tags: [] };
    let taxonomy: Taxonomies = { ...created, revision: 3, groups: [first] };
    serve({
      "GET /structure": () => ({ bases: [{ ...typed, taxonomy }] }),
      "PATCH /b1/taxonomy": () => { taxonomy = created; return created; },
    });
    open("/knowledge/taxonomies", "admin");
    await user.click(await screen.findByRole("button", { name: "New taxonomy" }));
    await user.type(screen.getByRole("textbox", { name: "Name" }), second.name);
    await choose(user, "Entity types", "Product");
    await user.keyboard("{Escape}");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.getByRole("heading", { name: second.name })).toBeVisible());
    expect(screen.getByText("No categories yet")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "New category" }));
    expect(screen.queryByRole("combobox", { name: "Taxonomy" })).not.toBeInTheDocument();
    await user.type(screen.getByRole("textbox", { name: "Name" }), "Paints");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(sent("PATCH", "/b1/taxonomy")).toEqual([
      { revision: 3, kind: "group", name: second.name, type_ids: ["t2"] },
      { revision: 4, kind: "category", name: "Paints", group_id: "product" },
    ]));
  });

  it("adds a child directly under the selected parent and keeps it in its tree", async () => {
    const user = userEvent.setup();
    const taxonomy = { revision: 5, groups: [{ id: "g1", name: "Travel", type_ids: [], terms: ["Hotels"] }], tags: [] };
    serve({ "GET /structure": { bases: [{ ...typed, taxonomy }] }, "PATCH /b1/taxonomy": taxonomy });
    open("/knowledge/b1/taxonomies?base=b1&taxonomy=g1", "admin");
    await user.click(await screen.findByRole("button", { name: "Add subcategory under Hotels" }));
    await user.type(screen.getByRole("textbox", { name: "Name" }), "Italy");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(sent("PATCH", "/b1/taxonomy")).toEqual([{ revision: 5, kind: "category", name: "Hotels / Italy", group_id: "g1" }]));
  });

  it("distinguishes a base with no types from a search with no results", async () => {
    const user = userEvent.setup();
    serve({ "GET /structure": { bases: [{ ...base, taxonomy: noTaxonomies, types: [] }, { ...base, taxonomy: noTaxonomies, id: "b2", name: "Stock", types: [product] }] } });
    open("/knowledge/b1/types", "admin");
    await waitFor(() => expect(screen.getByText("No entity types in Services yet")).toBeVisible());
    expect(screen.getByRole("link", { name: "Taxonomies" })).toHaveAttribute("href", "/knowledge/b1/taxonomies");
    expect(screen.queryByText("No matching entries")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Clear all" }));
    await user.type(await screen.findByRole("searchbox"), "unknown");
    await waitFor(() => expect(screen.getByText("No matching entries")).toBeVisible());
  });

  it("links each type to its own base and chooses a destination only on creation", async () => {
    const user = userEvent.setup();
    serve({ "GET /structure": { bases: [{ ...base, taxonomy: noTaxonomies, types: [supplier] }, { ...base, taxonomy: noTaxonomies, id: "b2", name: "Stock", types: [product] }] } });
    const router = open("/knowledge/types", "admin");
    await waitFor(() => expect(screen.getByRole("link", { name: "Supplier" })).toHaveAttribute("href", "/knowledge/b1/types/t1"));
    expect(screen.getByRole("link", { name: "Product" })).toHaveAttribute("href", "/knowledge/b2/types/t2");
    await user.type(screen.getByRole("searchbox", { name: "Search by name" }), "prod");
    expect(screen.queryByText("Supplier")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "New type" }));
    await choose(user, "Knowledge base", "Stock");
    await waitFor(() => expect(router.state.location.pathname).toBe("/knowledge/b2/types/new"));
  });

  it("filters whole trees by structure and explicit assignment even without entries", async () => {
    const user = userEvent.setup();
    const taxonomy = { revision: 1, groups: [
      { id: "default", name: "", terms: ["Hotels"], type_ids: [] },
      { id: "goods", name: "Goods", terms: ["Paints"], type_ids: ["t2"] },
      { id: "g1", name: "Travel", terms: [], type_ids: ["t1"] },
    ], tags: ["Promo"] };
    serve({ "GET /structure": { bases: [{ ...typed, taxonomy }] } });
    open("/knowledge/taxonomies", "admin");
    await screen.findByRole("link", { name: "Categories" });
    await user.click(screen.getByRole("button", { name: "Add filter" }));
    await user.click(screen.getByRole("menuitem", { name: "Structure" }));
    expect(screen.getByRole("menuitem", { name: "Flat list" })).toBeVisible();
    await user.click(screen.getByRole("menuitem", { name: "Tree" }));
    expect(screen.queryByText("Tags")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Add filter" }));
    await user.click(screen.getByRole("menuitem", { name: "Entity types" }));
    await user.click(screen.getByRole("menuitem", { name: "Supplier" }));
    expect(screen.getByText("Categories")).toBeVisible();
    expect(screen.getByText("Travel")).toBeVisible();
    expect(screen.queryByText("Goods")).not.toBeInTheDocument();
  });

  it("assigns multiple types to a taxonomy without cards or categories", async () => {
    const user = userEvent.setup();
    const taxonomy = { revision: 3, groups: [{ id: "g1", name: "Travel", type_ids: [], terms: [] }], tags: [] };
    const types = [supplier, product].map(type => ({ ...type, card_count: 0 }));
    serve({ "GET /structure": { bases: [{ ...typed, types, taxonomy }] }, "PATCH /b1/taxonomy": taxonomy });
    open("/knowledge/taxonomies", "admin");
    const row = await screen.findByRole("row", { name: /Travel.*All types/ });
    await user.click(within(row).getByRole("button", { name: "All types in Services" }));
    expect(screen.getByRole("button", { name: "Remove All types in Services" })).toBeVisible();
    await choose(user, "Entity types", "Supplier");
    expect(screen.queryByRole("button", { name: "Remove All types in Services" })).not.toBeInTheDocument();
    await user.click(await screen.findByRole("option", { name: "Product" }));
    await user.keyboard("{Escape}");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(sent("PATCH", "/b1/taxonomy")).toEqual([{ revision: 3, kind: "group", name: "Travel", group_id: "g1", type_ids: ["t1", "t2"] }]));
  });

  it("offers the types of every base to a taxonomy, and tells apart those of one name", async () => {
    const user = userEvent.setup();
    const taxonomy = { revision: 3, groups: [{ id: "g1", name: "Travel", type_ids: ["t1"], terms: [] }], tags: [] };
    const stock = { ...base, id: "b2", name: "Stock", types: [product], taxonomy: { revision: 1, groups: [], tags: [] } };
    const archive = { ...stock, id: "b3", name: "Archive", types: [{ ...product, id: "t3" }] };
    serve({ "GET /structure": { bases: [stock, archive, { ...typed, types: [supplier], taxonomy }] }, "PATCH /b1/taxonomy": taxonomy });
    open("/knowledge/taxonomies", "admin");
    const row = await screen.findByRole("row", { name: /Travel.*Supplier/ });
    await user.click(within(row).getByRole("button", { name: "Supplier" }));
    await user.click(screen.getByRole("combobox", { name: "Entity types" }));
    const offered = await screen.findAllByRole("option");
    expect(offered.map((option) => option.textContent)).toEqual(["All types", "All types in Services", "Supplier", "Product · Stock", "Product · Archive"]);
    await user.click(offered[3]);
    expect(screen.getByText("Product · Stock", { selector: ".fs-multi-chip-label" })).toBeVisible();
    await user.keyboard("{Escape}");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(sent("PATCH", "/b1/taxonomy")).toEqual([
      { revision: 3, kind: "group", name: "Travel", group_id: "g1", type_ids: ["t1", "t2"] },
    ]));
  });

  it("keeps one choice of all types, of one base, or of its types", async () => {
    const user = userEvent.setup();
    const taxonomy = { revision: 3, groups: [{ id: "g1", name: "Travel", type_ids: ["t1", "t2"], terms: [] }], tags: [] };
    const stock = { ...base, id: "b2", name: "Stock", types: [product], taxonomy: { revision: 1, groups: [], tags: [] } };
    serve({ "GET /structure": { bases: [{ ...typed, types: [supplier], taxonomy }, stock] }, "PATCH /b1/taxonomy": taxonomy });
    open("/knowledge/b1/taxonomies?base=b1&taxonomy=g1", "admin");
    await user.click(await screen.findByRole("button", { name: "Edit taxonomy" }));
    const chosen = () => screen.getAllByRole("button", { name: /^Remove / }).map((item) => item.getAttribute("aria-label"));
    // The types of the other base stay beside "all types" of this one.
    await choose(user, "Entity types", "All types in Services");
    expect(chosen()).toEqual(["Remove Product · Stock", "Remove All types in Services"]);
    await user.click(screen.getByRole("option", { name: "Supplier" }));
    expect(chosen()).toEqual(["Remove Product · Stock", "Remove Supplier"]);
    await user.click(screen.getByRole("option", { name: "All types" }));
    expect(chosen()).toEqual(["Remove All types"]);
    await user.keyboard("{Escape}");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(sent("PATCH", "/b1/taxonomy")).toEqual([
      { revision: 3, kind: "group", name: "Travel", group_id: "g1", type_ids: [], all_bases: true },
    ]));
  });

  it("offers the taxonomies of every base to a type and saves each for its own base", async () => {
    const user = userEvent.setup();
    const own = { revision: 3, groups: [{ id: "g1", name: "Travel", type_ids: ["t1"], terms: [] }], tags: [] };
    const other = { revision: 7, groups: [
      { id: "g1", name: "Regions", type_ids: ["t9"], terms: ["Rome"] },
      { id: "default", name: "", type_ids: [], terms: ["Paint"] },
      { id: "g3", name: "Everywhere", type_ids: [], all_bases: true, terms: [] },
    ], tags: [] };
    serve({
      "GET /b1": { ...typed, taxonomy: own },
      "GET /structure": { bases: [{ ...base, id: "b2", name: "Stock", taxonomy: other }, { ...typed, taxonomy: own }, { ...base, id: "b3", name: "Bought", read_only: true, taxonomy: other }] },
      "PATCH /b1/types/t1": supplier,
    });
    open("/knowledge/b1/types/t1", "admin");
    await user.click(await screen.findByRole("combobox", { name: "Taxonomies" }));
    await waitFor(() => expect(screen.getAllByRole("option").map((option) => option.textContent)).toEqual([
      "Travel", "Regions · Stock", "Categories · Stock", "Everywhere · Stock · All types",
    ]));
    await user.click(screen.getByRole("option", { name: /^Regions/ }));
    await user.click(screen.getByRole("option", { name: /^Categories/ }));
    // Every base may have "Categories": what is chosen says whose they are.
    expect(screen.getByText("Categories · Stock", { selector: ".fs-multi-chip-label" })).toBeVisible();
    expect(screen.getByText(/^Already available to all types: Everywhere · Stock\./)).toBeVisible();
    await user.keyboard("{Escape}");
    await user.click(screen.getByRole("button", { name: "Save type" }));
    await waitFor(() => expect(sent("PATCH", "/b1/types/t1")[0].taxonomies).toEqual([
      { base_id: "b2", revision: 7, ids: ["g1", "default"] },
    ]));
  });

  it("shows on the page of a base the taxonomies its types take from other bases", async () => {
    const shared = { revision: 1, groups: [{ id: "g1", name: "Regions", type_ids: ["t1"], terms: [] }, { id: "g2", name: "Paints", type_ids: [], terms: [] }], tags: [] };
    serve({ "GET /structure": { bases: [{ ...typed, taxonomy: { revision: 0, groups: [], tags: [] } }, { ...base, id: "b2", name: "Stock", taxonomy: shared }] } });
    open("/knowledge/b1/taxonomies", "admin");
    await waitFor(() => expect(screen.getByRole("row", { name: /Regions.*Stock.*Supplier · Services/ })).toBeVisible());
    expect(screen.queryByText("Paints")).not.toBeInTheDocument();
  });

  it("gives a new card the only type of the base, with its fields and taxonomies", async () => {
    const taxonomy = { revision: 3, groups: [{ id: "g1", name: "Service categories", type_ids: ["t1"], terms: ["Top level"] }], tags: [] };
    serve({ "GET /b1": { ...typed, types: [supplier], taxonomy }, "GET ": basesView(true) });
    const router = open("/knowledge/b1/cards/new", "admin");
    await waitFor(() => expect(screen.getByRole("combobox", { name: "Service categories" })).toBeVisible());
    expect(screen.getByRole("combobox", { name: "Type" })).toHaveTextContent("Supplier");
    expect(screen.getByLabelText(/City/)).toBeVisible();
    // Nothing was typed, so nothing is lost by leaving.
    await act(async () => { await router.navigate("/knowledge"); });
    expect(router.state.location.pathname).toBe("/knowledge");
  });

  it("moves an existing branch to another taxonomy", async () => {
    const user = userEvent.setup();
    const taxonomy = { revision: 4, groups: [
      { id: "default", name: "", type_ids: [], terms: ["Hotels", "Hotels / Europe"] },
      { id: "g1", name: "Travel", type_ids: ["t1"], terms: [] },
    ], tags: [] };
    serve({ "GET /structure": { bases: [{ ...typed, taxonomy }] }, "PATCH /b1/taxonomy": taxonomy });
    open("/knowledge/taxonomies", "admin");
    await user.click(await screen.findByRole("link", { name: "Categories" }));
    await user.click(await screen.findByRole("button", { name: "Rename Hotels" }));
    await choose(user, "Taxonomy", "Travel");
    expect(screen.getByText("Entity types for this taxonomy: Supplier")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(sent("PATCH", "/b1/taxonomy")).toEqual([{ revision: 4, kind: "category", name: "Hotels", old: "Hotels", group_id: "default", target_group_id: "g1" }]));
  });

  it("distinguishes deleting one branch from deleting the whole taxonomy", async () => {
    const user = userEvent.setup();
    const taxonomy = { revision: 3, groups: [{ id: "g1", name: "Travel", type_ids: [], terms: ["Hotels", "Tours"] }], tags: [] };
    serve({ "GET /structure": { bases: [{ ...typed, taxonomy }] }, "PATCH /b1/taxonomy": taxonomy });
    open("/knowledge/taxonomies", "admin");
    await user.click(await screen.findByRole("link", { name: "Travel" }));
    const remove = await screen.findByRole("button", { name: "Delete Hotels" });
    await user.hover(remove);
    const tooltip = screen.getByRole("tooltip");
    expect(tooltip).toHaveTextContent("Delete Hotels");
    expect(screen.getByRole("table")).not.toContainElement(tooltip);
    await user.click(remove);
    expect(screen.getByRole("button", { name: "Delete category" })).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(sent("PATCH", "/b1/taxonomy")).toEqual([]);
    await user.click(screen.getByRole("button", { name: "Edit taxonomy" }));
    await user.click(screen.getByRole("button", { name: "Delete taxonomy" }));
    expect(screen.getByText("This removes the taxonomy and all its categories (2).")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Delete taxonomy" }));
    await waitFor(() => expect(sent("PATCH", "/b1/taxonomy")).toEqual([{ revision: 3, kind: "group", name: "Travel", group_id: "g1", operation: "delete" }]));
  });

  it("shows why a used type cannot be deleted in the editor", async () => {
    const user = userEvent.setup();
    serve({ "GET /b1": typed });
    open("/knowledge/b1/types/t1", "admin");
    await user.click(await screen.findByRole("button", { name: "Delete type" }));
    expect(screen.getByText(/Published cards using this type: 2/)).toBeVisible();
    expect(screen.getByRole("link", { name: "Open the cards" })).toHaveAttribute("href", "/knowledge/b1");
    expect(sent("DELETE", "/b1/types/t1")).toHaveLength(0);
  });

  it("requires confirmation before deleting an unused type from the table", async () => {
    const user = userEvent.setup();
    serve({ "GET /structure": { bases: [{ ...base, taxonomy: noTaxonomies, types: [{ ...product, card_count: 0 }] }] }, "DELETE /b1/types/t2": {} });
    open("/knowledge/types", "admin");
    const remove = await screen.findByRole("button", { name: "Delete type Product" });
    await user.hover(remove);
    const tooltip = screen.getByRole("tooltip");
    expect(tooltip).toHaveTextContent("Delete type Product");
    expect(screen.getByRole("table")).not.toContainElement(tooltip);
    await user.click(remove);
    expect(sent("DELETE", "/b1/types/t2")).toHaveLength(0);
    const dialog = screen.getByRole("alertdialog");
    await user.click(within(dialog).getByRole("button", { name: "Delete type" }));
    await waitFor(() => expect(sent("DELETE", "/b1/types/t2")).toHaveLength(1));
  });

  it("creates a category in the selected base using the displayed taxonomy revision", async () => {
    const user = userEvent.setup();
    const taxonomy = { revision: 7, groups: [{ id: "group1", name: "Travel", type_ids: [supplier.id], terms: [] }], tags: [] };
    serve({ "GET /structure": { bases: [{ ...typed, taxonomy }] }, "PATCH /b1/taxonomy": taxonomy });
    const router = open("/knowledge/taxonomies", "admin");
    await user.click(await screen.findByRole("link", { name: "Travel" }));
    await user.click(await screen.findByRole("button", { name: "New category" }));
    expect(router.state.location.pathname).toBe("/knowledge/taxonomies");
    await user.type(screen.getByRole("textbox", { name: "Name" }), "Hotels");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(sent("PATCH", "/b1/taxonomy")).toEqual([{ revision: 7, kind: "category", name: "Hotels", group_id: "group1" }]));
  });

  it("creates a type from names and kinds, and leaves the list alone", async () => {
    const user = userEvent.setup();
    serve({ "GET /b1": { ...base, field_kinds: rules }, "GET ": basesView(true), "POST /b1/types": supplier });
    const router = open("/knowledge/b1/types/new", "admin");
    await user.type(await screen.findByLabelText(/Type name/), "Supplier");
    await user.click(screen.getByRole("button", { name: "Add a field" }));
    await user.type(screen.getByLabelText("Field name"), "City");
    await user.click(screen.getByRole("button", { name: "Add a field" }));
    const [last] = screen.getAllByLabelText("Field name").slice(-1);
    await user.type(last, "Contract end");
    await user.click(screen.getAllByRole("combobox", { name: "What goes in" }).slice(-1)[0]);
    await user.click(await screen.findByRole("option", { name: "Date" }));
    // The first view speaks of names and content, not of keys and indexes.
    expect(screen.queryByText(/index|jsonb/i)).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Save type" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/knowledge/b1/types"));
    const [body] = sent("POST", "/b1/types");
    expect(body).toMatchObject({ name: "Supplier", list: null });
    expect(body.fields.map((item: TypeField) => [item.key, item.kind, item.search, item.filter])).toEqual([
      ["city", "text", true, false],
      ["contract_end", "date", false, true],
    ]);
  });

  it("warns once, with the fields and the cards, before values are hidden", async () => {
    const user = userEvent.setup();
    serve({
      "GET /b1": typed,
      "GET ": basesView(true),
      "PATCH /b1/types/t1": (body: { confirmed?: boolean }) => {
        if (body.confirmed) return supplier;
        throw new HttpError({ status: 409, url: "", payload: { code: "knowledge_type_hides_values", cards: 2, fields: [{ key: "city", label: "City", cards: 2 }] } });
      },
    });
    const router = open("/knowledge/b1/types/t1", "admin");
    await user.click(await screen.findByRole("button", { name: /^City/ }));
    await user.click(screen.getAllByRole("button", { name: "Remove field" })[0]);
    expect(screen.getByRole("button", { name: "Bring back City" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Save type" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByText("City: 2 cards")).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Hide the values" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/knowledge/b1/types"));
    const [asked, confirmed] = sent("PATCH", "/b1/types/t1");
    expect([asked.revision, asked.confirmed, confirmed.confirmed]).toEqual([4, undefined, true]);
    expect(confirmed.fields.map((item: TypeField) => item.key)).toEqual(["contract_end", "contact"]);
  });

  it("names the field the server refused", async () => {
    const user = userEvent.setup();
    serve({
      "GET /b1": typed,
      "GET ": basesView(true),
      "PATCH /b1/types/t1": () => {
        throw new HttpError({ status: 400, url: "", payload: { code: "knowledge_type_invalid", errors: [{ path: "fields[0].kind", code: "in_use", message: "" }] } });
      },
    });
    open("/knowledge/b1/types/t1", "admin");
    await user.click(await screen.findByRole("button", { name: "Save type" }));
    await waitFor(() => expect(screen.getByText("Check this")).toBeInTheDocument());
    expect(screen.getByText(/Cards already have values here/)).toBeInTheDocument();
  });

  it("shows a field marked as a filter in a list that was already chosen, and takes it out again", async () => {
    const user = userEvent.setup();
    const chosen = { columns: ["f.price"], filters: ["category", "f.price"], sort: "title", chosen: true };
    serve({ "GET /b1": { ...typed, types: [{ ...product, list: chosen }] }, "GET ": basesView(true), "PATCH /b1/types/t2": product });
    const router = open("/knowledge/b1/types/t2", "admin");
    await user.click(await screen.findByRole("button", { name: "Add a field" }));
    await user.type(screen.getAllByLabelText("Field name").slice(-1)[0], "Shelf");
    const filters = screen.getByRole("list", { name: "Filters" });
    expect(within(filters).queryByText("Shelf")).not.toBeInTheDocument();
    const [allowed] = screen.getAllByText("Cards can be filtered by this field").slice(-1);
    await user.click(allowed);
    expect(within(filters).getByText("Shelf")).toBeInTheDocument();
    await user.click(allowed);
    expect(within(filters).queryByText("Shelf")).not.toBeInTheDocument();
    await user.click(allowed);
    await user.click(screen.getByRole("button", { name: "Save type" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/knowledge/b1/types"));
    const [body] = sent("PATCH", "/b1/types/t2");
    expect(body.list.filters).toEqual(["category", "f.price", "f.shelf"]);
    expect(body.fields.at(-1)).toMatchObject({ key: "shelf", filter: true });
  });

  it("gives a new field a free key and lets a chosen filter work", () => {
    const draft = toTypeDraft({ ...supplier, removed_fields: [field("phone", "Phone")] });
    const added = { ...draft.fields[0], id: "new:x", key: "", label: "Phone", filter: false };
    const input = toTypeInput({ ...draft, fields: [...draft.fields, added], list: { columns: ["new:x"], filters: ["new:x", "category"], sort: "-new:x" } }, 4);
    // "phone" belongs to the hidden values of the removed field.
    expect(input.fields.at(-1)).toMatchObject({ key: "phone_2", filter: true });
    expect(input.list).toEqual({ columns: ["f.phone_2"], filters: ["f.phone_2", "category"], sort: "-f.phone_2" });
  });
});

describe("cards with a type", () => {
  it("shows each type with its own columns and filters", async () => {
    const user = userEvent.setup();
    const row = { ...card, summary: "", relations: undefined, type_id: "t2", entity_type: "Product", fields: { price: 12.5, matt: false }, title: "Iron Shield" };
    vi.mocked(fetchJson).mockImplementation(async (url) => {
      const path = String(url);
      if (path.endsWith("/b1")) return typed;
      if (path.includes("/cards?")) return path.includes("withdrawn") ? { cards: [] } : { total: 1, cards: [row], next_cursor: null };
      return path.endsWith("/drafts") ? { drafts: [] } : basesView(true);
    });
    open("/knowledge/b1", "admin");
    await choose(user, "Which cards to show", "Product");
    const table = await screen.findByRole("table", { name: "Cards" });
    await waitFor(() => expect(within(table).getByRole("columnheader", { name: /Price/ })).toBeInTheDocument());
    expect(within(table).queryByRole("columnheader", { name: /City/ })).not.toBeInTheDocument();
    // "No" is a value and is shown as one.
    expect(within(table).getByRole("cell", { name: "No" })).toBeInTheDocument();
    await choose(user, "Which cards to show", "Supplier");
    await waitFor(() => expect(within(table).getByRole("columnheader", { name: /City/ })).toBeInTheDocument());
    expect(within(table).queryByRole("columnheader", { name: /Price/ })).not.toBeInTheDocument();
    const asked = vi.mocked(fetchJson).mock.calls.map(([url]) => String(url));
    expect(asked.some((url) => url.includes("entity_type=t2"))).toBe(true);
  });

  it("asks for the cards of the chosen responsible person", async () => {
    const user = userEvent.setup();
    const types = typed.types.map((type) => ({ ...type, list: { ...type.list, filters: ["owner"] } }));
    vi.mocked(fetchJson).mockImplementation(async (url) => {
      const path = String(url);
      if (path.endsWith("/b1")) return { ...typed, types };
      if (path.includes("/cards?")) return path.includes("withdrawn") ? { cards: [] } : { total: 0, cards: [], next_cursor: null };
      return path.endsWith("/drafts") ? { drafts: [] } : basesView(true);
    });
    open("/knowledge/b1", "admin");
    await choose(user, "Which cards to show", "Product");
    await screen.findByRole("table", { name: "Cards" });
    await user.click(screen.getAllByRole("button", { name: "Add filter" }).slice(-1)[0]);
    await user.click(await screen.findByRole("menuitem", { name: "Responsible person" }));
    await user.click(screen.getByRole("menuitem", { name: "Rasa" }));
    const asked = () => vi.mocked(fetchJson).mock.calls.map(([url]) => new URLSearchParams(String(url).split("?")[1]).get("owner"));
    await waitFor(() => expect(asked()).toContain("u1"));
  });

  it("offers categories as a counted tree, and tags while one is typed", async () => {
    const user = userEvent.setup();
    vi.mocked(fetchJson).mockImplementation(async (url) => {
      const path = String(url);
      if (path.endsWith("/b1")) return typed;
      if (path.includes("/tags?")) return { tags: [{ name: "salt-proof", cards: 2 }], more_tags: 0 };
      if (path.includes("/cards?")) return path.includes("withdrawn") ? { cards: [] } : { total: 0, cards: [], next_cursor: null };
      return path.endsWith("/drafts") ? { drafts: [] } : basesView(true);
    });
    open("/knowledge/b1", "viewer");
    await screen.findByRole("table", { name: "Cards" });
    // The search above has the same filters; the last button is that of the list.
    const addFilter = () => user.click(screen.getAllByRole("button", { name: "Add filter" }).slice(-1)[0]);
    await addFilter();
    await user.click(screen.getByRole("menuitem", { name: "Category" }));
    expect(screen.getByRole("menuitem", { name: "Paints" })).toHaveTextContent("1250");
    const branch = screen.getByRole("menuitem", { name: "For metal" });
    expect(branch).toHaveTextContent("For metal400");
    await user.click(branch);
    await addFilter();
    await user.click(screen.getByRole("menuitem", { name: "Tag" }));
    await user.type(screen.getByRole("searchbox", { name: "Search tag" }), "sal");
    await user.click(await screen.findByRole("menuitemcheckbox", { name: "salt-proof" }));
    expect(screen.getByRole("menuitemcheckbox", { name: "sale" })).toHaveTextContent("9");
    const asked = () => vi.mocked(fetchJson).mock.calls.map(([url]) => decodeURIComponent(String(url)).replaceAll("+", " "));
    await waitFor(() => expect(asked().some((url) => url.includes("category=Paints / For metal") && url.includes("tag=salt-proof"))).toBe(true));
  });

  it("sends zero and no as values and clears what was emptied", async () => {
    const user = userEvent.setup();
    const filled = { ...content, type_id: "t2", entity_type: "Product", fields: { price: 5, matt: true } };
    serve({
      "GET /b1": typed,
      "GET ": basesView(true),
      "GET /b1/cards/c1/revisions": { card_id: "c1", card_key: "k", published_revision: 1, owner_user_id: null, revisions: [{ revision: 1, current: true, author: "", published_by: "", published_at: "2026-12-22T09:00:00Z", arrived_via: "web", content: filled }] },
      "POST /b1/publish": { cards: [{ card_id: "c1", revision: 2, change: "changed" }] },
      "GET /b1/cards/c1": card,
    });
    open("/knowledge/b1/cards/c1/edit", "admin");
    const price = await screen.findByRole("textbox", { name: "Price" });
    await user.clear(price);
    await user.type(price, "0");
    // An optional answer can be taken back.
    await user.click(screen.getByRole("button", { name: "Yes" }));
    await user.click(screen.getByRole("button", { name: "Publish" }));
    await waitFor(() => expect(sent("POST", "/b1/publish")).toHaveLength(1));
    expect(sent("POST", "/b1/publish")[0].cards[0]).toMatchObject({ entity_type: "t2", fields: { price: 0, matt: null } });
  });

  it("asks before another type hides values, and names a field that is missing", async () => {
    const user = userEvent.setup();
    serve({
      "GET /b1": typed,
      "GET ": basesView(true),
      "POST /b1/publish": () => {
        throw new HttpError({ status: 400, url: "", payload: { code: "knowledge_card_incomplete", errors: [{ path: "cards[card-1].fields.contact", code: "required", message: "" }] } });
      },
    });
    open("/knowledge/b1/cards/new", "admin");
    await choose(user, "Type", "Supplier");
    await user.type(await screen.findByRole("textbox", { name: /City/ }), "Rome");
    await choose(user, "Type", "Product");
    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByText(/disappear from this card: City/)).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Change the type" }));
    await waitFor(() => expect(screen.getByRole("textbox", { name: "Price" })).toBeInTheDocument());
    await choose(user, "Type", "Supplier");
    await waitFor(() => expect(screen.getByRole("textbox", { name: /City/ })).toHaveValue("Rome"));
    await user.click(screen.getByRole("button", { name: "Publish" }));
    await waitFor(() => expect(screen.getByText("Fill this in to publish.")).toBeInTheDocument());
    // The marked field can be far above the button.
    expect(screen.getByRole("textbox", { name: /Contact/ })).toHaveFocus();
  });
});

describe("what a base is", () => {
  it("shows both traits and filters by them", async () => {
    const user = userEvent.setup();
    const shop = { ...base, id: "b2", name: "Shop CRM", kind: "system", belongs_to: "project", place_id: "p1", place_name: "Shop" };
    serve({ "GET ": basesView(false, [base, shop]) });
    open("/knowledge", "viewer");
    const table = await screen.findByRole("table", { name: "Knowledge bases" });
    expect(within(table).getByText("Project: Shop")).toBeInTheDocument();
    expect(within(table).getByText("The whole company")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /filter/i }));
    await user.click(await screen.findByRole("menuitem", { name: /What it holds/ }));
    await user.click(await screen.findByRole("menuitem", { name: "System description" }));
    await waitFor(() => expect(within(table).queryByRole("link", { name: "Services" })).not.toBeInTheDocument());
    expect(within(table).getByRole("link", { name: "Shop CRM" })).toBeInTheDocument();
  });

  it("creates a base of a project, and says that nobody gets access by it", async () => {
    const user = userEvent.setup();
    serve({ "GET ": basesView(true), "GET /review": { drafts: [], reports: [] }, "GET /unanswered": { questions: [] }, "POST ": base });
    open("/knowledge", "admin");
    await user.click(await screen.findByRole("button", { name: "New knowledge base" }));
    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByRole("textbox", { name: /^Name/ }), "Shop CRM");
    expect(within(dialog).getByText(/They do not change who can read/)).toBeInTheDocument();
    await user.click(within(dialog).getByText("System description"));
    await user.click(within(dialog).getByText("A project"));
    expect(within(dialog).getByRole("button", { name: "Create" })).toBeDisabled();
    await user.click(within(dialog).getByRole("combobox", { name: "Which project" }));
    await user.click(await screen.findByRole("option", { name: "Shop" }));
    await user.click(within(dialog).getByRole("button", { name: "Create" }));
    await waitFor(() => expect(sent("POST", "")).toHaveLength(1));
    expect(sent("POST", "")[0]).toMatchObject({ kind: "system", belongs_to: "project", project_id: "p1", audience: "administrators" });
  });
});

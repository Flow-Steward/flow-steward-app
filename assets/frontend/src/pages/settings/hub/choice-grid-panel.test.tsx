import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Link, MemoryRouter, RouterProvider, createMemoryRouter } from "react-router";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { fetchJson } from "@/lib/http/client";
import { HttpError } from "@/lib/http/errors";
import { RegisteredSettingsResourceAdminPage } from "@/pages/settings/hub";
import { normalizeChoiceGridSurface, resolveGridPath, visibleRows, normalizeGridData } from "@/pages/settings/hub/choice-grid";

vi.mock("@/lib/http/client", () => ({
  fetchJson: vi.fn(),
}));

const mockedFetchJson = vi.mocked(fetchJson);

const BASE = "/api/modules/acme.grid/grid";

type Handler = (body: unknown) => unknown;

/** Answers by "METHOD path"; a handler may throw to refuse. */
function serve(routes: Record<string, unknown>) {
  mockedFetchJson.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
    const key = `${init?.method ?? "GET"} ${String(input)}`;
    if (!(key in routes)) throw new Error(`unexpected request ${key}`);
    const answer = routes[key];
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    return (typeof answer === "function" ? (answer as Handler)(body) : answer) as never;
  });
}

function requests(method: string, path: string): number {
  return mockedFetchJson.mock.calls.filter(([input, init]) => String(input) === path && (init?.method ?? "GET") === method).length;
}

function bodyOf(method: string, path: string): unknown {
  const call = mockedFetchJson.mock.calls.findLast(([input, init]) => String(input) === path && init?.method === method);
  return JSON.parse(String(call?.[1]?.body ?? "null"));
}

function renderSurface(surface: Record<string, unknown>) {
  const page = { key: "acme_grid", page_key: "acme_grid", title: "Access", path: "/settings/acme-grid", control_surface: surface };
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><MemoryRouter><RegisteredSettingsResourceAdminPage page={page} /></MemoryRouter></QueryClientProvider>);
}

const MATRIX_SURFACE = {
  kind: "choice_grid",
  description: "Who may do what.",
  mode: { label: "Edit mode" },
  grids: [
    {
      key: "matrix",
      title: "Matrix",
      data_path: `${BASE}/matrix`,
      save_path: `${BASE}/matrix`,
      actions: [
        { key: "add_column", label: "New column", placement: "grid", path: `${BASE}/columns`, mode_gated: true, fields: [{ key: "name", label: "Name", required: true }] },
        { key: "remove", label: "Delete", placement: "column", method: "DELETE", path: `${BASE}/columns/{column}`, confirm: "Delete this column?", mode_gated: true },
      ],
    },
  ],
};

const MATRIX = {
  revision: "r1",
  row_header: "Entry",
  mode_label: "Advanced editing",
  columns: [
    { id: "fixed", label: "Fixed", editable: false },
    { id: "c 1", label: "Custom", mode_gated: true, actions: ["remove"] },
  ],
  rows: [
    { id: "area", label: "Area" },
    { id: "a.read", label: "Read things", parent: "area" },
    { id: "a.write", label: "Write things", parent: "area" },
  ],
  cells: [
    { row: "a.read", column: "fixed", kind: "mark", value: true },
    { row: "a.read", column: "c 1", kind: "check", value: false, editable: true },
    { row: "a.write", column: "c 1", kind: "check", value: true, editable: true },
  ],
  actions: ["add_column"],
};

async function openMatrix(user: ReturnType<typeof userEvent.setup>) {
  renderSurface(MATRIX_SURFACE);
  await waitFor(() => expect(screen.getByRole("button", { name: "Expand Area" })).toBeEnabled());
  await user.click(screen.getByRole("button", { name: "Expand Area" }));
}

describe("choice_grid host renderer", () => {
  beforeEach(() => {
    mockedFetchJson.mockReset();
  });

  it("draws the module's rows as a collapsible tree and searches them", async () => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    serve({ [`GET ${BASE}/matrix`]: MATRIX });
    renderSurface(MATRIX_SURFACE);

    await waitFor(() => expect(screen.getByRole("rowheader", { name: /Area/ })).toBeInTheDocument());
    expect(screen.getByRole("columnheader", { name: "Entry" })).toBeInTheDocument();
    expect(screen.queryByRole("rowheader", { name: /Read things/ })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Expand Area" }));
    expect(screen.getByRole("button", { name: "Collapse Area" })).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("img", { name: "Read things, Fixed: Yes" })).toBeInTheDocument();

    await user.type(screen.getByRole("searchbox", { name: "Search rows" }), "write");
    expect(screen.getByRole("rowheader", { name: /Write things/ })).toBeInTheDocument();
    expect(screen.getByRole("rowheader", { name: /Area/ })).toBeInTheDocument();
    expect(screen.queryByRole("rowheader", { name: /Read things/ })).not.toBeInTheDocument();
  });

  it("keeps mode-gated cells and actions read-only until the page mode is on, then saves the changed cells", async () => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    serve({ [`GET ${BASE}/matrix`]: MATRIX, [`PUT ${BASE}/matrix`]: { ok: true } });
    await openMatrix(user);

    expect(screen.queryByRole("checkbox", { name: "Read things, Custom" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New column" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Delete" })).not.toBeInTheDocument();
    const mode = screen.getByRole("button", { name: "Advanced editing" });
    expect(mode).toHaveAttribute("aria-pressed", "false");

    await user.click(mode);
    expect(mode).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "New column" })).toBeInTheDocument();
    await user.click(screen.getByRole("checkbox", { name: "Read things, Custom" }));
    expect(screen.getByText("1 unsaved changes")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => expect(screen.getByText("Changes saved.")).toBeInTheDocument());
    expect(bodyOf("PUT", `${BASE}/matrix`)).toEqual({ revision: "r1", changes: [{ row: "a.read", column: "c 1", value: true }] });
    await waitFor(() => expect(requests("GET", `${BASE}/matrix`)).toBe(2));
    expect(screen.queryByText("1 unsaved changes")).not.toBeInTheDocument();
  });

  it("shows the module's refusal and reads the grid again", async () => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    serve({
      [`GET ${BASE}/matrix`]: MATRIX,
      [`PUT ${BASE}/matrix`]: () => {
        throw new HttpError({ status: 409, url: `${BASE}/matrix`, payload: { detail: "Changed meanwhile. Reload." } });
      },
    });
    await openMatrix(user);
    await user.click(screen.getByRole("button", { name: "Advanced editing" }));
    await user.click(screen.getByRole("checkbox", { name: "Write things, Custom" }));
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => expect(screen.getByText("Changed meanwhile. Reload.")).toBeInTheDocument());
    await waitFor(() => expect(requests("GET", `${BASE}/matrix`)).toBe(2));
    expect(screen.queryByRole("button", { name: "Save changes" })).not.toBeInTheDocument();
  });

  it("runs a column action after its confirmation with the column id in the path", async () => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    serve({ [`GET ${BASE}/matrix`]: MATRIX, [`DELETE ${BASE}/columns/c%201`]: { ok: true } });
    await openMatrix(user);
    await user.click(screen.getByRole("button", { name: "Advanced editing" }));
    const group = screen.getByRole("group", { name: "Actions for Custom" });
    await user.click(within(group).getByRole("button", { name: "Delete" }));

    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent("Delete this column?");
    await user.click(within(dialog).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(requests("DELETE", `${BASE}/columns/c%201`)).toBe(1));
    await waitFor(() => expect(requests("GET", `${BASE}/matrix`)).toBe(2));
  });

  it("asks for a grid action's fields and posts them", async () => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    serve({ [`GET ${BASE}/matrix`]: MATRIX, [`POST ${BASE}/columns`]: { ok: true } });
    await openMatrix(user);
    await user.click(screen.getByRole("button", { name: "Advanced editing" }));
    await user.click(screen.getByRole("button", { name: "New column" }));

    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "New column" }));
    expect(within(dialog).getByText("Fill in Name.")).toBeInTheDocument();
    await user.type(within(dialog).getByLabelText(/Name/), "Auditors");
    await user.click(within(dialog).getByRole("button", { name: "New column" }));
    await waitFor(() => expect(bodyOf("POST", `${BASE}/columns`)).toEqual({ name: "Auditors" }));
  });

  it("shows the page as unavailable without the feature", async () => {
    mockedFetchJson.mockRejectedValue(
      new HttpError({ status: 403, url: `${BASE}/matrix`, payload: { code: "feature_not_entitled", message: "Not entitled" } }),
    );
    renderSurface(MATRIX_SURFACE);
    await waitFor(() => expect(screen.getByText("This page is not available.")).toBeInTheDocument());
  });
});

const LIST_SURFACE = {
  kind: "choice_grid",
  grids: [
    {
      key: "people",
      title: "People",
      list: { list_path: `${BASE}/people` },
      data_path: `${BASE}/people/{item}`,
      save_path: `${BASE}/people/{item}`,
      children_path: `${BASE}/people/{item}/children`,
      actions: [
        {
          key: "add_person",
          label: "Add person",
          placement: "list",
          path: `${BASE}/people`,
          opens_item: true,
          fields: [{ key: "member", label: "Member", type: "reference", options_path: `${BASE}/members`, search: true, required: true }],
        },
        { key: "restore", label: "Restore", placement: "item", path: `${BASE}/people/{item}/restore`, confirm: "Restore this item?" },
      ],
    },
  ],
};

const PEOPLE = { items: [{ id: "u1", label: "Ann", actions: ["restore"] }], actions: ["add_person"], item_header: "Person" };

function detail(extra: Record<string, unknown> = {}) {
  return {
    row_header: "Entry",
    revision: "x",
    columns: [{ id: "level", label: "Level" }],
    rows: [
      { id: "all", label: "Everything", expanded: true },
      { id: "g:1", label: "Sales", parent: "all", has_children: true },
    ],
    cells: [
      { row: "all", column: "level", kind: "choice", value: "low", options: "top", editable: true },
      { row: "g:1", column: "level", kind: "choice", value: "inherit", options: "levels", editable: true, inherited: "Low (from Everything)", inherited_when: "inherit" },
    ],
    choices: {
      top: [{ value: "none", label: "None" }, { value: "low", label: "Low" }],
      levels: [{ value: "inherit", label: "Inherit" }, { value: "low", label: "Low" }, { value: "high", label: "High" }],
    },
    ...extra,
  };
}

describe("choice_grid list and detail", () => {
  beforeEach(() => {
    mockedFetchJson.mockReset();
  });

  it("opens an item's grid, loads children on demand, shows inherited values and saves a choice", async () => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    serve({
      [`GET ${BASE}/people`]: PEOPLE,
      [`GET ${BASE}/people/u1`]: detail(),
      [`GET ${BASE}/people/u1/children?parent=g%3A1`]: {
        rows: [{ id: "l:1", label: "Ledger", parent: "g:1" }],
        cells: [{ row: "l:1", column: "level", kind: "text", value: "High" }],
      },
      [`PUT ${BASE}/people/u1`]: { ok: true },
    });
    renderSurface(LIST_SURFACE);

    await waitFor(() => expect(screen.getByRole("rowheader", { name: "Ann" })).toBeInTheDocument());
    await user.click(screen.getByRole("rowheader", { name: "Ann" }));
    await waitFor(() => expect(screen.getByText("Low (from Everything)")).toBeInTheDocument());
    expect(screen.getByRole("heading", { name: "Ann" })).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Expand Sales" }));
    await waitFor(() => expect(screen.getByRole("rowheader", { name: /Ledger/ })).toBeInTheDocument());

    await user.click(screen.getByRole("combobox", { name: "Sales, Level" }));
    await user.click(screen.getByRole("option", { name: "High" }));
    expect(screen.queryByText("Low (from Everything)")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(bodyOf("PUT", `${BASE}/people/u1`)).toEqual({ revision: "x", changes: [{ row: "g:1", column: "level", value: "high" }] }));

    await user.click(screen.getByRole("button", { name: "Back to the list" }));
    await waitFor(() => expect(screen.getByRole("columnheader", { name: "Person" })).toBeInTheDocument());
  });

  it("adds an item through a searchable choice and opens it", async () => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    serve({
      [`GET ${BASE}/people`]: PEOPLE,
      [`GET ${BASE}/members?q=`]: { options: [] },
      [`GET ${BASE}/members?q=bo`]: { options: [{ value: "u2", label: "Bob" }] },
      [`POST ${BASE}/people`]: { id: "u2", label: "Bob" },
      [`GET ${BASE}/people/u2`]: detail(),
    });
    renderSurface(LIST_SURFACE);
    await waitFor(() => expect(screen.getByRole("button", { name: "Add person" })).toBeEnabled());
    await user.click(screen.getByRole("button", { name: "Add person" }));

    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByRole("combobox", { name: "Member" }), "bo");
    await user.click(await screen.findByRole("option", { name: "Bob" }));
    await user.click(within(dialog).getByRole("button", { name: "Add person" }));

    await waitFor(() => expect(bodyOf("POST", `${BASE}/people`)).toEqual({ member: "u2" }));
    await waitFor(() => expect(screen.getByRole("heading", { name: "Bob" })).toBeInTheDocument());
    await waitFor(() => expect(requests("GET", `${BASE}/people/u2`)).toBe(1));
  });

  it("runs an item action after its confirmation", async () => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    serve({ [`GET ${BASE}/people`]: PEOPLE, [`POST ${BASE}/people/u1/restore`]: { ok: true } });
    renderSurface(LIST_SURFACE);
    await waitFor(() => expect(screen.getByRole("button", { name: "Restore" })).toBeEnabled());
    await user.click(screen.getByRole("button", { name: "Restore" }));

    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent("Restore this item?");
    await user.click(within(dialog).getByRole("button", { name: "Restore" }));
    await waitFor(() => expect(requests("POST", `${BASE}/people/u1/restore`)).toBe(1));
    await waitFor(() => expect(requests("GET", `${BASE}/people`)).toBe(2));
  });
});

describe("choice_grid declaration and data", () => {
  it("drops grids and actions whose paths leave the API or carry foreign tokens", () => {
    expect(normalizeChoiceGridSurface({ kind: "choice_grid", grids: [{ key: "g", title: "G", data_path: "https://evil.example/api/x" }] })).toBeUndefined();
    const surface = normalizeChoiceGridSurface({
      kind: "choice_grid",
      grids: [
        {
          key: "g",
          title: "G",
          data_path: `${BASE}/g`,
          actions: [
            { key: "ok", label: "Ok", placement: "column", path: `${BASE}/c/{column}` },
            { key: "foreign", label: "Foreign", placement: "column", path: `${BASE}/c/{row}` },
            { key: "partial", label: "Partial", placement: "column", path: `${BASE}/c/x{column}` },
            { key: "item", label: "Item", placement: "item", path: `${BASE}/c/{item}` },
          ],
        },
      ],
    });
    expect(surface?.grids[0].actions.map((action) => action.key)).toEqual(["ok"]);
  });

  it("encodes filled-in values and refuses a missing one", () => {
    expect(resolveGridPath(`${BASE}/c/{column}`, { column: "a/b" })).toBe(`${BASE}/c/a%2Fb`);
    expect(resolveGridPath(`${BASE}/c/{column}`, { column: "" })).toBeNull();
  });

  it("shows rows whose parents loop as top rows", () => {
    const data = normalizeGridData({ rows: [{ id: "a", label: "A", parent: "b" }, { id: "b", label: "B", parent: "a" }, { id: "c", label: "C", parent: "a" }] });
    expect(visibleRows(data.rows, new Set(["a", "b"]), "").map(({ depth, row }) => [row.id, depth])).toEqual([["a", 0], ["c", 1], ["b", 0]]);
  });
});

const INLINE_SURFACE = {
  kind: "choice_grid",
  grids: [
    {
      key: "people",
      title: "People",
      list: { list_path: `${BASE}/people`, open_inline: true },
      data_path: `${BASE}/people/{item}`,
      save_path: `${BASE}/people/{item}`,
      actions: [
        {
          key: "add_person",
          label: "Add person",
          placement: "list",
          path: `${BASE}/people`,
          fields: [
            { key: "level", label: "Level", type: "select", required: true },
            { key: "scope", label: "Scope", type: "radio", required: true },
            { key: "groups", label: "Groups", type: "multi_select", required: true, visible_when: { field: "scope", values: ["some"] } },
          ],
        },
        { key: "reset", label: "Reset", placement: "grid", path: `${BASE}/people/{item}/reset` },
      ],
    },
  ],
};

const INLINE_PEOPLE = {
  item_header: "Person",
  columns: [{ id: "level", label: "Level" }, { id: "scope", label: "Scope" }],
  items: [{ id: "u1", label: "Ann", values: { level: "Low *", scope: "Sales" } }],
  actions: ["add_person"],
  action_texts: {
    add_person: {
      fields: {
        level: { options: [{ value: "low", label: "Low" }, { value: "high", label: "High" }] },
        scope: { options: [{ value: "all", label: "All" }, { value: "some", label: "Some" }], value: "all" },
        groups: { options: [{ value: "g1", label: "Sales" }, { value: "g2", label: "Finance" }] },
      },
    },
  },
};

const LEVEL_OPTIONS = [{ value: "low", label: "Low" }, { value: "high", label: "High" }];

function inlineDetail(extra: Record<string, unknown> = {}) {
  return {
    revision: "r",
    row_header: "Entry",
    searchable: false,
    columns: [{ id: "on", label: "Allowed" }],
    rows: [{ id: "area", label: "Area", expanded: true }, { id: "a.read", label: "Read things", parent: "area" }, { id: "a.write", label: "Write things", parent: "area" }],
    cells: [
      { row: "a.read", column: "on", kind: "check", value: true, editable: true, mode_gated: true },
      { row: "a.write", column: "on", kind: "check", value: false, editable: true, mode_gated: true },
    ],
    fields: [
      {
        key: "level",
        label: "Level",
        type: "select",
        options: LEVEL_OPTIONS,
        value: "low",
        effects: {
          low: { cells: [{ row: "a.read", column: "on", value: true }, { row: "a.write", column: "on", value: false }], fields: { name: "Low" } },
          high: { cells: [{ row: "a.read", column: "on", value: true }, { row: "a.write", column: "on", value: true }], fields: { name: "" } },
        },
      },
      { key: "scope", label: "Scope", type: "radio", options: [{ value: "all", label: "All" }, { value: "some", label: "Some" }], value: "some" },
      { key: "groups", label: "Groups", type: "multi_select", options: [{ value: "g1", label: "Sales" }], value: ["g1"], visible_when: { field: "scope", values: ["some"] } },
      { key: "name", label: "Name", type: "text", required: true, mode_gated: true, value: "Low" },
    ],
    mode: { label: "Customize" },
    notices: [{ text: "Shared by 2.", tone: "warning", mode_gated: true, visible_when: { field: "level", values: ["low"] } }],
    save_options: [{ key: "copy", label: "Save as a copy", mode_gated: true }],
    actions: ["reset"],
    action_texts: { reset: { label: "Reset to Base" } },
    ...extra,
  };
}

describe("choice_grid inline list, answered fields and grid mode", () => {
  beforeEach(() => {
    mockedFetchJson.mockReset();
  });

  it("shows the list's columns and opens an item below the list", async () => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    serve({ [`GET ${BASE}/people`]: INLINE_PEOPLE, [`GET ${BASE}/people/u1`]: inlineDetail() });
    renderSurface(INLINE_SURFACE);

    await waitFor(() => expect(screen.getByRole("cell", { name: "Low *" })).toBeInTheDocument());
    expect(screen.getByRole("columnheader", { name: "Scope" })).toBeInTheDocument();
    await user.click(screen.getByRole("rowheader", { name: "Ann" }));

    await waitFor(() => expect(screen.getByRole("heading", { name: "Ann" })).toBeInTheDocument());
    expect(screen.getByRole("columnheader", { name: "Person" })).toBeInTheDocument();
    expect(screen.queryByRole("searchbox")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reset to Base" })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Some" })).toBeChecked();
    expect(screen.queryByLabelText(/^Name/)).not.toBeInTheDocument();
    expect(screen.queryByRole("checkbox", { name: "Read things, Allowed" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("heading", { name: "Ann" })).not.toBeInTheDocument();
  });

  it("applies a choice's effects, customizes in the grid's mode and saves fields, mode and option", async () => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    serve({ [`GET ${BASE}/people`]: INLINE_PEOPLE, [`GET ${BASE}/people/u1`]: inlineDetail(), [`PUT ${BASE}/people/u1`]: { ok: true } });
    renderSurface(INLINE_SURFACE);
    await waitFor(() => expect(screen.getByRole("rowheader", { name: "Ann" })).toBeInTheDocument());
    await user.click(screen.getByRole("rowheader", { name: "Ann" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Customize" })).toBeInTheDocument());

    await user.click(screen.getByRole("combobox", { name: "Level" }));
    await user.click(screen.getByRole("option", { name: "High" }));
    expect(screen.getByRole("img", { name: "Write things, Allowed: Yes" })).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Customize" }));
    expect(screen.getByRole("button", { name: "Customize" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.queryByText("Shared by 2.")).not.toBeInTheDocument();
    await user.click(screen.getByRole("checkbox", { name: "Read things, Allowed" }));
    await user.click(screen.getByRole("button", { name: "Save as a copy" }));
    expect(screen.getByText("Fill in Name.")).toBeInTheDocument();
    await user.type(screen.getByLabelText(/^Name/), "Night shift");
    await user.click(screen.getByRole("button", { name: "Save as a copy" }));

    await waitFor(() =>
      expect(bodyOf("PUT", `${BASE}/people/u1`)).toEqual({
        revision: "r",
        changes: [
          { row: "a.write", column: "on", value: true },
          { row: "a.read", column: "on", value: false },
        ],
        fields: { level: "high", scope: "some", groups: ["g1"], name: "Night shift" },
        mode: true,
        option: "copy",
      }),
    );
    await waitFor(() => expect(requests("GET", `${BASE}/people`)).toBe(2));
  });

  it("shows a mode-gated notice for its choice and asks before a save the answer marks", async () => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    serve({
      [`GET ${BASE}/people`]: INLINE_PEOPLE,
      [`GET ${BASE}/people/u1`]: inlineDetail({ save_confirm: "This replaces everything." }),
      [`PUT ${BASE}/people/u1`]: { ok: true },
    });
    renderSurface(INLINE_SURFACE);
    await waitFor(() => expect(screen.getByRole("rowheader", { name: "Ann" })).toBeInTheDocument());
    await user.click(screen.getByRole("rowheader", { name: "Ann" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Customize" })).toBeInTheDocument());

    await user.click(screen.getByRole("button", { name: "Customize" }));
    expect(screen.getByText("Shared by 2.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Customize" }));
    expect(screen.queryByText("Shared by 2.")).not.toBeInTheDocument();

    await user.click(screen.getByRole("radio", { name: "All" }));
    expect(screen.queryByRole("combobox", { name: "Groups" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent("This replaces everything.");
    expect(requests("PUT", `${BASE}/people/u1`)).toBe(0);
    await user.click(within(dialog).getByRole("button", { name: "Save changes" }));
    await waitFor(() =>
      expect(bodyOf("PUT", `${BASE}/people/u1`)).toEqual({ revision: "r", changes: [], fields: { level: "low", scope: "all" }, mode: false }),
    );
  });

  it("asks an action's choices with an answered starting value and a conditional field", async () => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    serve({ [`GET ${BASE}/people`]: INLINE_PEOPLE, [`POST ${BASE}/people`]: { ok: true } });
    renderSurface(INLINE_SURFACE);
    await waitFor(() => expect(screen.getByRole("button", { name: "Add person" })).toBeEnabled());
    await user.click(screen.getByRole("button", { name: "Add person" }));

    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByRole("radio", { name: "All" })).toBeChecked();
    expect(within(dialog).queryByRole("combobox", { name: "Groups" })).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole("combobox", { name: "Level" }));
    await user.click(screen.getByRole("option", { name: "High" }));
    await user.click(within(dialog).getByRole("radio", { name: "Some" }));
    await user.click(within(dialog).getByRole("button", { name: "Add person" }));
    expect(within(dialog).getByText("Fill in Groups.")).toBeInTheDocument();
    await user.click(within(dialog).getByRole("combobox", { name: "Groups" }));
    await user.click(screen.getByRole("option", { name: "Finance" }));
    await user.click(within(dialog).getByRole("button", { name: "Add person" }));

    await waitFor(() => expect(bodyOf("POST", `${BASE}/people`)).toEqual({ level: "high", scope: "some", groups: ["g2"] }));
  });
});

const SECTION_SURFACE = {
  kind: "choice_grid",
  grids: [
    {
      key: "people",
      title: "People",
      list: { list_path: `${BASE}/people`, open_inline: true },
      data_path: `${BASE}/people/{item}`,
      save_path: `${BASE}/people/{item}`,
    },
  ],
};

const FILTERED_PEOPLE = {
  item_header: "Person",
  searchable: true,
  search_placeholder: "Search people",
  columns: [{ id: "kind", label: "Kind" }],
  filters: [{ id: "kind", label: "Kind", options: [{ value: "a", label: "Alpha" }, { value: "b", label: "Beta" }] }],
  items: [
    { id: "u1", label: "Ann", values: { kind: "Alpha" }, filter_values: { kind: "a" } },
    { id: "u2", label: "Bob", values: { kind: "Beta" }, filter_values: { kind: "b" } },
    { id: "u3", label: "Cid", description: "Cannot be opened.", values: { kind: "Beta" }, filter_values: { kind: "b" }, openable: false },
  ],
};

function sectioned(extra: Record<string, unknown> = {}) {
  return {
    revision: "s1",
    sections: [
      {
        key: "sites",
        title: "Sites",
        row_header: "Site",
        columns: [{ id: "level", label: "Level" }],
        rows: [{ id: "all", label: "Everything" }, { id: "p1", label: "North" }],
        cells: [
          { row: "all", column: "level", kind: "choice", value: "low", options: "levels", editable: true },
          { row: "p1", column: "level", kind: "choice", value: "none", options: "levels", editable: true },
        ],
      },
      {
        key: "detail",
        title: "What the levels hold",
        row_header: "Entry",
        group_header: "Area",
        columns: [
          { id: "low", label: "Low", shown_if_chosen: true, mode_label: "Change" },
          { id: "high", label: "High", shown_if_chosen: true, mode_label: "Change" },
        ],
        rows: [
          { id: "a.read", label: "Read things", group: "Things" },
          { id: "a.write", label: "Write things", group: "Things" },
          { id: "b.send", label: "Send", group: "Messages" },
        ],
        cells: ["low", "high"].flatMap((column) =>
          ["a.read", "a.write", "b.send"].map((row) => ({ row, column, kind: "check", value: column === "high" || row === "a.read", editable: true, mode_gated: true })),
        ),
      },
    ],
    choices: { levels: [{ value: "none", label: "None" }, { value: "low", label: "Low" }, { value: "high", label: "High" }] },
    fields: [
      { key: "name_low", label: "New name", type: "text", required: true, column_mode: "low", value: "" },
      { key: "name_high", label: "New name", type: "text", required: true, column_mode: "high", value: "" },
    ],
    save_confirm: "Nothing left. Save?",
    save_confirm_when: { section: "sites", value: "none" },
    ...extra,
  };
}

describe("choice_grid list filters and sections", () => {
  beforeEach(() => {
    mockedFetchJson.mockReset();
  });

  it("searches and filters the list and opens an item by its row, never one that is not openable", async () => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    serve({ [`GET ${BASE}/people`]: FILTERED_PEOPLE, [`GET ${BASE}/people/u2`]: sectioned() });
    renderSurface(SECTION_SURFACE);

    await waitFor(() => expect(screen.getByRole("rowheader", { name: "Ann" })).toBeInTheDocument());
    expect(screen.queryByRole("button", { name: /^Open/ })).not.toBeInTheDocument();
    await user.type(screen.getByRole("searchbox", { name: "Search people" }), "bo");
    expect(screen.queryByRole("rowheader", { name: "Ann" })).not.toBeInTheDocument();
    expect(screen.getByText("Showing 1 of 3")).toBeInTheDocument();
    await user.clear(screen.getByRole("searchbox", { name: "Search people" }));
    await user.type(screen.getByRole("searchbox", { name: "Search people" }), "zzz");
    expect(screen.getByText("Nothing matches your search.")).toBeInTheDocument();
    await user.clear(screen.getByRole("searchbox", { name: "Search people" }));

    await user.click(screen.getByRole("rowheader", { name: /Cid/ }));
    expect(requests("GET", `${BASE}/people/u3`)).toBe(0);
    expect(screen.getByText("Cannot be opened.")).toBeInTheDocument();

    await user.click(screen.getByRole("rowheader", { name: "Bob" }));
    await waitFor(() => expect(screen.getByRole("heading", { name: "Bob" })).toBeInTheDocument());
    expect(screen.getByRole("row", { name: /Bob/ })).toHaveAttribute("aria-current", "true");
  });

  it("draws sections, groups, chosen columns and a column's mode, and saves them with one Save", async () => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    serve({ [`GET ${BASE}/people`]: FILTERED_PEOPLE, [`GET ${BASE}/people/u1`]: sectioned(), [`PUT ${BASE}/people/u1`]: { ok: true } });
    renderSurface(SECTION_SURFACE);
    await waitFor(() => expect(screen.getByRole("rowheader", { name: "Ann" })).toBeInTheDocument());
    await user.click(screen.getByRole("rowheader", { name: "Ann" }));

    const detail = await screen.findByRole("table", { name: "What the levels hold" });
    expect(within(detail).getByRole("columnheader", { name: "Area" })).toBeInTheDocument();
    expect(within(detail).getAllByText("Things")).toHaveLength(1);
    expect(within(detail).getByRole("columnheader", { name: /Low/ })).toBeInTheDocument();
    expect(within(detail).queryByRole("columnheader", { name: /High/ })).not.toBeInTheDocument();
    expect(within(detail).queryByRole("checkbox")).not.toBeInTheDocument();

    await user.click(screen.getByRole("combobox", { name: "North, Level" }));
    await user.click(screen.getByRole("option", { name: "High" }));
    expect(within(detail).getByRole("columnheader", { name: /High/ })).toBeInTheDocument();

    await user.click(within(detail).getByRole("button", { name: "Change: Low" }));
    expect(within(detail).getByRole("button", { name: "Change: Low" })).toHaveAttribute("aria-pressed", "true");
    await user.click(within(detail).getByRole("checkbox", { name: "Write things, Low" }));
    expect(within(detail).queryByRole("checkbox", { name: "Write things, High" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    expect(screen.getByText("Fill in New name.")).toBeInTheDocument();
    await user.type(screen.getByLabelText(/^New name/), "Mid");
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() =>
      expect(bodyOf("PUT", `${BASE}/people/u1`)).toEqual({
        revision: "s1",
        changes: [
          { section: "sites", row: "p1", column: "level", value: "high" },
          { section: "detail", row: "a.write", column: "low", value: true },
        ],
        fields: { name_low: "Mid" },
        column_modes: ["low"],
      }),
    );
  });

  it("asks before saving only while every choice of the named section holds the value", async () => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    serve({ [`GET ${BASE}/people`]: FILTERED_PEOPLE, [`GET ${BASE}/people/u1`]: sectioned(), [`PUT ${BASE}/people/u1`]: { ok: true } });
    renderSurface(SECTION_SURFACE);
    await waitFor(() => expect(screen.getByRole("rowheader", { name: "Ann" })).toBeInTheDocument());
    await user.click(screen.getByRole("rowheader", { name: "Ann" }));
    await screen.findByRole("table", { name: "Sites" });

    await user.click(screen.getByRole("combobox", { name: "Everything, Level" }));
    await user.click(screen.getByRole("option", { name: "None" }));
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent("Nothing left. Save?");
    await user.click(within(dialog).getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(requests("PUT", `${BASE}/people/u1`)).toBe(1));
  });
});

function checklistCard(extra: Record<string, unknown> = {}) {
  return {
    revision: "k1",
    title: "Settings here",
    mode: { label: "Customize" },
    fields: [
      {
        key: "level",
        label: "Level",
        type: "select",
        value: "low",
        options: [
          { value: "none", label: "Nothing" },
          { value: "low", label: "Low" },
          { value: "high", label: "High" },
        ],
        effects: {
          none: { cells: [{ section: "ticks", row: "a.read", column: "on", value: false }] },
          low: { cells: [{ section: "ticks", row: "a.read", column: "on", value: true }, { section: "ticks", row: "a.write", column: "on", value: false }] },
          high: { cells: [{ section: "ticks", row: "a.read", column: "on", value: true }, { section: "ticks", row: "a.write", column: "on", value: true }] },
        },
      },
      { key: "name", label: "New name", type: "text", required: true, mode_gated: true, value: "" },
    ],
    sections: [
      {
        key: "ticks",
        title: "What it allows",
        layout: "checklist",
        mode_toggle: true,
        columns: [{ id: "on", label: "Allowed" }],
        rows: [
          { id: "a.read", label: "See", group: "Things" },
          { id: "a.write", label: "Change", group: "Things" },
          { id: "b.empty", label: "Nothing here", group: "Empty" },
        ],
        cells: [
          { row: "a.read", column: "on", kind: "check", value: true, editable: true, mode_gated: true },
          { row: "a.write", column: "on", kind: "check", value: false, editable: true, mode_gated: true },
        ],
      },
      {
        key: "sites",
        title: "Per site (optional)",
        collapsible: true,
        collapsed: true,
        row_header: "Site",
        columns: [{ id: "level", label: "Level" }],
        rows: [{ id: "p1", label: "North" }],
        cells: [{ row: "p1", column: "level", kind: "choice", value: "none", options: "levels", editable: true }],
      },
      {
        key: "elsewhere",
        title: "Elsewhere",
        row_header: "Spot",
        columns: [{ id: "level", label: "Level" }],
        rows: [{ id: "b", label: "Branch B", open_item: "u1~b", open_label: "Details" }],
        cells: [{ row: "b", column: "level", kind: "choice", value: "low", options: "levels", editable: true }],
      },
    ],
    choices: { levels: [{ value: "none", label: "Same" }, { value: "low", label: "Low" }, { value: "high", label: "High" }] },
    save_confirm: "Nothing anywhere. Save?",
    save_confirm_when: { field: "level", values: ["none"] },
    ...extra,
  };
}

describe("choice_grid checklists, folded sections and linked items", () => {
  beforeEach(() => {
    mockedFetchJson.mockReset();
  });

  it("draws a checklist whose ticks a choice sets, customizes from the section and shows the save answer's notice", async () => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    serve({
      [`GET ${BASE}/people`]: FILTERED_PEOPLE,
      [`GET ${BASE}/people/u1`]: checklistCard(),
      [`PUT ${BASE}/people/u1`]: { ok: true, notice: "Message sent." },
    });
    renderSurface(SECTION_SURFACE);
    await waitFor(() => expect(screen.getByRole("rowheader", { name: "Ann" })).toBeInTheDocument());
    await user.click(screen.getByRole("rowheader", { name: "Ann" }));

    const things = await screen.findByRole("group", { name: "Things" });
    expect(screen.queryByRole("group", { name: "Empty" })).not.toBeInTheDocument();
    expect(within(things).getByRole("checkbox", { name: "See" })).toBeChecked();
    expect(within(things).getByRole("checkbox", { name: "See" })).toBeDisabled();
    expect(within(things).getByRole("checkbox", { name: "Change" })).not.toBeChecked();

    await user.click(screen.getByRole("combobox", { name: "Level" }));
    await user.click(screen.getByRole("option", { name: "High" }));
    expect(within(things).getByRole("checkbox", { name: "Change" })).toBeChecked();

    expect(screen.queryByLabelText(/^New name/)).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Customize" }));
    expect(within(things).getByRole("checkbox", { name: "See" })).toBeEnabled();
    await user.click(within(things).getByRole("checkbox", { name: "See" }));
    await user.type(screen.getByLabelText(/^New name/), "Writer");
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() =>
      expect(bodyOf("PUT", `${BASE}/people/u1`)).toEqual({
        revision: "k1",
        changes: [
          { section: "ticks", row: "a.write", column: "on", value: true },
          { section: "ticks", row: "a.read", column: "on", value: false },
        ],
        fields: { level: "high", name: "Writer" },
        mode: true,
      }),
    );
    await waitFor(() => expect(screen.getByText("Message sent.")).toBeInTheDocument());
  });


  it("switches the ticks at once when the choice changes, before any mode, and back again", async () => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    serve({ [`GET ${BASE}/people`]: FILTERED_PEOPLE, [`GET ${BASE}/people/u1`]: checklistCard() });
    renderSurface(SECTION_SURFACE);
    await waitFor(() => expect(screen.getByRole("rowheader", { name: "Ann" })).toBeInTheDocument());
    await user.click(screen.getByRole("rowheader", { name: "Ann" }));
    const things = await screen.findByRole("group", { name: "Things" });
    const see = () => within(things).getByRole<HTMLInputElement>("checkbox", { name: "See" });
    const change = () => within(things).getByRole<HTMLInputElement>("checkbox", { name: "Change" });
    expect([see().checked, change().checked]).toEqual([true, false]);

    await user.click(screen.getByRole("combobox", { name: "Level" }));
    await user.click(screen.getByRole("option", { name: "Nothing" }));
    await waitFor(() => expect([see().checked, change().checked]).toEqual([false, false]));

    await user.click(screen.getByRole("combobox", { name: "Level" }));
    await user.click(screen.getByRole("option", { name: "High" }));
    await waitFor(() => expect([see().checked, change().checked]).toEqual([true, true]));

    await user.click(screen.getByRole("combobox", { name: "Level" }));
    await user.click(screen.getByRole("option", { name: "Low" }));
    await waitFor(() => expect([see().checked, change().checked]).toEqual([true, false]));
    expect(screen.queryByRole("button", { name: "Save changes" })).not.toBeInTheDocument();
  });
  it("folds a collapsible section, asks while a field holds the value and opens a row's linked item", async () => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    serve({
      [`GET ${BASE}/people`]: FILTERED_PEOPLE,
      [`GET ${BASE}/people/u1`]: checklistCard(),
      [`GET ${BASE}/people/u1~b`]: checklistCard({ title: "Settings in Branch B", sections: [] }),
      [`PUT ${BASE}/people/u1`]: { ok: true },
    });
    renderSurface(SECTION_SURFACE);
    await waitFor(() => expect(screen.getByRole("rowheader", { name: "Ann" })).toBeInTheDocument());
    await user.click(screen.getByRole("rowheader", { name: "Ann" }));

    const fold = await screen.findByRole("button", { name: "Per site (optional)" });
    expect(fold).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("table", { name: "Per site (optional)" })).not.toBeInTheDocument();
    await user.click(fold);
    expect(screen.getByRole("table", { name: "Per site (optional)" })).toBeInTheDocument();

    await user.click(screen.getByRole("combobox", { name: "Level" }));
    await user.click(screen.getByRole("option", { name: "Nothing" }));
    expect(screen.getByRole("button", { name: "Details: Branch B" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent("Nothing anywhere. Save?");
    await user.click(within(dialog).getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(requests("PUT", `${BASE}/people/u1`)).toBe(1));

    await waitFor(() => expect(screen.getByRole("button", { name: "Details: Branch B" })).toBeEnabled());
    await user.click(screen.getByRole("button", { name: "Details: Branch B" }));
    await waitFor(() => expect(screen.getByRole("heading", { name: "Branch B" })).toBeInTheDocument());
    expect(requests("GET", `${BASE}/people/u1~b`)).toBe(1);
  });
});

function expandingCard() {
  const ticks = (key: string, column: string, low: boolean) => ({
    key,
    title: `Detail ${key}`,
    row_header: "Entry",
    group_header: "Area",
    columns: [{ id: column, label: "On", mode_label: "Adjust" }],
    rows: [
      { id: "a.read", label: "Read things", group: "Things" },
      { id: "a.write", label: "Write things", group: "Things" },
    ],
    cells: [
      { row: "a.read", column, kind: "check", value: true, editable: true, mode_gated: true },
      { row: "a.write", column, kind: "check", value: !low, editable: true, mode_gated: true },
    ],
  });
  const effects = (section: string, column: string) => ({
    low: { cells: [{ section, row: "a.read", column, value: true }, { section, row: "a.write", column, value: false }] },
    high: { cells: [{ section, row: "a.read", column, value: true }, { section, row: "a.write", column, value: true }] },
    none: { cells: [{ section, row: "a.read", column, value: false }, { section, row: "a.write", column, value: false }] },
  });
  return {
    revision: "x1",
    sections: [
      {
        key: "spots",
        title: "Spots",
        row_header: "Spot",
        columns: [{ id: "level", label: "Level" }],
        rows: [
          { id: "n", label: "North", expands: ["detail_n", "extra_n"], expand_label: "Adjust", expand_hint: "Show North in detail" },
          { id: "s", label: "South", expands: ["detail_s"], expand_label: "Adjust", expand_hint: "Show South in detail" },
        ],
        cells: [
          { row: "n", column: "level", kind: "choice", value: "low", options: "levels", editable: true, effects: effects("detail_n", "on_n") },
          { row: "s", column: "level", kind: "choice", value: "high", options: "levels", editable: true, effects: effects("detail_s", "on_s") },
        ],
      },
      ticks("detail_n", "on_n", true),
      { key: "extra_n", title: "More of North", row_header: "Part", columns: [{ id: "v", label: "Value" }], rows: [{ id: "x", label: "X" }], cells: [{ row: "x", column: "v", kind: "text", value: "1" }] },
      ticks("detail_s", "on_s", false),
    ],
    choices: { levels: [{ value: "none", label: "None" }, { value: "low", label: "Low" }, { value: "high", label: "High" }] },
    fields: [{ key: "name_n", label: "New name", type: "text", required: true, column_mode: "on_n", value: "" }],
  };
}

describe("choice_grid choice effects and expanding rows", () => {
  beforeEach(() => {
    mockedFetchJson.mockReset();
  });

  it("expands one row's sections at a time and a row's choice sets their cells at once", async () => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    serve({ [`GET ${BASE}/people`]: FILTERED_PEOPLE, [`GET ${BASE}/people/u1`]: expandingCard(), [`PUT ${BASE}/people/u1`]: { ok: true } });
    renderSurface(SECTION_SURFACE);
    await waitFor(() => expect(screen.getByRole("rowheader", { name: "Ann" })).toBeInTheDocument());
    await user.click(screen.getByRole("rowheader", { name: "Ann" }));

    const spotsTable = await screen.findByRole("table", { name: "Spots" });
    const north = within(spotsTable).getByRole("row", { name: /North/ });
    expect(north).toHaveAttribute("title", "Show North in detail");
    expect(north).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("table", { name: "Detail detail_n" })).not.toBeInTheDocument();
    expect(screen.queryByRole("table", { name: "More of North" })).not.toBeInTheDocument();

    await user.click(within(north).getByRole("rowheader", { name: "North" }));
    expect(north).toHaveAttribute("aria-expanded", "true");
    expect(north).toHaveClass("is-selected");
    const detail = await screen.findByRole("table", { name: "Detail detail_n" });
    expect(screen.getByRole("table", { name: "More of North" })).toBeInTheDocument();
    expect(within(detail).getByRole("columnheader", { name: "Area" })).toBeInTheDocument();
    expect(within(detail).getByRole("img", { name: "Read things, On: Yes" })).toBeInTheDocument();
    expect(within(detail).queryByRole("img", { name: "Write things, On: Yes" })).not.toBeInTheDocument();

    await user.click(screen.getByRole("combobox", { name: "North, Level" }));
    await user.click(screen.getByRole("option", { name: "High" }));
    await waitFor(() => expect(within(detail).getByRole("img", { name: "Write things, On: Yes" })).toBeInTheDocument());
    // Choosing in the row is the choice's, not a click that folds the row.
    expect(north).toHaveAttribute("aria-expanded", "true");

    await user.click(within(detail).getByRole("button", { name: "Adjust: On" }));
    await user.click(within(detail).getByRole("checkbox", { name: "Read things, On" }));
    await user.type(screen.getByLabelText(/^New name/), "Mid");
    await user.click(within(detail).getByRole("button", { name: "Adjust: On" }));
    // Leaving the column's mode keeps what the row's choice set there.
    await waitFor(() => expect(within(detail).getByRole("img", { name: "Read things, On: Yes" })).toBeInTheDocument());
    expect(within(detail).getByRole("img", { name: "Write things, On: Yes" })).toBeInTheDocument();

    await user.click(within(spotsTable).getByRole("rowheader", { name: "South" }));
    await waitFor(() => expect(screen.getByRole("table", { name: "Detail detail_s" })).toBeInTheDocument());
    expect(screen.queryByRole("table", { name: "Detail detail_n" })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() =>
      expect(bodyOf("PUT", `${BASE}/people/u1`)).toEqual({
        revision: "x1",
        changes: [
          { section: "spots", row: "n", column: "level", value: "high" },
          { section: "detail_n", row: "a.write", column: "on_n", value: true },
        ],
        column_modes: [],
        fields: {},
      }),
    );
  });
});

describe("choice_grid width shares, centered ticks and a column's mode on the section heading", () => {
  beforeEach(() => {
    mockedFetchJson.mockReset();
  });

  function card() {
    const base = expandingCard();
    const [spots, detail, ...rest] = base.sections as Record<string, unknown>[];
    return {
      ...base,
      sections: [
        {
          ...spots,
          row_header_width: 40,
          columns: [{ id: "kind", label: "Kind", width: 20 }, { id: "level", label: "Level", width: 40 }],
          cells: [...(spots.cells as unknown[]), { row: "n", column: "kind", kind: "text", value: "Open" }, { row: "s", column: "kind", kind: "text", value: "Open" }],
        },
        {
          ...detail,
          group_width: 20,
          row_header_width: 45,
          mode_column: "on_n",
          columns: [{ id: "on_n", label: "On", mode_label: "Adjust", mode_on_label: "Adjusting…", description: "Change the marks, then name them.", width: 35, align: "center" }],
        },
        ...rest,
      ],
    };
  }

  it("keeps width shares, opens a row from the keyboard and edits the ticks from the heading's toggle", async () => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    serve({ [`GET ${BASE}/people`]: FILTERED_PEOPLE, [`GET ${BASE}/people/u1`]: card(), [`PUT ${BASE}/people/u1`]: { ok: true } });
    renderSurface(SECTION_SURFACE);
    await waitFor(() => expect(screen.getByRole("rowheader", { name: "Ann" })).toBeInTheDocument());
    await user.click(screen.getByRole("rowheader", { name: "Ann" }));

    const spots = await screen.findByRole("table", { name: "Spots" });
    expect(spots).toHaveClass("fs-choice-grid-sized");
    expect(within(spots).getByRole("columnheader", { name: "Spot" })).toHaveStyle({ width: "40%" });
    expect(within(spots).getByRole("columnheader", { name: "Kind" })).toHaveStyle({ width: "20%" });
    expect(within(spots).getByRole("columnheader", { name: "Level" })).toHaveStyle({ width: "40%" });
    expect(within(spots).queryByRole("button", { name: /Adjust/ })).not.toBeInTheDocument();
    const north = within(spots).getByRole("row", { name: /North/ });
    expect(north).toHaveAttribute("title", "Show North in detail");
    north.focus();
    await user.keyboard("{Enter}");
    expect(north).toHaveAttribute("aria-expanded", "true");

    const detail = await screen.findByRole("table", { name: "Detail detail_n" });
    expect(within(detail).getByRole("columnheader", { name: "Area" })).toHaveStyle({ width: "20%" });
    expect(within(detail).getByRole("columnheader", { name: "Entry" })).toHaveStyle({ width: "45%" });
    expect(within(detail).getByRole("columnheader", { name: /On/ })).toHaveClass("fs-choice-grid-center");
    expect(within(detail).queryByRole("checkbox")).not.toBeInTheDocument();
    const toggle = screen.getByRole("button", { name: "Adjust" });
    expect(toggle).toHaveClass("primary");
    expect(screen.getAllByText("Change the marks, then name them.")).toHaveLength(1);
    expect(screen.queryByLabelText(/^New name/)).not.toBeInTheDocument();

    await user.click(toggle);
    // On: a badge, not a button; only Discard or Save ends the mode.
    expect(screen.queryByRole("button", { name: /Adjust/ })).not.toBeInTheDocument();
    const badge = screen.getByText("Adjusting…");
    await user.click(badge);
    expect(screen.getByText("Adjusting…")).toBeInTheDocument();
    // Being in the mode is an unsaved change: the bar shows, kept in view.
    expect(screen.getByText("1 unsaved changes")).toBeInTheDocument();
    expect(screen.getAllByRole("status").some((element) => element.classList.contains("fs-choice-grid-savebar"))).toBe(true);
    // The hint, besides the column's own description for assistive technology.
    expect(screen.getAllByText("Change the marks, then name them.")).toHaveLength(2);
    expect(within(detail).getAllByRole("checkbox")).toHaveLength(2);
    await user.click(within(detail).getByRole("checkbox", { name: "Write things, On" }));
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    expect(screen.getByText("Fill in New name.")).toBeInTheDocument();
    await user.type(screen.getByLabelText(/^New name/), "Mid");
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() =>
      expect(bodyOf("PUT", `${BASE}/people/u1`)).toEqual({
        revision: "x1",
        changes: [{ section: "detail_n", row: "a.write", column: "on_n", value: true }],
        column_modes: ["on_n"],
        fields: { name_n: "Mid" },
      }),
    );
  });
});

describe("choice_grid field values set by a row's choice and the leave question", () => {
  beforeEach(() => {
    mockedFetchJson.mockReset();
  });

  function namingCard() {
    const base = expandingCard();
    const [spots, ...rest] = base.sections as Record<string, unknown>[];
    const cells = (spots.cells as Record<string, unknown>[]).map((cell) =>
      cell.row === "n"
        ? { ...cell, effects: { ...(cell.effects as Record<string, unknown>), high: { ...((cell.effects as Record<string, Record<string, unknown>>).high), fields: { name_n: "Shared" } } } }
        : cell,
    );
    return {
      ...base,
      sections: [{ ...spots, cells }, ...rest],
      notices: [{ text: "Used by 3: all of them change.", tone: "warning", column_mode: "on_n", visible_when: { field: "name_n", values: ["Shared"] } }],
    };
  }

  it("lets a row's choice set a field and shows a notice only in its column's mode", async () => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    serve({ [`GET ${BASE}/people`]: FILTERED_PEOPLE, [`GET ${BASE}/people/u1`]: namingCard() });
    renderSurface(SECTION_SURFACE);
    await waitFor(() => expect(screen.getByRole("rowheader", { name: "Ann" })).toBeInTheDocument());
    await user.click(screen.getByRole("rowheader", { name: "Ann" }));
    const spots = await screen.findByRole("table", { name: "Spots" });
    await user.click(within(spots).getByRole("rowheader", { name: "North" }));
    const detail = await screen.findByRole("table", { name: "Detail detail_n" });

    await user.click(screen.getByRole("combobox", { name: "North, Level" }));
    await user.click(screen.getByRole("option", { name: "High" }));
    expect(screen.queryByText("Used by 3: all of them change.")).not.toBeInTheDocument();

    await user.click(within(detail).getByRole("button", { name: "Adjust: On" }));
    expect(screen.getByLabelText(/^New name/)).toHaveValue("Shared");
    expect(screen.getByText("Used by 3: all of them change.")).toBeInTheDocument();
    await user.clear(screen.getByLabelText(/^New name/));
    await user.type(screen.getByLabelText(/^New name/), "Other");
    expect(screen.queryByText("Used by 3: all of them change.")).not.toBeInTheDocument();
  });

  it("asks before leaving with unsaved changes, in the app and when the tab closes", async () => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    serve({ [`GET ${BASE}/people`]: FILTERED_PEOPLE, [`GET ${BASE}/people/u1`]: expandingCard() });
    const page = { key: "acme_grid", page_key: "acme_grid", title: "Access", path: "/settings/acme-grid", control_surface: SECTION_SURFACE };
    const router = createMemoryRouter(
      [
        {
          path: "/settings/acme-grid",
          element: (
            <>
              <Link to="/elsewhere">Elsewhere</Link>
              <RegisteredSettingsResourceAdminPage page={page} />
            </>
          ),
        },
        { path: "/elsewhere", element: <p>Somewhere else</p> },
      ],
      { initialEntries: ["/settings/acme-grid"] },
    );
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}><RouterProvider router={router} /></QueryClientProvider>);
    await waitFor(() => expect(screen.getByRole("rowheader", { name: "Ann" })).toBeInTheDocument());
    await user.click(screen.getByRole("rowheader", { name: "Ann" }));
    await user.click(await screen.findByRole("combobox", { name: "North, Level" }));
    await user.click(screen.getByRole("option", { name: "High" }));

    const unload = new Event("beforeunload", { cancelable: true });
    globalThis.dispatchEvent(unload);
    expect(unload.defaultPrevented).toBe(true);

    await user.click(screen.getByRole("link", { name: "Elsewhere" }));
    const question = await screen.findByRole("alertdialog");
    expect(question).toHaveTextContent("You have unsaved changes. Leave without saving?");
    await user.click(within(question).getByRole("button", { name: "Stay" }));
    expect(screen.queryByText("Somewhere else")).not.toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "North, Level" })).toHaveTextContent("High");

    await user.click(screen.getByRole("link", { name: "Elsewhere" }));
    await user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Leave without saving" }));
    await waitFor(() => expect(screen.getByText("Somewhere else")).toBeInTheDocument());
  });

  it("draws a list beside the open item and opens the first item at once", async () => {
    serve({
      [`GET ${BASE}/things`]: { items: [{ id: "a", label: "Alpha" }, { id: "b", label: "Beta" }] },
      [`GET ${BASE}/things/a`]: { title: "Alpha", columns: [{ id: "v", label: "Value" }], rows: [{ id: "r", label: "Row of A" }], cells: [] },
    });
    renderSurface({
      kind: "choice_grid",
      grids: [{ key: "things", title: "Things", list: { list_path: `${BASE}/things`, layout: "side" }, data_path: `${BASE}/things/{item}` }],
    });

    await waitFor(() => expect(screen.getByRole("rowheader", { name: "Row of A" })).toBeInTheDocument());
    // Beside the list there is no Close: the open item is the list's selection.
    expect(screen.queryByRole("button", { name: "Close" })).not.toBeInTheDocument();
    expect(screen.getByRole("row", { name: /Alpha/ })).toHaveAttribute("aria-current", "true");
  });

  it("opens the item named in the page address, links back and shows row badges", async () => {
    globalThis.history.pushState({}, "", "/settings/acme-grid?item=u%207");
    serve({
      [`GET ${BASE}/access/u%207`]: {
        title: "Ann",
        back: { label: "Users & access", path: "/settings/users" },
        columns: [{ id: "role", label: "Role" }],
        rows: [{ id: "wf", label: "Invoices", badges: [{ label: "Approver: step Sign", tone: "success", path: "/registry/workflows/inv" }, { label: "Bad", path: "/api/x" }] }],
        cells: [],
      },
    });
    renderSurface({ kind: "choice_grid", grids: [{ key: "access", title: "Access", item_from_query: true, data_path: `${BASE}/access/{item}` }] });

    await waitFor(() => expect(screen.getByRole("link", { name: "Users & access" })).toHaveAttribute("href", "/settings/users"));
    expect(screen.getByRole("link", { name: "Approver: step Sign" })).toHaveAttribute("href", "/registry/workflows/inv");
    // A badge never links to an API path.
    expect(screen.queryByRole("link", { name: "Bad" })).not.toBeInTheDocument();
    expect(screen.getByText("Bad")).toBeInTheDocument();
    globalThis.history.pushState({}, "", "/");
  });

  it("shows the inherited value of the row above, resets an override and asks before a confirmed choice", async () => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    globalThis.history.pushState({}, "", "/settings/acme-grid?item=u1");
    serve({
      [`GET ${BASE}/access/u1`]: {
        revision: "r1",
        inherited_template: "{value} (inherited)",
        changes_filter_label: "Show only changes",
        columns: [{ id: "role", label: "Role" }],
        rows: [
          { id: "company", label: "Main", expanded: true },
          { id: "project", label: "Billing", parent: "company", expanded: true },
          { id: "flow", label: "Invoices", parent: "project" },
        ],
        cells: [
          { row: "company", column: "role", kind: "choice", options: "roles", value: "operator", editable: true },
          { row: "project", column: "role", kind: "choice", options: "roles", value: "", editable: true, inherited_when: "", inherit_parent: true, resettable: true },
          {
            row: "flow",
            column: "role",
            kind: "choice",
            options: "roles",
            value: "viewer",
            editable: true,
            inherited_when: "",
            inherit_parent: true,
            resettable: true,
            confirm: { none: "Ann is an approver here. Continue?" },
          },
        ],
        choices: { roles: [{ value: "viewer", label: "Viewer" }, { value: "operator", label: "Operator" }, { value: "none", label: "No access" }] },
      },
      [`PUT ${BASE}/access/u1`]: { ok: true },
    });
    renderSurface({
      kind: "choice_grid",
      grids: [{ key: "access", title: "Access", item_from_query: true, data_path: `${BASE}/access/{item}`, save_path: `${BASE}/access/{item}` }],
    });

    const project = await screen.findByRole("combobox", { name: "Billing, Role" });
    expect(project).toHaveTextContent("Operator (inherited)");
    await user.click(screen.getByRole("combobox", { name: "Main, Role" }));
    await user.click(screen.getByRole("option", { name: "Viewer" }));
    expect(screen.getByRole("combobox", { name: "Billing, Role" })).toHaveTextContent("Viewer (inherited)");

    // "Show only changes" keeps the changed company and the overriding workflow.
    await user.click(screen.getByRole("checkbox", { name: "Show only changes" }));
    expect(screen.getByRole("rowheader", { name: /Invoices/ })).toBeInTheDocument();
    await user.click(screen.getByRole("checkbox", { name: "Show only changes" }));

    await user.click(screen.getByRole("combobox", { name: "Invoices, Role" }));
    await user.click(screen.getByRole("option", { name: "No access" }));
    const question = await screen.findByRole("alertdialog");
    expect(question).toHaveTextContent("Ann is an approver here. Continue?");
    await user.click(within(question).getByRole("button", { name: "Continue" }));
    expect(screen.getByRole("combobox", { name: "Invoices, Role" })).toHaveTextContent("No access");

    await user.click(screen.getByRole("button", { name: /^Reset: Invoices, Role/ }));
    expect(screen.getByRole("combobox", { name: "Invoices, Role" })).toHaveTextContent("Viewer (inherited)");
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(requests("PUT", `${BASE}/access/u1`)).toBe(1));
    expect(bodyOf("PUT", `${BASE}/access/u1`)).toMatchObject({
      revision: "r1",
      changes: expect.arrayContaining([
        { row: "company", column: "role", value: "viewer" },
        { row: "flow", column: "role", value: "" },
      ]),
    });
    globalThis.history.pushState({}, "", "/");
  });

  it("groups a side list under folding headings, pages each group and edits the name in the heading", async () => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    const many = Array.from({ length: 12 }, (_, index) => ({ id: `c${index}`, label: `Own ${index}`, group: "Own items" }));
    serve({
      [`GET ${BASE}/roles`]: {
        page_size: 10,
        page_description: "What each role can do.",
        page_link: { label: "Users & access", path: "/settings/users" },
        items: [{ id: "viewer", label: "Viewer", group: "Built in" }, ...many],
      },
      [`GET ${BASE}/roles/viewer`]: { title: "Viewer", description: "Sees things.", status: "Built in · Used by 1 person", rows: [], columns: [], cells: [] },
      [`GET ${BASE}/roles/c0`]: {
        title: "Own 0",
        title_field: "name",
        status: "Own item · Not used",
        fields: [{ key: "name", label: "Name", type: "text", value: "Own 0", required: true }],
        rows: [],
        columns: [],
        cells: [],
      },
    });
    renderSurface({
      kind: "choice_grid",
      grids: [{ key: "roles", title: "Roles", list: { list_path: `${BASE}/roles`, layout: "side" }, data_path: `${BASE}/roles/{item}` }],
    });

    await waitFor(() => expect(screen.getByText("Built in · Used by 1 person")).toBeInTheDocument());
    expect(screen.getByRole("link", { name: "Users & access" })).toHaveAttribute("href", "/settings/users");
    expect(screen.getAllByText("Viewer")).toHaveLength(2);
    expect(screen.getByRole("row", { name: /Own 9/ })).toBeInTheDocument();
    expect(screen.queryByRole("row", { name: /Own 10/ })).not.toBeInTheDocument();
    await user.click(screen.getAllByRole("button", { name: "Next page" })[0]);
    expect(screen.getByRole("row", { name: /Own 11/ })).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Built in/ }));
    expect(screen.getByRole("button", { name: /Built in/ })).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("row", { name: /^Viewer/ })).not.toBeInTheDocument();

    await user.click(screen.getAllByRole("button", { name: "Previous page" })[0]);
    await user.click(screen.getByRole("row", { name: /Own 0/ }));
    await waitFor(() => expect(screen.getByRole("textbox", { name: "Name" })).toHaveValue("Own 0"));
    expect(screen.getByText("Own item · Not used")).toBeInTheDocument();
    globalThis.sessionStorage.clear();
  });

  it("asks before a grid's own mode unlocks its cells, as a warning that wants the name typed", async () => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    // The shape a module serves for a shared item: gated ticks, a gated notice, a mode that warns.
    serve({
      [`GET ${BASE}/matrix`]: {
        revision: "r1",
        title: "Shared item",
        mode: {
          label: "Unlock",
          confirm_title: "Careful: shared item",
          confirm: "This changes it everywhere.",
          confirm_tone: "danger",
          confirm_type_to_continue: "Shared",
          confirm_action_label: "Change it",
        },
        notices: [{ text: "Applies everywhere.", tone: "warning", mode_gated: true }],
        sections: [
          {
            key: "permissions",
            columns: [{ id: "on", label: "On" }],
            rows: [{ id: "a", label: "A" }],
            cells: [{ row: "a", column: "on", kind: "check", value: false, editable: true, mode_gated: true }],
          },
        ],
      },
    });
    renderSurface({ kind: "choice_grid", grids: [{ key: "matrix", title: "Matrix", data_path: `${BASE}/matrix`, save_path: `${BASE}/matrix` }] });

    await waitFor(() => expect(screen.getByRole("checkbox", { name: "A, On" })).toBeDisabled());
    expect(screen.queryByText("Applies everywhere.")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Unlock" })).toHaveAttribute("aria-pressed", "false");

    await user.click(screen.getByRole("button", { name: "Unlock" }));
    const question = await screen.findByRole("alertdialog");
    expect(question).toHaveTextContent("Careful: shared item");
    expect(question).toHaveTextContent("This changes it everywhere.");
    await waitFor(() => expect(within(question).getByRole("button", { name: "Cancel" })).toHaveFocus());
    const go = within(question).getByRole("button", { name: "Change it" });
    expect(go).toBeDisabled();
    await user.type(within(question).getByRole("textbox", { name: "Type Shared to continue" }), "Share");
    expect(go).toBeDisabled();
    await user.click(within(question).getByRole("button", { name: "Cancel" }));
    expect(screen.getByRole("checkbox", { name: "A, On" })).toBeDisabled();
    expect(screen.queryByText("Applies everywhere.")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Unlock" }));
    const again = await screen.findByRole("alertdialog");
    await user.type(within(again).getByRole("textbox", { name: "Type Shared to continue" }), "Shared");
    await user.click(within(again).getByRole("button", { name: "Change it" }));
    await waitFor(() => expect(screen.getByRole("checkbox", { name: "A, On" })).toBeEnabled());
    expect(screen.getByText("Applies everywhere.")).toBeInTheDocument();
  });
});

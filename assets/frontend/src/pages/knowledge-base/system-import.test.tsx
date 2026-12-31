import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchJson } from "@/lib/http/client";
import { HttpError } from "@/lib/http/errors";
import { readFolder } from "@/pages/knowledge-base/system-folder";
import { base, basesView, card, content, open, sent, serve } from "@/test/knowledge-base";

vi.mock("@/lib/http/client", async (original) => ({ ...(await original<object>()), fetchJson: vi.fn() }));

beforeEach(() => {
  vi.mocked(fetchJson).mockReset();
});

const field = (key: string, label: string, kind: string, form_kind: string, widget: string, more: object = {}) => ({
  key, label, kind, form_kind, widget, required: false, options: [], fields: [], filter_type: "", column: false, search: true, meaning: true, filter: false, sort: false, import_key: false, option_labels: {}, hint: "", ...more,
});
const about = { stored_in: "Where it is stored", statuses: "Status values" };
const entity = {
  type: "entity",
  name: "Entity",
  text: { label: "Meaning", hint: "What one record is" },
  fields: [
    field("stored_in", "Where it is stored", "text", "string", "text", { required: true, hint: "The table with its schema" }),
    field("statuses", "Status values", "rows", "object_list", "repeater", {
      fields: [field("value", "Stored value", "text", "string", "text", { required: true }), field("meaning", "Meaning", "text", "string", "text", { required: true })],
    }),
    field("sources", "Where this is from", "rows", "object_list", "repeater", {
      fields: [field("place", "Place", "text", "string", "text"), field("about", "Confirms", "choices", "select_list", "multi_select", { options: Object.keys(about), option_labels: about })],
    }),
  ],
};
const manifest = { standard: "system-knowledge/v1", system: "system.shop", environment: "production", revision: "4f2c", studied_on: "2026-12-22", covered: ["The schema"], not_covered: ["The website"], studied_from: [{ kind: "documentation", place: "https://docs.example.test", version: "2.4", seen_on: "2026-12-20" }] };
const systemBase = {
  ...base,
  kind: "system",
  system: { standards: [{ version: "system-knowledge/v1", types: [entity] }], manifest, card_id: "s1", published_at: "2026-12-22T09:00:00Z" },
};
const standard = {
  version: "system-knowledge/v1",
  type: "entity",
  name: "Entity",
  absent: "",
  fields: { stored_in: "public.orders", statuses: [{ value: "4", meaning: "Cancelled" }], sources: [{ place: "schema.sql", about: ["stored_in"] }] },
};
const change = (card_key: string, title: string, name: string, corrected_here = false) => ({ card_key, title, type: "entity", change: name, corrected_here });
const checked = {
  ready: true,
  standard: "system-knowledge/v1",
  manifest,
  problems: [],
  upgrade: [],
  cards: [change("entity.order", "Order", "changed", true), change("entity.refund", "Refund", "new"), change("entity.basket", "Basket", "absent"), change("entity.customer", "Customer", "unchanged")],
  to_save: 4,
  seen: { draft: "none", changes: "a1", folder: "f1" },
  draft_id: null,
};

function inFolder(path: string, text: string): File {
  const file = new File([text], path.split("/").pop() ?? "");
  Object.defineProperty(file, "webkitRelativePath", { value: path });
  return file;
}
const FOLDER = [
  inFolder("shop/README.md", "Not a card"),
  inFolder("shop/docs/system/system-knowledge.yaml", "standard: system-knowledge/v1"),
  inFolder("shop/docs/system/cards/entity.order.md", "---"),
  inFolder("shop/docs/system/cards/old/entity.order.md", "old"),
];

describe("import of a system description", () => {
  it("sends only the description, also out of a whole repository", async () => {
    const chosen = await readFolder(FOLDER);
    expect(chosen).toEqual({ name: "system", count: 1, folder: { files: { "system-knowledge.yaml": "standard: system-knowledge/v1", "cards/entity.order.md": "---" } } });
    expect((await readFolder([FOLDER[0]])).folder.files).toEqual({});
  });

  it("says where the description comes from, until one is chosen", async () => {
    const user = userEvent.setup();
    serve({ "GET /b1": systemBase, "GET ": basesView(true), "POST /b1/import": checked });
    open("/knowledge/b1/import", "admin");
    const request = await screen.findByRole("group", { name: "Request for the assistant" });
    expect(request).toHaveTextContent("Flow Steward knowledge base “Services”");
    expect(request).toHaveTextContent("flow-steward-describe-system");
    expect(screen.getByRole("link", { name: "Get the plugin" })).toHaveAttribute("href", "/settings/account?tab=ai-agents");
    expect(screen.getByRole("heading", { name: "Did you receive a folder or a ZIP file?" })).toBeInTheDocument();
    expect(screen.queryByText(/system-knowledge\.yaml/)).not.toBeInTheDocument();

    await user.upload(screen.getByLabelText("choose a folder"), FOLDER);
    await screen.findByRole("table", { name: "Cards" });
    expect(screen.queryByRole("group", { name: "Request for the assistant" })).not.toBeInTheDocument();
  });

  it("shows what changes before it saves the draft", async () => {
    const user = userEvent.setup();
    serve({
      "GET /b1": systemBase,
      "GET ": basesView(true),
      "POST /b1/import": (body: Record<string, unknown>) => (body.save ? { ...checked, draft_id: "d1" } : checked),
      "GET /b1/drafts/d1": { id: "d1", base_id: "b1", base_name: "Services", status: "open", revision: 1, author: "admin", arrived_via: "import", comment: "", updated_at: "2026-12-22T09:00:00Z", can_publish: true, card_count: 0, batch: null, next_after: null, cards: [], proposals: { relation_kinds: [], types: [] } },
    });
    const router = open("/knowledge/b1/import", "admin");
    await user.upload(await screen.findByLabelText("choose a folder"), FOLDER);
    const table = await screen.findByRole("table", { name: "Cards" });
    const row = (name: string) => within(table).getByRole("row", { name: new RegExp(name) });
    expect(within(row("entity.refund")).getByText("New")).toBeInTheDocument();
    expect(within(row("entity.order")).getByText("Corrected here")).toBeInTheDocument();
    expect(within(row("entity.basket")).getByText("Not in the folder")).toBeInTheDocument();
    expect(within(row("entity.customer")).getByText("No changes")).toBeInTheDocument();
    expect(screen.getByText(/They are not deleted/)).toBeInTheDocument();
    expect(screen.getByText("The website")).toBeInTheDocument();
    expect(screen.getByText(/^https:\/\/docs.example.test · documentation · 2.4 · seen on /)).toBeInTheDocument();
    expect(sent("POST", "/b1/import").map((body) => body.save)).toEqual([undefined]);

    await user.click(screen.getByRole("button", { name: "Create a draft" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/knowledge/b1/drafts/d1"));
    const [first, second] = sent("POST", "/b1/import");
    expect(second).toEqual({ ...first, save: true, seen: checked.seen });
  });

  it("explains a draft that appeared meanwhile, shows the changes again and asks once more", async () => {
    const user = userEvent.setup();
    const now = { ...checked, cards: [change("entity.order", "Order of a client", "changed")], to_save: 1, seen: { draft: { draft_id: "d7", revision: 2, status: "open" }, changes: "b2", folder: "f1" } };
    let shown: object = checked;
    serve({
      "GET /b1": systemBase,
      "GET ": basesView(true),
      "POST /b1/import": (body: Record<string, unknown>) => {
        if (!body.save) return shown;
        if (JSON.stringify(body.seen) !== JSON.stringify(now.seen)) throw new HttpError({ status: 409, url: "", payload: { code: "knowledge_import_changed", changed: "draft" } });
        return { ...now, draft_id: "d8" };
      },
    });
    const router = open("/knowledge/b1/import", "admin");
    await user.upload(await screen.findByLabelText("choose a folder"), FOLDER);
    await screen.findByRole("table", { name: "Cards" });
    expect(screen.queryByText("You have an earlier import that is not published")).not.toBeInTheDocument();
    shown = now;
    await user.click(screen.getByRole("button", { name: "Create a draft" }));

    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Something changed after you checked the folder, so nothing was saved."));
    await waitFor(() => expect(screen.getByText("Order of a client")).toBeInTheDocument());
    expect(screen.getByRole("link", { name: "Open the earlier draft" })).toHaveAttribute("href", "/knowledge/b1/drafts/d7");
    expect(router.state.location.pathname).toBe("/knowledge/b1/import");
    expect(sent("POST", "/b1/import").filter((body) => body.save)).toHaveLength(1);

    await user.click(screen.getByRole("button", { name: "Create a draft" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/knowledge/b1/drafts/d8"));
    expect(sent("POST", "/b1/import").map((body) => body.seen)).toEqual([undefined, checked.seen, undefined, now.seen]);
  });

  it("names the file, the field and the reason, and saves nothing", async () => {
    const user = userEvent.setup();
    const problem = { file: "cards/entity.order.md", field: "statuses[1].meaning", code: "required", message: "“Meaning” is missing in this row", level: "error" };
    serve({ "GET /b1": systemBase, "POST /b1/import": { ...checked, ready: false, cards: [], to_save: 0, problems: [problem, { ...problem, field: "watch_out", code: "personal_data", message: "There is an email address", level: "warning" }] } });
    open("/knowledge/b1/import", "operator");
    await user.upload(await screen.findByLabelText("Folder or ZIP file of the description"), new File(["zip"], "shop.zip"));
    const errors = await screen.findByRole("table", { name: "Errors (1)" });
    expect(within(errors).getByText("cards/entity.order.md")).toBeInTheDocument();
    expect(within(errors).getByText("statuses[1].meaning")).toBeInTheDocument();
    expect(within(errors).getByText("“Meaning” is missing in this row")).toBeInTheDocument();
    expect(screen.getByRole("table", { name: "Check these places (1)" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Create a draft" })).not.toBeInTheDocument();
    expect(sent("POST", "/b1/import")).toEqual([{ archive: btoa("zip") }]);
  });

  it("shows and edits the fields the standard fixes", async () => {
    const user = userEvent.setup();
    const described = { ...content, title: "Order", sources: [], standard };
    serve({
      "GET /b1": systemBase,
      "GET ": basesView(true),
      "GET /b1/cards?limit=200": { total: 0, cards: [], next_cursor: null },
      "GET /b1/cards/c1": { ...card, title: "Order", relations: [], standard },
      "GET /b1/cards/c1/revisions": { card_id: "c1", card_key: "entity.order", published_revision: 1, owner_user_id: null, revisions: [{ revision: 1, current: true, author: "", published_by: "", published_at: "2026-12-22T09:00:00Z", arrived_via: "import", content: described }] },
      "POST /b1/publish": { cards: [{ card_id: "c1", revision: 2, change: "changed" }] },
    });
    open("/knowledge/b1/cards/c1", "admin");
    const facts = await screen.findByRole("region", { name: "Entity" });
    expect(within(facts).getByText("public.orders")).toBeInTheDocument();
    const sources = within(facts).getByRole("table", { name: "Where this is from" });
    expect(within(sources).getByRole("cell", { name: "Where it is stored" })).toBeInTheDocument();

    await user.click(screen.getByRole("link", { name: "Edit" }));
    const stored = await screen.findByRole("textbox", { name: /Where it is stored/ });
    expect(screen.getByText("The table with its schema")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add a source" })).not.toBeInTheDocument();
    await user.clear(stored);
    await user.type(stored, "public.sales");
    await user.click(screen.getByRole("button", { name: "Publish" }));
    await waitFor(() => expect(sent("POST", "/b1/publish")).toHaveLength(1));
    expect(sent("POST", "/b1/publish")[0].cards[0].standard).toEqual({ version: standard.version, type: "entity", fields: { ...standard.fields, stored_in: "public.sales" } });
  });

  it("leaves a card the system no longer has to a person", async () => {
    const user = userEvent.setup();
    const marked = { ...standard, absent: "marked" };
    serve({
      "GET /b1": systemBase,
      "GET /b1/cards/c1": { ...card, notices: ["absent_from_system"], relations: [], standard: marked },
      "GET /b1/cards/c1/revisions": { card_id: "c1", card_key: "entity.order", published_revision: 3, owner_user_id: null, revisions: [{ revision: 3, current: true, author: "", published_by: "", published_at: "2026-12-22T09:00:00Z", arrived_via: "import", content: { ...content, standard: marked } }] },
      "POST /b1/publish": { cards: [{ card_id: "c1", revision: 4, change: "changed" }] },
    });
    open("/knowledge/b1/cards/c1", "admin");
    await waitFor(() => expect(screen.getByText("No longer in the system")).toBeInTheDocument());
    await user.click(screen.getByRole("button", { name: "Keep the card" }));
    await waitFor(() => expect(sent("POST", "/b1/publish")).toHaveLength(1));
    expect(sent("POST", "/b1/publish")[0].cards[0]).toMatchObject({ card_id: "c1", base_revision: 3, title: content.title, standard: { absent: "kept", fields: standard.fields } });
  });
});

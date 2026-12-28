import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchJson } from "@/lib/http/client";
import { HttpError } from "@/lib/http/errors";
import { fileUse } from "@/pages/knowledge-base/system-folder";
import { base, basesView, content, open, sent, serve } from "@/test/knowledge-base";

vi.mock("@/lib/http/client", async (original) => ({ ...(await original<object>()), fetchJson: vi.fn() }));

beforeEach(() => {
  vi.mocked(fetchJson).mockReset();
});

const uploads = () =>
  vi.mocked(fetchJson).mock.calls
    .filter(([, init]) => init?.body instanceof FormData)
    .map(([url, init]) => ({ url: String(url), ...Object.fromEntries((init?.body as FormData).entries()) }));

/** `serve` reads JSON; a file goes as a form. */
function serveWithUpload(replies: Record<string, unknown>, answer: object) {
  serve(replies);
  const rest = vi.mocked(fetchJson).getMockImplementation();
  vi.mocked(fetchJson).mockImplementation(async (url, init) => {
    if (!(init?.body instanceof FormData)) return rest?.(url, init);
    if (answer instanceof Error) throw answer;
    return answer;
  });
}

const row = (number: number, more: object = {}) => ({
  card_id: `c${number}`, card_key: `0${number}`, owner_user_id: null, base_revision: 0, published_revision: 0, conflict: false, change: "new", content: { ...content, title: `Drill ${number}` }, published: null, errors: [], ...more,
});
const batch = { unchanged: 7, exported_on: "", problems: [], missing_count: 0, missing: [], older_cards: 0 };
const draft = (more: object = {}) => ({
  id: "d1", base_id: "b1", base_name: "Services", status: "open", revision: 3, author: "jonas", arrived_via: "mcp", comment: "", updated_at: "2026-12-22T09:00:00Z", can_publish: true, card_count: 2, counts: { new: 2, changed: 0, unchanged: 0 }, cards: [row(1), row(2)], next_after: null, batch, proposals: { relation_kinds: [], types: [] }, ...more,
});
const field = (key: string, label: string) => ({ key, label, kind: "number", required: true, filter: true, options: [], fields: [] });
const trip = (fields: object[]) => ({ id: "t1", name: "Trip", revision: 1, card_count: 0, list: { columns: [], filters: [], sort: "", chosen: false }, fields });
const problem = (line: number) => ({ line, card_key: `0${line}`, title: `Saw ${line}`, errors: [{ path: "fields.price", code: "invalid", message: "A number is expected" }] });
const pages = (first: object) => ({ "GET /b1": base, "GET ": basesView(true), "GET /b1/drafts": { drafts: [] }, "GET /b1/drafts/d1": first });

describe("a file of prepared cards", () => {
  it("tells an original from prepared cards by its name", () => {
    const use = (name: string) => fileUse(new File(["x"], name));
    expect([use("cards.jsonl"), use("cards.txt"), use("shop.zip"), use("Prices.XLSX"), use("scan.pdf")]).toEqual(["cards", "cards", "archive", "document", "document"]);
  });

  it("becomes a draft at once", async () => {
    const user = userEvent.setup();
    serveWithUpload(pages(draft()), { draft_id: "d1", cards: { new: 2, changed: 0, unchanged: 7 }, error_count: 0 });
    const router = open("/knowledge/b1/import", "operator");
    const file = new File(["{}"], "cards.jsonl");
    await user.upload(await screen.findByLabelText("File of prepared cards"), file);
    await waitFor(() => expect(router.state.location.pathname).toBe("/knowledge/b1/drafts/d1"));
    expect(uploads()).toEqual([{ url: "/api/knowledge-bases/b1/batches", file }]);
    await waitFor(() => expect(screen.getByText("New: 2. Changed: 0. Without changes: 7.")).toBeInTheDocument());
  });

  it("leaves an original document to the assistant", async () => {
    const user = userEvent.setup();
    serveWithUpload(pages(draft()), {});
    open("/knowledge/b1/import", "operator");
    await user.upload(await screen.findByLabelText("File of prepared cards"), new File(["x"], "Prices 2027.xlsx"));
    await waitFor(() => expect(screen.getByText("“Prices 2027.xlsx” is an original document")).toBeInTheDocument());
    expect(screen.getByRole("link", { name: "Open Documents" })).toHaveAttribute("href", "/knowledge/b1/files");
    expect(uploads()).toEqual([]);
  });

  it("says when there is nothing to save", async () => {
    const user = userEvent.setup();
    serveWithUpload(pages(draft()), { draft_id: null, cards: { new: 0, changed: 0, unchanged: 9 }, error_count: 0 });
    open("/knowledge/b1/import", "operator");
    await user.upload(await screen.findByLabelText("File of prepared cards"), new File(["{}"], "cards.jsonl"));
    await waitFor(() => expect(screen.getByText(/already says the same/)).toBeInTheDocument());
  });

  it("waits for every wrong line, which can be corrected or left out", async () => {
    const user = userEvent.setup();
    let problems = [problem(4), problem(9)];
    serve({
      ...pages({}),
      "GET /b1": { ...base, types: [trip([field("price", "Price")])] },
      "GET /b1/drafts/d1": () => draft({ batch: { ...batch, problems } }),
      "POST /b1/drafts/d1/leave-out": (body: Record<string, unknown>) => {
        problems = problems.filter((item) => !(body.lines as number[]).includes(item.line));
        return {};
      },
    });
    open("/knowledge/b1/drafts/d1", "admin");
    const table = await screen.findByRole("table", { name: "Lines of the file with errors (2)" });
    expect(within(table).getByRole("row", { name: /4 Saw 4.*Price: Enter a number\./ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Publish 2 cards" })).toBeDisabled();
    expect(screen.getByRole("link", { name: "Load corrected lines" })).toHaveAttribute("href", "/knowledge/b1/import?draft=d1&revision=3");
    await user.click(screen.getByRole("button", { name: "Leave out line 4" }));
    await screen.findByRole("table", { name: "Lines of the file with errors (1)" });
    await user.click(screen.getByRole("button", { name: "Leave out all" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Publish 2 cards" })).toBeEnabled());
    expect(sent("POST", "/b1/drafts/d1/leave-out")).toEqual([{ lines: [4], expected_revision: 3 }, { lines: [9], expected_revision: 3 }]);
  });

  it("adds corrected lines to the same draft", async () => {
    const user = userEvent.setup();
    serveWithUpload(pages(draft()), { draft_id: "d1", cards: { new: 2, changed: 0, unchanged: 0 }, error_count: 0 });
    open("/knowledge/b1/import?draft=d1&revision=3", "operator");
    await user.upload(await screen.findByLabelText("File of prepared cards"), new File(["{}"], "fixed.jsonl"));
    await waitFor(() => expect(uploads()[0]).toMatchObject({ draft_id: "d1", expected_revision: "3" }));
  });

  it("adds no lines to a draft that somebody changed meanwhile, and leads to it", async () => {
    const user = userEvent.setup();
    serveWithUpload(pages(draft({ revision: 4 })), new HttpError({ status: 409, url: "", payload: { code: "knowledge_draft_changed", revision: 4 } }));
    const router = open("/knowledge/b1/import?draft=d1&revision=3", "operator");
    await user.upload(await screen.findByLabelText("File of prepared cards"), new File(["{}"], "fixed.jsonl"));
    const refused = await screen.findByRole("alert");
    expect(refused).toHaveTextContent("The draft has changed since you looked at it, so nothing was added");
    await user.click(within(refused).getByRole("link", { name: "Open the draft" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/knowledge/b1/drafts/d1"));
  });

  it("asks before it publishes older data, and names the cards the file lacks", async () => {
    const user = userEvent.setup();
    serve({
      ...pages(draft({ batch: { ...batch, exported_on: "2026-11-29", older_cards: 1, missing_count: 30, missing: [{ card_id: "c7", title: "Old saw" }] } })),
      "POST /b1/drafts/d1/publish": { cards: [] },
    });
    open("/knowledge/b1/drafts/d1", "admin");
    await waitFor(() => expect(screen.getByText("Published cards that are not in the file: 30")).toBeInTheDocument());
    expect(screen.getByText(/nothing is deleted. Old saw…/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Publish 2 cards" }));
    expect(sent("POST", "/b1/drafts/d1/publish")).toEqual([]);
    await user.click(await screen.findByRole("button", { name: "Publish older data" }));
    await waitFor(() => expect(sent("POST", "/b1/drafts/d1/publish")).toEqual([{ expected_revision: 3, older_confirmed: true }]));
  });

  it("shows a large draft page by page", async () => {
    const user = userEvent.setup();
    const large = { card_count: 21, batch: null };
    serve({
      ...pages(draft(large)),
      "GET /b1/drafts/d1?limit=20&after=20": draft({ ...large, cards: [row(3)] }),
      "GET /b1/drafts/d1?limit=50&after=0": draft({ ...large, cards: [row(1), row(2), row(3)] }),
    });
    open("/knowledge/b1/drafts/d1", "admin");
    await waitFor(() => expect(screen.getByRole("button", { name: "Publish 21 cards" })).toBeInTheDocument());
    expect(screen.getByText("1–20 of 21")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Next page" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Drill 3" })).toBeInTheDocument());
    expect(screen.queryByRole("button", { name: "Drill 1" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Next page" })).toBeDisabled();
    await user.click(screen.getByRole("combobox", { name: "Rows per page" }));
    await user.click(screen.getByRole("option", { name: "50" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Drill 1" })).toBeInTheDocument());
    expect(screen.getByText("1–21 of 21")).toBeInTheDocument();
  });

  it("starts a draft again from its first page when somebody changed it between two pages", async () => {
    const user = userEvent.setup();
    const large = { card_count: 21, batch: null };
    let changed = false;
    serve({
      ...pages({}),
      "GET /b1/drafts/d1": () => draft({ ...large, revision: changed ? 4 : 3, cards: [row(1, { content: { ...content, title: changed ? "Drill, new price" : "Drill 1" } })] }),
      "GET /b1/drafts/d1?limit=20&after=20": () => {
        changed = true;
        return draft({ ...large, revision: 4, cards: [row(3)] });
      },
      "POST /b1/drafts/d1/publish": { cards: [] },
    });
    open("/knowledge/b1/drafts/d1", "admin");
    await screen.findByRole("button", { name: "Drill 1" });
    await user.click(screen.getByRole("button", { name: "Next page" }));
    await screen.findByRole("button", { name: "Drill, new price" });
    await user.click(screen.getByRole("button", { name: "Publish 21 cards" }));
    await waitFor(() => expect(sent("POST", "/b1/drafts/d1/publish")).toEqual([{ expected_revision: 4 }]));
  });

  it("does not let a decision about a type drop text that is not saved", async () => {
    const user = userEvent.setup();
    const proposed = { type_id: "t9", name: "Tour", card_count: 1, fields: [field("price", "Price")] };
    serve({
      ...pages(draft({ batch: null, card_count: 1, cards: [row(1)], proposals: { relation_kinds: [], types: [proposed] } })),
      "GET /b1": { ...base, types: [trip([field("cost", "Cost")])] },
    });
    open("/knowledge/b1/drafts/d1", "admin");
    const region = await screen.findByRole("region", { name: "New card type: Tour" });
    await user.click(within(region).getByRole("combobox", { name: "Or use one you have" }));
    await user.click(screen.getByRole("option", { name: "Trip" }));
    expect(within(region).getByRole("button", { name: "Use it instead" })).toBeEnabled();
    await user.type(screen.getByLabelText("Title"), " XL");
    expect(within(region).getByRole("button", { name: "Use it instead" })).toBeDisabled();
    expect(within(region).getByRole("button", { name: "Add this type" })).toBeDisabled();
    expect(within(region).getByText(/^Save the open card first/)).toBeInTheDocument();
    expect(screen.getByLabelText("Title")).toHaveValue("Drill 1 XL");
  });

  it("brings a proposed type, which an administrator adds or replaces", async () => {
    const user = userEvent.setup();
    const proposed = { type_id: "t9", name: "Tour", card_count: 2, fields: [field("price", "Price"), field("stars", "Stars")] };
    let types = [proposed, { ...proposed, type_id: "t8", name: "Cruise" }];
    const decided = (id: string) => () => {
      types = types.filter((item) => item.type_id !== id);
      return {};
    };
    serve({
      ...pages({}),
      "GET /b1": { ...base, types: [trip([field("cost", "price")])] },
      "GET /b1/drafts/d1": () => draft({ batch: null, proposals: { relation_kinds: [], types } }),
      "POST /b1/drafts/d1/types/t9": decided("t9"),
      "POST /b1/drafts/d1/types/t8": decided("t8"),
    });
    open("/knowledge/b1/drafts/d1", "admin");
    const first = await screen.findByRole("region", { name: "New card type: Tour" });
    expect(within(first).getAllByText("Number · required · filter in the list")).toHaveLength(2);
    expect(screen.getByRole("button", { name: "Publish 2 cards" })).toBeDisabled();
    await user.click(within(first).getByRole("button", { name: "Add this type" }));
    await waitFor(() => expect(screen.queryByRole("region", { name: "New card type: Tour" })).not.toBeInTheDocument());
    const second = screen.getByRole("region", { name: "New card type: Cruise" });
    await user.click(within(second).getByRole("combobox", { name: "Or use one you have" }));
    await user.click(screen.getByRole("option", { name: "Trip" }));
    expect(within(second).getByText("It has no such fields, so their values are left out: Stars")).toBeInTheDocument();
    await user.click(within(second).getByRole("button", { name: "Use it instead" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Publish 2 cards" })).toBeEnabled());
    expect(sent("POST", "/b1/drafts/d1/types/t9")).toEqual([{ expected_revision: 3, replace_with: "" }]);
    expect(sent("POST", "/b1/drafts/d1/types/t8")).toEqual([{ expected_revision: 3, replace_with: "t1" }]);
  });
});

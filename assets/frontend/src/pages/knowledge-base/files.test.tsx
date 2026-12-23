import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchJson } from "@/lib/http/client";
import { HttpError } from "@/lib/http/errors";
import { base, basesView, card, open, sent, serve } from "@/test/knowledge-base";

vi.mock("@/lib/http/client", async (original) => ({ ...(await original<object>()), fetchJson: vi.fn() }));

beforeEach(() => {
  vi.mocked(fetchJson).mockReset();
});

const version = (number: number, changes: object = {}) => ({
  version: number,
  file_name: "gate-enamel.pdf",
  content_type: "application/pdf",
  size_bytes: 2048 * number,
  document_date: null,
  arrived_via: "web",
  job_id: null,
  added_by: "Rasa",
  added_at: "2026-12-22T09:00:00Z",
  card_count: 1,
  removed_after: null,
  ...changes,
});
const file = { file_id: "f1", name: "gate-enamel.pdf", admins_only: false, latest_version: 2, can_open: true, card_count: 2, older_card_count: 1, versions: [version(2), version(1)] };
const files = { files: [file], unused_days: 30, can_add_version: true, size_bytes: { total: 6144, earlier_versions: 2048, unused: 0 }, own_copies: true };
const source = { title: "gate-enamel.pdf", url: "", file_id: "f1", version: 1, page: 3, latest_version: 2, removed: false, admins_only: false, can_open: true, content_type: "application/pdf", size_bytes: 2048, added_by: "Rasa", added_at: "2026-12-22T09:00:00Z", arrived_via: "mcp" };
const uploads = () => vi.mocked(fetchJson).mock.calls.filter(([url, init]) => String(url).endsWith("/files") && init?.method === "POST").map(([, init]) => Object.fromEntries((init?.body as FormData).entries()));
const pdf = () => new File(["two"], "gate-enamel.pdf", { type: "application/pdf" });

/** `serve` reads JSON bodies; an upload is a form. */
function serveWithUpload(replies: Record<string, unknown>, upload: (form: FormData) => unknown) {
  serve(replies);
  const rest = vi.mocked(fetchJson).getMockImplementation();
  vi.mocked(fetchJson).mockImplementation(async (url, init) => (init?.body instanceof FormData ? upload(init.body) : rest?.(url, init)));
}

describe("the documents of a base", () => {
  it("lists every version with its size and what the storage holds", async () => {
    serve({ "GET /b1": base, "GET /b1/files": files });
    open("/knowledge/b1/files", "admin");
    const table = await screen.findByRole("table", { name: "Documents" });
    expect(within(table).getAllByRole("button", { name: "gate-enamel.pdf" })).toHaveLength(2);
    expect(within(table).getByText("1, earlier")).toBeInTheDocument();
    expect(screen.getByText(/They take 6 KB: earlier versions 2 KB/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "How to do it" })).toHaveAttribute("href", expect.stringContaining("backing-up-stored-files"));
  });

  it("shows an operator neither the sizes nor what only administrators do", async () => {
    const user = userEvent.setup();
    serve({ "GET /b1": base, "GET /b1/files": { files: [{ ...file, admins_only: true, can_open: false }], unused_days: 30, can_add_version: false } });
    open("/knowledge/b1/files", "operator");
    await user.click(await screen.findByRole("button", { name: "Actions for gate-enamel.pdf" }));
    expect(screen.getByRole("menuitem", { name: "Cards made from this document" })).toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: "Delete" })).not.toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: "Add a newer version" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "gate-enamel.pdf" })).not.toBeInTheDocument();
    expect(screen.queryByText(/They take/)).not.toBeInTheDocument();
  });

  it("asks what a file of a known name is, and says who can open it", async () => {
    const user = userEvent.setup();
    let asked = false;
    serveWithUpload({ "GET /b1": base, "GET /b1/files": files }, () => {
      if (asked) return { file_id: "f1", name: "gate-enamel.pdf", version: 3 };
      asked = true;
      throw new HttpError({ status: 409, url: "", payload: { code: "knowledge_file_name_exists", file_id: "f1", name: "gate-enamel.pdf", latest_version: 2, can_add_version: true } });
    });
    open("/knowledge/b1/files", "admin");
    await user.click(await screen.findByRole("button", { name: "Add a document" }));
    expect(screen.getByText("Everybody who reads this base can open the document")).toBeInTheDocument();
    await user.upload(screen.getByLabelText("Add a document", { selector: "input" }), pdf());
    await user.click(screen.getByRole("button", { name: "Upload" }));
    await user.click(await screen.findByText("It is a newer version of that document"));
    await user.click(screen.getByRole("button", { name: "Upload" }));
    await waitFor(() => expect(uploads()).toHaveLength(2));
    expect(uploads()[0]).toMatchObject({ file_id: "", separate: "false", admins_only: "false" });
    expect(uploads()[1]).toMatchObject({ file_id: "f1", separate: "false" });
  });

  it.each([
    [{ admins_only: true, closed_now: true }, "It was open to every reader. Now only administrators can open it."],
    [{ admins_only: true, closed_now: false }, "Only administrators can open it."],
    [{ admins_only: false, closed_now: false }, "Everybody who reads this base can open it."],
  ])("says that the document was already there and who can open it: %j", async (stored, access) => {
    const user = userEvent.setup();
    serveWithUpload({ "GET /b1": base, "GET /b1/files": files }, () => ({ file_id: "f1", name: "price-list.pdf", version: 2, repeated: true, ...stored }));
    open("/knowledge/b1/files", "admin");
    await user.click(await screen.findByRole("button", { name: "Add a document" }));
    await user.upload(screen.getByLabelText("Add a document", { selector: "input" }), pdf());
    await user.click(screen.getByText("Administrators only"));
    await user.click(screen.getByRole("button", { name: "Upload" }));
    await waitFor(() => expect(screen.getByText("This base already has this document")).toBeInTheDocument());
    expect(screen.getByText("It is “price-list.pdf”, version 2. It was not stored again.")).toBeInTheDocument();
    expect(screen.getByText(access)).toBeInTheDocument();
    expect(uploads()[0]).toMatchObject({ admins_only: "true" });
    await user.click(screen.getByRole("button", { name: "Continue" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("names the open document that only an administrator can close", async () => {
    const user = userEvent.setup();
    serveWithUpload({ "GET /b1": base, "GET /b1/files": files }, () => {
      throw new HttpError({ status: 403, url: "", payload: { code: "knowledge_file_close_forbidden", name: "price-list.pdf" } });
    });
    open("/knowledge/b1/files", "operator");
    await user.click(await screen.findByRole("button", { name: "Add a document" }));
    await user.upload(screen.getByLabelText("Add a document", { selector: "input" }), pdf());
    await user.click(screen.getByText("Administrators only"));
    await user.click(screen.getByRole("button", { name: "Upload" }));
    await waitFor(() => expect(screen.getByText(/already has this document as “price-list.pdf”.*Ask an administrator to close it/)).toBeInTheDocument());
  });

  it("asks before all readers can open a document of administrators", async () => {
    const user = userEvent.setup();
    serve({ "GET /b1": base, "GET /b1/files": { ...files, files: [{ ...file, admins_only: true }] }, "PATCH /b1/files/f1": {} });
    open("/knowledge/b1/files", "admin");
    await user.click(await screen.findByRole("button", { name: "Actions for gate-enamel.pdf" }));
    await user.click(screen.getByRole("menuitem", { name: "Let all readers open it" }));
    const question = await screen.findByRole("alertdialog", { name: "Let all readers open “gate-enamel.pdf”?" });
    expect(within(question).getByText(/Who can read it now: All employees/)).toBeInTheDocument();
    expect(sent("PATCH", "/b1/files/f1")).toHaveLength(0);
    await user.click(within(question).getByRole("button", { name: "Let all readers open it" }));
    await waitFor(() => expect(sent("PATCH", "/b1/files/f1")).toEqual([{ admins_only: false }]));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
  });

  it("deletes a document only after naming how many cards it made", async () => {
    const user = userEvent.setup();
    serve({ "GET /b1": base, "GET /b1/files": files, "DELETE /b1/files/f1?version=2": {} });
    open("/knowledge/b1/files", "admin");
    await user.click(await screen.findByRole("button", { name: "Actions for gate-enamel.pdf" }));
    await user.click(screen.getByRole("menuitem", { name: "Delete" }));
    expect(screen.getByText(/2 cards were made from it/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Delete document" }));
    await waitFor(() => expect(sent("DELETE", "/b1/files/f1?version=2")).toHaveLength(1));
  });
});

describe("the documents of a card", () => {
  it("names the version and the place, and that a newer version exists", async () => {
    serve({ "GET /b1": base, "GET /b1/cards/c1": { ...card, notices: ["newer_source"], sources: [source] } });
    open("/knowledge/b1/cards/c1", "viewer");
    await waitFor(() => expect(screen.getByRole("button", { name: "gate-enamel.pdf" })).toBeInTheDocument());
    expect(screen.getByText("version 1, page 3")).toBeInTheDocument();
    expect(screen.getByText("Version 2 exists")).toBeInTheDocument();
    expect(screen.getByText(/Added by Rasa.*through an assistant/)).toBeInTheDocument();
  });

  it("sends the version and the page of a document and nothing the server added", async () => {
    const user = userEvent.setup();
    serve({
      "GET ": basesView(true),
      "GET /b1": base,
      "GET /b1/cards/c1/revisions": { card_id: "c1", revisions: [{ revision: 2, current: true, content: { ...card, relations: [], sources: [source] } }] },
      "POST /b1/publish": { cards: [{ card_id: "c1", revision: 3, change: "changed" }] },
    });
    open("/knowledge/b1/cards/c1/edit", "admin");
    const page = await screen.findByRole("spinbutton", { name: "Page of gate-enamel.pdf" });
    await user.clear(page);
    await user.type(page, "5");
    await user.click(screen.getByRole("button", { name: "Publish" }));
    await waitFor(() => expect(sent("POST", "/b1/publish")).toHaveLength(1));
    expect(sent("POST", "/b1/publish")[0].cards[0].sources).toEqual([{ file_id: "f1", version: 1, page: 5 }]);
  });
});

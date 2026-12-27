import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fetchJson } from "@/lib/http/client";
import { HttpError } from "@/lib/http/errors";
import { base, basesView, card, content, open, sent, serve } from "@/test/knowledge-base";

vi.mock("@/lib/http/client", async (original) => ({ ...(await original<object>()), fetchJson: vi.fn() }));

beforeEach(() => {
  vi.mocked(fetchJson).mockReset();
});

const row = (title: string) => ({ card_id: title, card_key: "card-1", owner_user_id: null, base_revision: 0, published_revision: 0, conflict: false, change: "new", content: { ...content, title }, published: null, errors: [] });
const draft = (revision: number, titles: string[]) => ({
  id: "d1", base_id: "b1", base_name: "Services", status: "submitted", revision, author: "jonas", arrived_via: "interface", comment: "", updated_at: "2026-12-22T09:00:00Z", can_publish: true,
  card_count: titles.length, batch: null, next_after: null, proposals: { relation_kinds: [], types: [] }, counts: { new: titles.length, changed: 0, unchanged: 0 }, cards: titles.map(row),
});
const changed = (code: string) => () => {
  throw new HttpError({ status: 409, url: "", payload: { code, revision: 2 } });
};

describe("work that arrived after the page was opened", () => {
  it("keeps a draft someone added to while the question was open, and shows the new cards", async () => {
    const user = userEvent.setup();
    let stored = draft(1, ["Parking", "Breakfast"]);
    serve({
      "GET ": basesView(true),
      "GET /b1": base,
      "GET /b1/drafts/d1": () => stored,
      "POST /b1/drafts/d1/discard": changed("knowledge_draft_changed"),
      "POST /b1/drafts/d1/return": changed("knowledge_draft_changed"),
    });
    open("/knowledge/b1/drafts/d1", "admin");
    await user.click(await screen.findByRole("button", { name: "Discard draft" }));
    stored = draft(2, ["Parking", "Breakfast", "An hour of work"]);
    const question = await screen.findByRole("alertdialog", { name: "Discard this draft?" });
    await user.click(within(question).getByRole("button", { name: "Discard draft" }));

    await waitFor(() => expect(within(question).getByText(/Someone changed this draft after you looked at it/)).toBeInTheDocument());
    await waitFor(() => expect(screen.getByText("An hour of work")).toBeInTheDocument());
    // The page has loaded the newer version, and the question is still about the older one.
    await user.click(within(question).getByRole("button", { name: "Discard draft" }));
    await waitFor(() => expect(sent("POST", "/b1/drafts/d1/discard")).toEqual([{ expected_revision: 1 }, { expected_revision: 1 }]));

    // Whoever has seen the new version may decide about it.
    await user.click(within(question).getByRole("button", { name: "Cancel" }));
    await user.click(screen.getByRole("button", { name: "Discard draft" }));
    const again = await screen.findByRole("alertdialog", { name: "Discard this draft?" });
    expect(within(again).queryByText(/Someone changed this draft/)).not.toBeInTheDocument();
    await user.click(within(again).getByRole("button", { name: "Discard draft" }));
    await waitFor(() => expect(sent("POST", "/b1/drafts/d1/discard")[2]).toEqual({ expected_revision: 2 }));
  });

  it.each([
    ["Discard draft", "Discard this draft?", "Discard draft", "discard"],
    ["Return", "Return the draft to jonas", "Return", "return"],
  ])("leaves the page after %s, also with text that was not saved", async (action, title, confirm, path) => {
    const user = userEvent.setup();
    let stored = draft(1, ["Parking"]);
    serve({
      "GET ": basesView(true),
      "GET /b1": base,
      "GET /b1/drafts/d1": () => stored,
      [`POST /b1/drafts/d1/${path}`]: () => { stored = draft(2, []); return { status: "done" }; },
    });
    const router = open("/knowledge/b1/drafts/d1", "admin");
    await user.type(await screen.findByLabelText(/^Title/), " in the yard");
    await user.click(screen.getByRole("button", { name: action }));
    const question = await screen.findByRole(path === "discard" ? "alertdialog" : "dialog", { name: title });
    if (path === "return") await user.type(within(question).getByRole("textbox"), "Add the price");
    await user.click(within(question).getByRole("button", { name: confirm }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/knowledge/b1"));
    expect(screen.queryByText("Leave without saving?")).not.toBeInTheDocument();
  });

  it("erases a card only as it was when the question was asked", async () => {
    const user = userEvent.setup();
    serve({
      "GET ": basesView(true),
      "GET /b1": base,
      "GET /b1/cards/c1": card,
      "GET /b1/cards/c1/files": { files: [] },
      "DELETE /b1/cards/c1?revision=2": changed("knowledge_card_changed"),
    });
    open("/knowledge/b1/cards/c1", "admin");
    await user.click(await screen.findByRole("button", { name: /^Actions for/ }));
    await user.click(screen.getByRole("menuitem", { name: /^Delete/ }));
    const question = await screen.findByRole("alertdialog");
    const confirm = within(question).queryByRole("textbox");
    if (confirm) await user.type(confirm, card.title);
    await user.click(within(question).getByRole("button", { name: /^Delete/ }));
    await waitFor(() => expect(within(question).getByText(/Someone published this card again after you opened it/)).toBeInTheDocument());
  });
});

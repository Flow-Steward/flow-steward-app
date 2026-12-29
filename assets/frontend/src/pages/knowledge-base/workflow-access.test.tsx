import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { base, basesView, card, history, open, revision, sent, serve } from "@/test/knowledge-base";

vi.mock("@/lib/http/client", () => ({ fetchJson: vi.fn() }));
beforeEach(() => {
  vi.clearAllMocks();
  globalThis.localStorage.clear();
});

const allowed = { ...base, workflow_read: true };
const listed = { ...card, summary: "", relations: undefined };
const page = (value: object) => ({
  "GET ": basesView(true, [value]),
  "GET /b1": value,
  "GET /b1/cards?sort=title&limit=50": { cards: [listed], total: 1, next_cursor: null },
  "GET /b1/drafts": { drafts: [] },
  "GET /relation-kinds": { kinds: [], types: [] },
});

async function openDialog(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole("button", { name: /actions/i }));
  await user.click(await screen.findByRole("menuitem", { name: "Use in workflows" }));
  return screen.findByRole("dialog", { name: "Use in workflows" });
}

describe("what workflows may do with a base", () => {
  it("names the workflows that stop before reading is switched off", async () => {
    const used = { read: true, update: false, workflows: [{ workflow_id: "answers", name: "Answer guests", reads: true, updates: false }] };
    serve({ ...page(allowed), "GET /b1/workflow-access": used, "PUT /b1/workflow-access": { ...used, read: false } });
    const user = userEvent.setup();
    open("/knowledge/b1", "admin");
    const dialog = await openDialog(user);
    await waitFor(() => expect(within(dialog).getByText("Workflows that use this base")).toBeInTheDocument());
    await user.click(within(dialog).getByText("Workflows can read it"));
    expect(within(dialog).getByRole("checkbox", { name: /Workflows can read it/ })).not.toBeChecked();
    expect(within(dialog).getByText("These workflows will stop working with this base")).toBeInTheDocument();
    expect(within(dialog).getByRole("link", { name: "Answer guests" })).toHaveAttribute("href", "/registry/workflows/answers");
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(sent("PUT", "/b1/workflow-access")).toEqual([{ read: false, update: false, only: false }]));
  });

  it("says who sees the runs that use a closed base", async () => {
    serve({ ...page({ ...base, audience: "operators" }), "GET /b1/workflow-access": { read: false, update: false, workflows: [] } });
    const user = userEvent.setup();
    open("/knowledge/b1", "admin");
    const dialog = await openDialog(user);
    expect(within(dialog).getByText("Only administrators see such runs in full")).toBeInTheDocument();
  });
});

describe("runs that used a card", () => {
  const runs = { runs: [{ job_id: "j1", step_id: "ask", action: "get", revision: 2, used_at: "2026-12-22T09:00:00Z", status: "completed", workflow_id: "answers", workflow_name: "Answer guests" }], more: false };
  const pages = { "GET /b1": base, "GET /b1/cards/c1/revisions": history(revision(2, true), revision(1, false)) };

  it("are shown to an administrator", async () => {
    serve({ ...pages, "GET /b1/cards/c1/runs": runs });
    open("/knowledge/b1/cards/c1/history", "admin");
    await waitFor(() => expect(screen.getByRole("link", { name: "Answer guests" })).toHaveAttribute("href", "/jobs/j1"));
  });

  it("are not asked for by an operator", async () => {
    serve(pages);
    open("/knowledge/b1/cards/c1/history", "operator");
    await waitFor(() => expect(screen.getByText("Published versions, newest first.")).toBeInTheDocument());
    expect(screen.queryByText("Used in runs")).not.toBeInTheDocument();
  });
});

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { base, basesView, card, kinds, open, sent, serve } from "@/test/knowledge-base";

vi.mock("@/lib/http/client", () => ({ fetchJson: vi.fn() }));
beforeEach(() => {
  vi.clearAllMocks();
  globalThis.localStorage.clear();
});

const set = {
  id: "s1",
  base_id: "b1",
  base_name: "Services",
  to_base_id: "b2",
  to_base_name: "Fasteners",
  status: "active",
  relation: "Usually fixed with",
  kind: "k1",
  workflow_id: "count-screws",
  workflow_name: "Count screws",
  author: "anna",
  note: "",
  counts: { links: 40, cards: 12, unknown: 3, wrong_type: 0, weaker: 0 },
  calculated_at: "2026-12-22T09:00:00Z",
};

describe("links counted from data", () => {
  it("are on the card with their cases, apart from what people wrote", async () => {
    const linked = { card_id: "c9", title: "Screw 4x40", strength: 3.2, cases: 14, path: "/knowledge/b2/cards/c9" };
    const group = { relation: "Usually fixed with", kind: "k1", base_id: "b2", base_name: "Fasteners", total: 12, calculated_at: set.calculated_at, linked_to: { card_id: "c1", kinds: ["k1:out"], hops: 1 }, cards: [linked] };
    serve({ "GET /b1": base, "GET /b1/cards/c1": { ...card, relations: [], computed_relations: [group] } });
    open("/knowledge/b1/cards/c1", "viewer");
    const list = await screen.findByRole("list", { name: "Usually fixed with, from data" });
    expect(within(list).getByRole("link", { name: "Screw 4x40" })).toHaveAttribute("href", linked.path);
    expect(within(list).getByText(/cases: 14/)).toBeInTheDocument();
    expect(within(list).getByRole("link", { name: "Show all: 12" })).toHaveAttribute("href", expect.stringContaining("linked_to=c1"));
    expect(screen.getByText(/Counted .*2026/)).toBeInTheDocument();
  });

  it("can be deleted by an administrator, who sees what was left out", async () => {
    serve({ "GET /relation-kinds": { kinds, types: [], computed_links: [set] }, "DELETE /computed-links/s1": {} });
    const user = userEvent.setup();
    open("/knowledge/relation-kinds", "admin");
    const row = await screen.findByRole("row", { name: /Count screws/ });
    expect(within(row).getByText(/unknown cards: 3/)).toBeInTheDocument();
    await user.click(within(row).getByRole("button", { name: "Delete" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByText(/The next run of the workflow counts these links again/)).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(sent("DELETE", "/computed-links/s1")).toHaveLength(1));
  });

  it("wait for an administrator when an assistant sent them", async () => {
    const waiting = { ...set, id: "s2", status: "waiting", workflow_id: "", workflow_name: "", author: "Oleg", note: "Jobs of 2026", links: [{ source: "Oak board", target: "Screw 4x40", strength: 3.2, cases: 14 }] };
    serve({ "GET ": basesView(true), "GET /review": { drafts: [], reports: [], computed_links: [waiting] }, "GET /unanswered": { questions: [] }, "POST /computed-links/s2/confirm": {} });
    const user = userEvent.setup();
    open("/knowledge/review", "admin");
    const row = await screen.findByRole("row", { name: /Oleg through an assistant/ });
    expect(within(row).getByText(/Oak board → Screw 4x40/)).toBeInTheDocument();
    await user.click(within(row).getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(sent("POST", "/computed-links/s2/confirm")).toHaveLength(1));
  });
});

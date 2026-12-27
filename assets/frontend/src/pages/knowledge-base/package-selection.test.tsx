import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { base, basesView, card, open, sent, serve } from "@/test/knowledge-base";

vi.mock("@/lib/http/client", () => ({ fetchJson: vi.fn() }));
beforeEach(() => {
  vi.clearAllMocks();
  globalThis.localStorage.clear();
});

const partners = {
  extension_id: "acme.field-guide",
  template_id: "partners",
  publisher: "Acme",
  name: "Partners",
  description: "Who you work with",
  kind: "catalogue",
  types: [{ name: "Partner", fields: ["City", "Discount"] }],
  categories: ["Hotels"],
};
const catalog = { "GET ": basesView(true), "GET /review": { drafts: [], reports: [] }, "GET /unanswered": { questions: [] }, "GET /computed-links?status=waiting": { sets: [] } };

async function newBase(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole("button", { name: "New knowledge base" }));
  return screen.findByRole("dialog", { name: "New knowledge base" });
}

describe("a structure from an extension", () => {
  it("is offered but not chosen for the administrator", async () => {
    serve({ ...catalog, "GET /templates": { templates: [partners] }, "POST ": { ...base, id: "b2" } });
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    open("/knowledge", "admin");
    const dialog = await newBase(user);
    await waitFor(() => expect(within(dialog).getByRole("radio", { name: "An empty knowledge base" })).toBeChecked());
    // How search splits text is for the settings of a base, not for somebody who starts one.
    expect(within(dialog).queryByRole("spinbutton")).not.toBeInTheDocument();
    await user.type(within(dialog).getByRole("textbox", { name: /Name/ }), "Ours");
    await user.click(within(dialog).getByRole("button", { name: "Create" }));
    await waitFor(() => expect(sent("POST", "")).toHaveLength(1));
    expect(sent("POST", "")[0]).not.toHaveProperty("template");
    expect(sent("POST", "")[0]).not.toHaveProperty("passage_chars");
  });

  it("shows what it brings and goes with the new base", async () => {
    serve({ ...catalog, "GET /templates": { templates: [partners] }, "POST ": { ...base, id: "b2" } });
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    open("/knowledge", "admin");
    const dialog = await newBase(user);
    await user.click(await within(dialog).findByRole("radio", { name: /Partners: Who you work with \(Acme\)/ }));
    expect(within(dialog).getByText(/Partner: City, Discount\. Categories: Hotels\./)).toBeInTheDocument();
    await user.type(within(dialog).getByRole("textbox", { name: /Name/ }), "Our partners");
    await user.click(within(dialog).getByRole("button", { name: "Create" }));
    await waitFor(() => expect(sent("POST", "")).toHaveLength(1));
    expect(sent("POST", "")[0]).toMatchObject({ name: "Our partners", kind: "catalogue", template: { extension_id: "acme.field-guide", template_id: "partners" } });
  });

  it("is not asked about when no extension offers one", async () => {
    serve({ ...catalog, "GET /templates": { templates: [] } });
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    open("/knowledge", "admin");
    const dialog = await newBase(user);
    expect(within(dialog).queryByText("Start with")).not.toBeInTheDocument();
  });
});

describe("a base that comes with an extension", () => {
  const published = { ...base, name: "Field guide", read_only: true, publisher: "Acme", extension_version: "1.2.0", owner_name: "" };

  it("says whose it is and offers no change", async () => {
    serve({
      "GET ": basesView(true, [published]),
      "GET /b1": published,
      "GET /b1/cards?sort=title&limit=50": { cards: [{ ...card, summary: "", relations: undefined }], total: 1, next_cursor: null },
      "GET /relation-kinds": { kinds: [], types: [] },
      "PATCH /b1": published,
    });
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    open("/knowledge/b1", "admin");
    await waitFor(() => expect(screen.getByText("This knowledge base comes with an extension from Acme, version 1.2.0")).toBeInTheDocument());
    for (const name of ["New card", "Entity types", "Documents"]) expect(screen.queryByRole("link", { name })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Actions for Field guide" }));
    for (const name of ["Hand over cards", "Archive", "Delete"]) expect(screen.queryByRole("menuitem", { name })).not.toBeInTheDocument();
    // Who reads it is still for the administrator to say.
    await user.click(screen.getByRole("menuitem", { name: "Knowledge base settings" }));
    const dialog = await screen.findByRole("dialog", { name: "Knowledge base settings" });
    expect(within(dialog).queryByRole("textbox", { name: /Name/ })).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole("radio", { name: "Operators and administrators" }));
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(sent("PATCH", "/b1")).toEqual([{ audience: "operators" }]));
  });

  it("shows when a card was checked and for what, without an edit button", async () => {
    serve({ "GET /b1": published, "GET /b1/cards/c1": { ...card, verified_on: "2026-12-01", applies_to: "Field kit 2" } });
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    open("/knowledge/b1/cards/c1", "admin");
    await waitFor(() => expect(screen.getByText("Field kit 2")).toBeInTheDocument());
    expect(screen.getByText("Checked on")).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("link", { name: "Edit" })).not.toBeInTheDocument());
    await user.click(screen.getByRole("button", { name: "Actions for this card" }));
    expect(screen.getByRole("menuitem", { name: "History" })).toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: "Unpublish" })).not.toBeInTheDocument();
  });
});

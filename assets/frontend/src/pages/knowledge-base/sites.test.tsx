import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { base, basesView, open, sent, serve } from "@/test/knowledge-base";

vi.mock("@/lib/http/client", () => ({ fetchJson: vi.fn() }));
beforeEach(() => {
  vi.clearAllMocks();
  globalThis.localStorage.clear();
});

const site = {
  id: "w1",
  name: "Online shop",
  bases: [{ id: "b1", name: "Services", open: true }, { id: "b3", name: "Goods", open: false }],
  active: true,
  created_at: "2026-12-22T09:00:00Z",
  last_used_at: null,
};

describe("website keys", () => {
  it("open only bases of all employees, and the key is shown once", async () => {
    const view = basesView(true);
    const closed = { ...base, id: "b2", name: "Purchase prices", audience: "administrators" };
    const opened = { ...base, id: "b1", name: "Services", audience: "all_employees" };
    serve({ "GET /sites": { sites: [] }, "GET ": { ...view, bases: [opened, closed] }, "POST /sites": { ...site, secret: "fs_svc_example" } }); // pragma: allowlist secret
    const user = userEvent.setup();
    open("/knowledge/sites", "admin");
    await user.click(await screen.findByRole("button", { name: "New website key" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("Visitors of the website will see everything in these bases")).toBeInTheDocument();
    const create = within(dialog).getByRole("button", { name: "Create the key" });
    await user.type(within(dialog).getByRole("textbox"), "Online shop");
    expect(create).toBeDisabled();
    await user.click(await within(dialog).findByText("Services"));
    expect(within(dialog).getByRole("checkbox", { name: "Services" })).toBeChecked();
    expect(within(dialog).queryByRole("checkbox", { name: "Purchase prices" })).not.toBeInTheDocument();
    await user.click(create);
    await waitFor(() => expect(within(dialog).getByText("fs_svc_example")).toBeInTheDocument());
    expect(sent("POST", "/sites")).toEqual([{ name: "Online shop", base_ids: ["b1"] }]);
  });

  it("show a base that was closed since, and are deleted after a question", async () => {
    serve({ "GET /sites": { sites: [site] }, "DELETE /sites/w1": { deleted: true } });
    const user = userEvent.setup();
    open("/knowledge/sites", "admin");
    const row = await screen.findByRole("row", { name: /Online shop/ });
    expect(within(row).getAllByText("Closed to the website")).toHaveLength(1);
    await user.click(within(row).getByRole("button", { name: "Delete" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByText(/stops finding cards at once/)).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(sent("DELETE", "/sites/w1")).toHaveLength(1));
  });
});

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { fetchProjectConnectionsList } from "@/pages/projects/connections/api";

import { ProviderTriggerField } from "./detail-trigger-field";
import type { ProviderTriggerUiField } from "./detail-triggers-parts";

vi.mock("@/pages/projects/connections/api", () => ({ fetchProjectConnectionsList: vi.fn() }));

const listConnections = vi.mocked(fetchProjectConnectionsList);

const CONNECTION_FIELD: ProviderTriggerUiField = {
  name: "connection_id",
  label: "Mail account",
  widget_type: "project_connection",
  connection_type_ids: ["mail_oauth"],
  help_text: "The account to watch.",
};

function connection(id: string, name: string, extra: Record<string, unknown> = {}) {
  return { connection_id: id, display_name: name, extension_id: "acme.mail", connection_type: "mail_oauth", enabled: true, ...extra };
}

function showField(field: ProviderTriggerUiField, { value = "", required = true, projectId = "proj-1" }: { value?: unknown; required?: boolean; projectId?: string } = {}) {
  const onChange = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ProviderTriggerField disabled={false} extensionId="acme.mail" field={field} onChange={onChange} projectId={projectId} required={required} value={value} />
    </QueryClientProvider>,
  );
  return onChange;
}

async function openList(): Promise<HTMLElement> {
  await waitFor(() => expect(screen.getByRole("button", { name: "Refresh connections" })).not.toHaveAttribute("aria-busy", "true"));
  const control = screen.getByRole("combobox", { name: "Mail account" });
  fireEvent.mouseDown(control);
  if (control.getAttribute("aria-expanded") !== "true") fireEvent.click(control);
  return screen.getByRole("listbox", { name: "Mail account options" });
}

beforeEach(() => {
  listConnections.mockReset();
  listConnections.mockResolvedValue([]);
});

describe("trigger field help text", () => {
  it.each([
    ["text", "textbox"],
    ["select", "combobox"],
    ["boolean", "checkbox"],
  ])("shows and announces the help text of a %s field", (widget, role) => {
    showField({ name: "from", label: "Sender", widget_type: widget, help_text: "Exact address only." });

    expect(screen.getByText("Exact address only.")).toBeInTheDocument();
    expect(screen.getByRole(role, { name: /^Sender/ })).toHaveAccessibleDescription("Exact address only.");
    expect(listConnections).not.toHaveBeenCalled();
  });

  it("keeps a plain text connection ID field as text", () => {
    const onChange = showField({ name: "connection_id", label: "Connection ID", widget_type: "text" }, { value: "conn-1" });

    const input = screen.getByRole("textbox", { name: /^Connection ID/ });
    expect(input).toHaveValue("conn-1");
    expect(input).not.toHaveAttribute("aria-describedby");
    fireEvent.change(input, { target: { value: "conn-2" } });
    expect(onChange).toHaveBeenCalledWith("conn-2");
  });
});

describe("trigger field that is a project connection", () => {
  it("lists only this extension's enabled connections of the declared types and saves the ID", async () => {
    listConnections.mockResolvedValue([
      connection("conn-1", "Support inbox"),
      connection("conn-2", "Sales inbox"),
      connection("conn-3", "Calendar", { connection_type: "calendar_oauth" }),
      connection("conn-4", "Other app", { extension_id: "other.mail" }),
      connection("conn-5", "Switched off", { enabled: false }),
    ]);
    const onChange = showField(CONNECTION_FIELD);
    await screen.findByText("The account to watch.");
    await waitFor(() => expect(listConnections).toHaveBeenCalledWith("proj-1"));

    const list = await openList();
    expect(within(list).getAllByRole("option").map((option) => option.textContent)).toEqual([
      "Choose connection", "Support inbox", "Sales inbox", "Add new connection…",
    ]);
    fireEvent.click(within(list).getByRole("option", { name: "Sales inbox" }));

    expect(onChange).toHaveBeenCalledWith("conn-2");
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("offers the only connection as one click", async () => {
    listConnections.mockResolvedValue([connection("conn-1", "Support inbox")]);
    const onChange = showField(CONNECTION_FIELD);

    fireEvent.click(await screen.findByRole("button", { name: "Use Support inbox" }));

    expect(onChange).toHaveBeenCalledWith("conn-1");
  });

  it("says so when the project has no suitable connection and links to the extension", async () => {
    const open = vi.spyOn(window, "open").mockReturnValue(null);
    const onChange = showField(CONNECTION_FIELD);

    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("This project has no connection this trigger can use."));
    fireEvent.click(within(await openList()).getByRole("option", { name: "Add new connection…" }));

    expect(open).toHaveBeenCalledWith("/extensions/acme.mail?project_id=proj-1#installed", "_blank", "noopener,noreferrer");
    expect(onChange).not.toHaveBeenCalled();
    open.mockRestore();
  });

  it("keeps a saved ID visible when its connection is gone", async () => {
    listConnections.mockResolvedValue([connection("conn-1", "Support inbox")]);
    const onChange = showField(CONNECTION_FIELD, { value: "conn-old" });

    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("The saved connection was removed or turned off. Choose another one."));
    expect(screen.getByRole("combobox", { name: "Mail account" })).toHaveTextContent("conn-old — no longer available");
    expect(onChange).not.toHaveBeenCalled();
  });

  it("names a saved connection that is turned off", async () => {
    listConnections.mockResolvedValue([connection("conn-1", "Support inbox", { enabled: false })]);
    showField(CONNECTION_FIELD, { value: "conn-1" });

    await screen.findByRole("status");
    expect(screen.getByRole("combobox", { name: "Mail account" })).toHaveTextContent("Support inbox — no longer available");
  });

  it("does not call a saved connection gone when the list cannot be loaded", async () => {
    listConnections.mockRejectedValue(new Error("offline"));
    showField(CONNECTION_FIELD, { value: "conn-1" });

    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("The project's connections could not be loaded."));
    expect(screen.getByRole("combobox", { name: "Mail account" })).toHaveTextContent(/^conn-1$/);
  });

  it("explains a saved connection that needs to be reconnected", async () => {
    listConnections.mockResolvedValue([
      connection("conn-1", "Support inbox", { connection_config: { oauth: { lifecycle_status: "needs_attention" } } }),
      connection("conn-2", "Sales inbox"),
    ]);
    showField(CONNECTION_FIELD, { value: "conn-1" });

    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("Reconnect this account from the extension Setup page."));
    expect(screen.getByRole("combobox", { name: "Mail account" })).toHaveTextContent("Support inbox — Reconnect required");
  });

  it("names what an empty optional field means", async () => {
    listConnections.mockResolvedValue([connection("conn-1", "Support inbox")]);
    showField(CONNECTION_FIELD, { required: false });

    expect(within(await openList()).getAllByRole("option")[0]).toHaveTextContent("Any connection");
    expect(screen.queryByRole("button", { name: "Use Support inbox" })).not.toBeInTheDocument();
  });
});

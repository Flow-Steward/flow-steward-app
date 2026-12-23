import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";

import {
  createCatalogSecret,
  deleteCatalogSecret,
  fetchCatalogSecrets,
  fetchCatalogSecretDeletePlan,
  replaceCatalogSecretValue,
  updateCatalogSecret,
} from "@/pages/registry/secrets/api";
import { useHasCapability } from "@/lib/auth/capabilities";
import { HttpError } from "@/lib/http/errors";
import { RegistrySecretsPage } from "@/pages/registry/secrets";
import {
  adoptStoredSecret,
  fetchSecretStorage,
  moveSecretToLocal,
  moveSecretToStorage,
} from "@/pages/settings/secret-storage/api";
import type * as StorageApi from "@/pages/settings/secret-storage/api";

vi.mock("@/lib/auth/capabilities", () => ({ useHasCapability: vi.fn() }));

vi.mock("@/pages/registry/secrets/api", () => ({
  CATALOG_SECRETS_QUERY_KEY: ["secrets", "all"],
  fetchCatalogSecrets: vi.fn(),
  fetchCatalogSecretDeletePlan: vi.fn(),
  createCatalogSecret: vi.fn(),
  updateCatalogSecret: vi.fn(),
  replaceCatalogSecretValue: vi.fn(),
  deleteCatalogSecret: vi.fn(),
}));

vi.mock("@/pages/settings/secret-storage/api", async (importOriginal) => {
  const actual = await importOriginal<typeof StorageApi>();
  return {
    ...actual,
    fetchSecretStorage: vi.fn(),
    adoptStoredSecret: vi.fn(),
    moveSecretToStorage: vi.fn(),
    moveSecretToLocal: vi.fn(),
  };
});

const vaultKind = {
  kind: "acme.vault",
  label: "Company vault",
  config_fields: [],
  feature: "acme.vault",
  capabilities: ["write"],
  entitled: true,
};
const mainVault = {
  id: "c1",
  backend: "acme.vault",
  backend_label: "Company vault",
  name: "Main vault",
  config: {},
  enabled: true,
  installed: true,
};
const NO_STORAGE = { backends: [], configs: [], secrets: [] };

const shopToken = {
  id: "s1",
  name: "Shop token",
  description: "Orders API",
  usage_count: 2,
};
const sharedKey = {
  id: "s2",
  name: "Mail key",
  description: "",
  usage_count: 0,
};

function renderPage() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <MemoryRouter>
      <QueryClientProvider client={queryClient}>
        <RegistrySecretsPage />
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

async function openRowAction(user: ReturnType<typeof userEvent.setup>, secretName: string, action: string) {
  await user.click(await screen.findByRole("button", { name: `Actions for ${secretName}` }));
  await user.click(screen.getByRole("menuitem", { name: action }));
}

describe("RegistrySecretsPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(useHasCapability).mockReturnValue(true);
    vi.mocked(fetchCatalogSecrets).mockResolvedValue([shopToken, sharedKey]);
    vi.mocked(createCatalogSecret).mockResolvedValue(shopToken);
    vi.mocked(updateCatalogSecret).mockResolvedValue(shopToken);
    vi.mocked(replaceCatalogSecretValue).mockResolvedValue(shopToken);
    vi.mocked(deleteCatalogSecret).mockResolvedValue({ deleted: true });
    vi.mocked(fetchSecretStorage).mockResolvedValue(NO_STORAGE);
    vi.mocked(moveSecretToStorage).mockResolvedValue({ secret_id: "s2" });
    vi.mocked(moveSecretToLocal).mockResolvedValue({ secret_id: "s1" });
    vi.mocked(adoptStoredSecret).mockResolvedValue({ id: "s3", name: "DB password" });
  });

  it("lists every secret of the installation with its use, and filters by use and search", async () => {
    const user = userEvent.setup();
    renderPage();
    const table = await screen.findByRole("table", { name: "Secrets" });
    const shopRow = await within(table).findByRole("row", { name: /Shop token/ });
    expect(within(shopRow).getByText("2 place(s)")).toBeInTheDocument();
    expect(within(table).getByText("Mail key")).toBeInTheDocument();
    // A secret belongs to the installation: no owner, no project to choose.
    expect(within(table).queryByRole("columnheader", { name: "Owner" })).not.toBeInTheDocument();

    const search = screen.getByRole("searchbox", { name: "Search secrets" });
    await user.type(search, "orders");
    expect(within(table).getByText("Shop token")).toBeInTheDocument();
    expect(within(table).queryByText("Mail key")).not.toBeInTheDocument();
    await user.clear(search);

    await user.click(screen.getByRole("button", { name: "Add filter" }));
    expect(screen.queryByRole("menuitem", { name: "Project" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("menuitem", { name: "Use" }));
    await user.click(screen.getByRole("menuitem", { name: "Not used" }));
    expect(within(table).queryByText("Shop token")).not.toBeInTheDocument();
    expect(within(table).getByText("Mail key")).toBeInTheDocument();
  });

  it("creates a secret in a dialog and never shows the stored value again", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByRole("table", { name: "Secrets" });
    await user.click(screen.getByRole("button", { name: "New secret" }));
    const dialog = await screen.findByRole("dialog", { name: "New secret" });
    await user.type(within(dialog).getByRole("textbox", { name: /Name/ }), "New key");
    await user.type(within(dialog).getByLabelText("Value"), "typed-value");
    expect(within(dialog).queryByRole("combobox")).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Create secret" }));

    await waitFor(() =>
      expect(createCatalogSecret).toHaveBeenCalledWith({
        name: "New key",
        description: "",
        value: "typed-value",
      }),
    );
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "New secret" })).not.toBeInTheDocument());
    expect(screen.queryByDisplayValue("typed-value")).not.toBeInTheDocument();
  });

  it("refuses to create a secret without a value", async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole("button", { name: "New secret" }));
    const dialog = await screen.findByRole("dialog", { name: "New secret" });
    await user.type(within(dialog).getByRole("textbox", { name: /Name/ }), "New key");
    await user.click(within(dialog).getByRole("button", { name: "Create secret" }));
    await waitFor(() => expect(within(dialog).getByText("Enter the value.")).toBeInTheDocument());
    expect(createCatalogSecret).not.toHaveBeenCalled();
  });

  it("edits the details and replaces the value from the row menu", async () => {
    const user = userEvent.setup();
    renderPage();
    await openRowAction(user, "Shop token", "Edit details");
    const edit = await screen.findByRole("dialog", { name: "Edit Shop token" });
    expect(within(edit).queryByLabelText("Value")).not.toBeInTheDocument();
    const name = within(edit).getByRole("textbox", { name: /Name/ });
    await user.clear(name);
    await user.type(name, "Shop API token");
    await user.click(within(edit).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(updateCatalogSecret).toHaveBeenCalledWith("s1", { name: "Shop API token", description: "Orders API" }),
    );

    await openRowAction(user, "Shop token", "Replace value");
    const replace = await screen.findByRole("dialog", { name: "Replace the value of Shop token" });
    await user.type(within(replace).getByLabelText("New value"), "rotated");
    await user.click(within(replace).getByRole("button", { name: "Replace value" }));
    await waitFor(() => expect(replaceCatalogSecretValue).toHaveBeenCalledWith("s1", "rotated"));
  });

  it("shows what uses a secret and deletes it with those uses only after confirmation", async () => {
    vi.mocked(fetchCatalogSecretDeletePlan).mockResolvedValue({
      secret: shopToken,
      revision: "rev-1",
      usages: [
        {
          consumer_kind: "project_connection",
          connection_id: "conn_1",
          connection_name: "Shop",
          project_id: "p1",
          project_name: "Alpha",
          field: "api_token",
        },
        {
          consumer_kind: "workflow_input",
          connection_id: null,
          workflow_id: "wf_one",
          workflow_name: "Send order",
          project_id: "p1",
          project_name: "Alpha",
          field: "api_key",
        },
      ],
    });
    const user = userEvent.setup();
    renderPage();
    await openRowAction(user, "Shop token", "Delete");
    const dialog = await screen.findByRole("alertdialog", { name: "Delete Shop token?" });
    await waitFor(() => expect(within(dialog).getByRole("link", { name: "Connection Shop · api_token" })).toHaveAttribute(
      "href",
      "/projects/p1?tab=connections",
    ));
    expect(within(dialog).getByRole("link", { name: "Workflow Send order · api_key" })).toHaveAttribute(
      "href",
      "/projects/p1?tab=workflows",
    );
    const confirm = within(dialog).getByRole("button", { name: "Delete and remove its uses" });
    expect(confirm).toBeDisabled();
    // The published checkbox hides its native input behind the mark; its label is the target.
    await user.click(within(dialog).getByText("Remove the secret from these places and delete it"));
    expect(within(dialog).getByRole("checkbox", { name: "Remove the secret from these places and delete it" })).toBeChecked();
    await user.click(confirm);
    await waitFor(() => expect(deleteCatalogSecret).toHaveBeenCalledWith("s1", "rev-1"));
  });

  it("deletes an unused secret after a plain confirmation", async () => {
    vi.mocked(fetchCatalogSecretDeletePlan).mockResolvedValue({ secret: sharedKey, revision: "rev-0", usages: [] });
    const user = userEvent.setup();
    renderPage();
    await openRowAction(user, "Mail key", "Delete");
    const dialog = await screen.findByRole("alertdialog", { name: "Delete Mail key?" });
    await waitFor(() => expect(within(dialog).getByText("Nothing uses this secret.")).toBeInTheDocument());
    await user.click(within(dialog).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(deleteCatalogSecret).toHaveBeenCalledWith("s2", "rev-0"));
  });

  it("lets an operator replace a value but not delete the secret", async () => {
    // ADR 0066 amendment: deleting unbinds every consumer, so it is the admin's.
    vi.mocked(useHasCapability).mockImplementation((capability) => capability === "manage_secret_values");
    const user = userEvent.setup();
    renderPage();

    await user.click(await screen.findByRole("button", { name: "Actions for Shop token" }));
    expect(screen.getByRole("menuitem", { name: "Replace value" })).toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: "Delete" })).not.toBeInTheDocument();
  });

  it("offers no storage action without an external storage", async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Actions for Mail key" }));
    expect(screen.queryByRole("menuitem", { name: /Move/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Use an existing secret/ })).not.toBeInTheDocument();
  });

  it("moves a local value to a storage under a name the admin confirms", async () => {
    vi.mocked(fetchSecretStorage).mockResolvedValue({ backends: [vaultKind], configs: [mainVault], secrets: [] });
    const user = userEvent.setup();
    renderPage();
    await waitFor(() => expect(fetchSecretStorage).toHaveBeenCalled());
    await openRowAction(user, "Mail key", "Move to Main vault");
    const dialog = await screen.findByRole("dialog", { name: "Move Mail key to Main vault" });
    const name = within(dialog).getByRole("textbox", { name: /Name in Main vault/ });
    expect(name).toHaveValue("Mail key");
    await user.clear(name);
    await user.type(name, "mail-key");
    await user.click(within(dialog).getByRole("button", { name: "Move" }));
    await waitFor(() => expect(moveSecretToStorage).toHaveBeenCalledWith("s2", "c1", "mail-key", false));
    await waitFor(() => expect(screen.getByText("Mail key is now kept in Main vault.")).toBeInTheDocument());
  });

  it("says in plain words that the name is taken and replaces only when the admin ticks it", async () => {
    vi.mocked(fetchSecretStorage).mockResolvedValue({ backends: [vaultKind], configs: [mainVault], secrets: [] });
    vi.mocked(moveSecretToStorage).mockRejectedValueOnce(
      new HttpError({
        status: 409,
        url: "/api/secret-backends/secrets/s2/move",
        payload: {
          error: "A secret already exists at that name in the secret storage. Adopt it instead, or move again and choose to replace it",
        },
      }),
    );
    // The styled checkbox hides its native input from the pointer; it is clicked like a person would.
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    renderPage();
    await waitFor(() => expect(fetchSecretStorage).toHaveBeenCalled());
    await openRowAction(user, "Mail key", "Move to Main vault");
    const dialog = await screen.findByRole("dialog", { name: "Move Mail key to Main vault" });
    const replace = within(dialog).getByRole("checkbox", { name: "Replace the existing secret in Main vault" });
    // Off by default: a first move never overwrites what the storage already keeps.
    expect(replace).not.toBeChecked();
    expect(within(dialog).queryByText("The existing secret is overwritten")).not.toBeInTheDocument();

    await user.click(within(dialog).getByRole("button", { name: "Move" }));
    await waitFor(() => expect(moveSecretToStorage).toHaveBeenCalledWith("s2", "c1", "Mail key", false));
    await waitFor(() =>
      expect(
        within(dialog).getByText("A secret with this name already exists in Main vault. Choose another name or replace it."),
      ).toBeInTheDocument(),
    );

    await user.click(replace);
    expect(replace).toBeChecked();
    expect(within(dialog).getByText("The existing secret is overwritten")).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Move" }));
    await waitFor(() => expect(moveSecretToStorage).toHaveBeenLastCalledWith("s2", "c1", "Mail key", true));
    await waitFor(() => expect(screen.getByText("Mail key is now kept in Main vault.")).toBeInTheDocument());
  });

  it("shows any other refusal of a move as the server words it", async () => {
    vi.mocked(fetchSecretStorage).mockResolvedValue({ backends: [vaultKind], configs: [mainVault], secrets: [] });
    vi.mocked(moveSecretToStorage).mockRejectedValueOnce(
      new HttpError({
        status: 409,
        url: "/api/secret-backends/secrets/s2/move",
        payload: { error: "Another catalog secret is already kept at that name in this secret storage" },
      }),
    );
    const user = userEvent.setup();
    renderPage();
    await waitFor(() => expect(fetchSecretStorage).toHaveBeenCalled());
    await openRowAction(user, "Mail key", "Move to Main vault");
    const dialog = await screen.findByRole("dialog", { name: "Move Mail key to Main vault" });
    await user.click(within(dialog).getByRole("button", { name: "Move" }));
    await waitFor(() =>
      expect(
        within(dialog).getByText("Another catalog secret is already kept at that name in this secret storage"),
      ).toBeInTheDocument(),
    );
  });

  it("shows where a remote value is kept and moves it back after a confirmation", async () => {
    vi.mocked(fetchSecretStorage).mockResolvedValue({
      backends: [vaultKind],
      configs: [mainVault],
      secrets: [{ secret_id: "s1", config_id: "c1", backend: "acme.vault" }],
    });
    const user = userEvent.setup();
    renderPage();
    const table = await screen.findByRole("table", { name: "Secrets" });
    await waitFor(() => expect(within(table).getByText("Kept in Main vault")).toBeInTheDocument());
    await user.click(screen.getByRole("button", { name: "Actions for Shop token" }));
    // A remote value only comes back; it never moves to another storage from here.
    expect(screen.queryByRole("menuitem", { name: "Move to Main vault" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("menuitem", { name: "Move back to this installation" }));
    const dialog = await screen.findByRole("alertdialog", { name: "Move Shop token back to this installation?" });
    expect(within(dialog).getByText(/The copy in Main vault is not deleted/)).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Move back" }));
    await waitFor(() => expect(moveSecretToLocal).toHaveBeenCalledWith("s1"));
  });

  it("uses an existing secret of the one storage without asking which storage", async () => {
    vi.mocked(fetchSecretStorage).mockResolvedValue({ backends: [vaultKind], configs: [mainVault], secrets: [] });
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Use an existing secret from Main vault" }));
    const dialog = await screen.findByRole("dialog", { name: "Use an existing secret from Main vault" });
    expect(within(dialog).queryByRole("combobox")).not.toBeInTheDocument();
    await user.type(within(dialog).getByRole("textbox", { name: /Name in Main vault/ }), "db-password");
    await user.click(within(dialog).getByRole("button", { name: "Use this secret" }));
    await waitFor(() =>
      expect(adoptStoredSecret).toHaveBeenCalledWith({
        configId: "c1",
        nameInStorage: "db-password",
        name: "db-password",
        description: "",
      }),
    );
  });

  it("asks nothing about storage of someone who does not administer it", async () => {
    vi.mocked(useHasCapability).mockReturnValue(false);
    renderPage();
    await screen.findByRole("table", { name: "Secrets" });
    expect(fetchSecretStorage).not.toHaveBeenCalled();
  });

  it("opens read-only for secrets.read: names and use, nothing to create, change or delete", async () => {
    vi.mocked(useHasCapability).mockReturnValue(false);
    renderPage();

    await waitFor(() => expect(screen.getByText("Shop token")).toBeInTheDocument());
    expect(screen.getByText("Mail key")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New secret" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Actions for Shop token" })).not.toBeInTheDocument();
    expect(fetchSecretStorage).not.toHaveBeenCalled();
  });
});

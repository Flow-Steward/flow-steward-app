import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";

import { AuthContext, type AuthContextValue } from "@/lib/auth/context";
import { I18nProvider } from "@/lib/i18n/I18nProvider";
import { useAuth } from "@/lib/auth/useAuth";
import { SettingsUsersPage } from "@/pages/settings/users";
import { fetchAccountsCollection, fetchUsersCollection } from "@/pages/settings/shared/api";
import { permissionsForRoles } from "@/test/role-permissions";

vi.mock("@/lib/auth/useAuth", () => ({ useAuth: vi.fn() }));
vi.mock("@/pages/settings/shared/api", () => ({
  cancelAccountInvitation: vi.fn(),
  fetchSentAccountInvitations: vi.fn(async () => []),
  SENT_INVITATIONS_QUERY_KEY: ["settings", "users", "invitations"],
  createUser: vi.fn(),
  deleteUser: vi.fn(),
  fetchAccountsCollection: vi.fn(),
  fetchUsersCollection: vi.fn(),
  forceResetUser: vi.fn(),
  setTemporaryUserPassword: vi.fn(),
  unlockUser: vi.fn(),
  updateUser: vi.fn(),
  updateUserAuthenticator: vi.fn(),
}));

const BASE = "/api/modules/acme.access/scoped-roles";
const OPERATE = `place_${"a".repeat(32)}`;
const READER = `place_${"b".repeat(32)}`;

const ivan = { id: "u2", email: "ivan@example.com", username: "ivan@example.com", display_name: "Ivan Petrov", roles: ["viewer"], is_active: true, must_change_password: false, account_id: "acc-1", account_ids: ["acc-1"] };

const PERMISSIONS = [
  { key: "workflows.read", area: "workflows", description: "Read the workflows", place_level: true },
  { key: "workflows.run", area: "workflows", description: "Start workflows", place_level: true },
  { key: "jobs.read", area: "jobs", description: "Read jobs", place_level: true },
  { key: "approvals.decide", area: "approvals", description: "Decide approvals", place_level: true },
  // The server never offers it; if it did, the matrix would not show it.
  { key: "users.manage", area: "users", description: "Manage users", place_level: false },
];
const PRESETS = [
  {
    id: "workflow_operator",
    label: { en: "Workflow operator", lt: "Darbo eigų operatorius" },
    description: { en: "Runs workflows", lt: "Paleidžia darbo eigas" },
    permissions: ["workflows.read", "workflows.run", "jobs.read", "approvals.decide"],
  },
  { id: "read_only", label: { en: "Read only", lt: "Tik skaitymas" }, description: { en: "Reads", lt: "Skaito" }, permissions: ["workflows.read", "jobs.read"] },
];

function authValue(locale = "en"): AuthContextValue {
  return {
    error: null,
    isAuthenticated: true,
    logout: vi.fn(async () => undefined),
    refresh: vi.fn(async () => undefined),
    switchAccount: vi.fn(async () => undefined),
    status: "authenticated",
    session: {
      authenticated: true, local_auth_enabled: true, bootstrap_required: false, external_auth_enabled: false, auth_source: "local", roles: ["admin"],
      user: { id: "admin-self", email: "admin@example.com", username: "admin@example.com", display_name: "Admin", roles: ["admin"], permissions: permissionsForRoles(["admin"]), account_id: "acc-1", account_ids: ["acc-1"], account_memberships: [] },
      permissions: { can_read: true, can_mutate: true },
      account_memberships: [], i18n: { locale, fallback_locale: "en", supported_locales: [], messages: {} },
      feature_flags: { scoped_roles: true }, feature_endpoints: { scoped_roles: BASE },
      environment: { edition: "community", mode: "production" }, settings_pages: [], registered_pages: [], shell_navigation: {},
    } as unknown as AuthContextValue["session"],
  };
}

type Call = { url: string; method: string; body: unknown };

function stubModule(): Call[] {
  const calls: Call[] = [];
  let roles = [
    { key: OPERATE, label: "Workflow operator", description: "", permissions: ["jobs.read", "workflows.read", "workflows.run"], holders: 1 },
    { key: READER, label: "Read only", description: "", permissions: ["jobs.read"], holders: 0 },
  ];
  let grants: Array<Record<string, string>> = [];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = (init?.method || "GET").toUpperCase();
    const body = typeof init?.body === "string" ? JSON.parse(init.body) as unknown : undefined;
    calls.push({ url, method, body });
    if (url === `${BASE}/roles` && method === "GET") return Response.json({ roles, permissions: PERMISSIONS, presets: PRESETS });
    if (url === `${BASE}/roles` && method === "POST") {
      const role = { key: `place_${"c".repeat(32)}`, label: "Darbo eigų operatorius", description: "", permissions: ["workflows.run"], holders: 0 };
      roles = [...roles, role];
      return Response.json({ role });
    }
    if (url.startsWith(`${BASE}/roles/`)) return Response.json({ ok: true });
    if (url === `${BASE}/candidates`) {
      return Response.json({
        workspaces: [{ workspace_id: "w1", name: "Accounting" }],
        projects: [{ project_id: "p1", workspace_id: "w1", name: "Ledger" }, { project_id: "p2", workspace_id: "w1", name: "Payroll" }],
        workflows: [],
      });
    }
    if (method === "PUT") {
      grants = (body as { grants: Array<Record<string, string>> }).grants.map((grant) => ({ user_id: "u2", ...grant }));
      return Response.json({ ok: true });
    }
    return Response.json({ grants });
  }));
  return calls;
}

function renderPage(auth: AuthContextValue = authValue()) {
  vi.mocked(useAuth).mockReturnValue(auth);
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <AuthContext.Provider value={auth}>
      <QueryClientProvider client={queryClient}>
        <I18nProvider><MemoryRouter initialEntries={["/settings/users"]}><SettingsUsersPage /></MemoryRouter></I18nProvider>
      </QueryClientProvider>
    </AuthContext.Provider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(fetchAccountsCollection).mockResolvedValue([{ id: "acc-1", name: "Flow Steward" }] as never);
  vi.mocked(fetchUsersCollection).mockResolvedValue({ users: [ivan], total: 1, page: 1, per_page: 5, total_pages: 1 } as never);
});

afterEach(() => { vi.unstubAllGlobals(); });

it("shows no roles card without the feature", async () => {
  stubModule();
  const auth = authValue();
  (auth.session as unknown as { feature_flags: Record<string, boolean> }).feature_flags = {};
  renderPage(auth);
  await screen.findByText("Ivan Petrov");
  expect(screen.queryByTestId("place-roles")).not.toBeInTheDocument();
});

it("ticks the boxes of a role grouped by area, never an account-level one, and saves it", async () => {
  const calls = stubModule();
  renderPage();
  const card = await screen.findByTestId("place-roles");
  const user = userEvent.setup();
  await user.click(await within(card).findByRole("button", { name: /Read only/ }));
  const form = within(card).getByTestId(`place-role-${READER}`);

  expect(within(form).getByRole("group", { name: "Workflows" })).toBeInTheDocument();
  expect(within(form).getByRole("group", { name: "Runs" })).toBeInTheDocument();
  expect(within(form).queryByRole("checkbox", { name: /Manage users/ })).not.toBeInTheDocument();
  expect(within(form).getByRole("checkbox", { name: "See runs, their results, files and logs" })).toBeChecked();
  const manage = within(form).getByRole("checkbox", { name: "Start workflows" });
  expect(manage).not.toBeChecked();

  // The input is visually hidden; a person clicks its label.
  await user.click(within(form).getByText("Start workflows"));
  expect(manage).toBeChecked();
  await user.click(within(form).getByRole("button", { name: "Save role" }));

  await waitFor(() => expect(calls.find((call) => call.method === "PUT")).toEqual({
    url: `${BASE}/roles/${READER}`,
    method: "PUT",
    body: { label: "Read only", description: "", permissions: ["jobs.read", "workflows.run"] },
  }));
  await within(form).findByText("Role saved.");
});

it("fills the boxes from a ready role", async () => {
  stubModule();
  renderPage();
  const card = await screen.findByTestId("place-roles");
  const user = userEvent.setup();
  await user.click(await within(card).findByRole("button", { name: /Read only/ }));
  const form = within(card).getByTestId(`place-role-${READER}`);

  await user.click(within(form).getByRole("combobox", { name: "Ready role for Read only" }));
  await user.click(await screen.findByRole("option", { name: "Workflow operator" }));

  expect(within(form).getByRole("checkbox", { name: "Start workflows" })).toBeChecked();
  expect(within(form).getByRole("checkbox", { name: "Decide approvals" })).toBeChecked();
});

it("creates an editable copy of a preset in the reader's language", async () => {
  const calls = stubModule();
  renderPage(authValue("lt"));
  const card = await screen.findByTestId("place-roles");
  const user = userEvent.setup();
  await waitFor(() => expect(within(card).getByRole("combobox", { name: "Start a new role from" })).toHaveTextContent("Darbo eigų operatorius"));

  await user.click(within(card).getByRole("button", { name: "Add role" }));

  await waitFor(() => expect(calls.find((call) => call.method === "POST")).toEqual({
    url: `${BASE}/roles`,
    method: "POST",
    body: { preset: "workflow_operator", locale: "lt" },
  }));
});

it("keeps a role given to people from being deleted", async () => {
  stubModule();
  renderPage();
  const card = await screen.findByTestId("place-roles");
  const user = userEvent.setup();
  await user.click(await within(card).findByRole("button", { name: /Workflow operator · 1 person/ }));
  const form = within(card).getByTestId(`place-role-${OPERATE}`);

  expect(within(form).getByRole("button", { name: "Delete role" })).toBeDisabled();
  expect(within(form).getByText("Given to people: change their access before deleting it.")).toBeInTheDocument();
});

it("gives a viewer a company role in one project and the whole company as viewer", async () => {
  const calls = stubModule();
  renderPage();
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "Actions for Ivan Petrov" }));
  await user.click(screen.getByRole("menuitem", { name: "Edit access" }));
  const dialog = screen.getByRole("dialog", { name: "Edit access for Ivan Petrov" });
  const section = within(dialog).getByTestId("user-project-access");
  await waitFor(() => expect(within(section).getByRole("switch", { name: "Limit to chosen places" })).toBeEnabled());

  await user.click(within(section).getByRole("switch", { name: "Limit to chosen places" }));
  await user.click(within(section).getByRole("combobox", { name: "Role in Whole company" }));
  await user.click(await screen.findByRole("option", { name: "Viewer" }));
  await user.click(within(section).getByRole("button", { name: /Accounting/ }));
  // The workspace follows the whole company.
  expect(within(section).getByRole("combobox", { name: "Role in Accounting" })).toHaveTextContent("As above (Viewer)");
  await user.click(within(section).getByRole("combobox", { name: "Role in Ledger" }));
  await user.click(await screen.findByRole("option", { name: "Workflow operator" }));
  await user.click(within(section).getByRole("button", { name: "Save project access" }));

  await waitFor(() => expect(calls.find((call) => call.method === "PUT" && call.url.includes("/users/"))).toEqual({
    url: `${BASE}/users/u2/grants`,
    method: "PUT",
    body: {
      grants: [
        { scope: "account", id: "", role: "viewer" },
        { scope: "project", id: "p1", role: OPERATE },
      ],
    },
  }));
});

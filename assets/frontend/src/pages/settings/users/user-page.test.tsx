import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router";

import { AuthContext } from "@/lib/auth/context";
import { useAuth } from "@/lib/auth/useAuth";
import { fallbackContext, I18nContext } from "@/lib/i18n/context";
import { interpolate } from "@/lib/i18n/interpolate";
import { fetchUsersCollection, updateUser } from "@/pages/settings/shared/api";
import type { UserRecord } from "@/pages/settings/shared/types";
import { fetchAccountOwner, type AccountOwnerState } from "@/pages/settings/users/owner-transfer-api";
import { SettingsUserPage } from "@/pages/settings/users/user-page";
import { permissionsForRoles } from "@/test/role-permissions";

vi.mock("@/lib/auth/useAuth", () => ({ useAuth: vi.fn() }));
vi.mock("@/pages/settings/shared/api", () => ({
  fetchUsersCollection: vi.fn(),
  updateUser: vi.fn(),
}));
vi.mock("@/pages/settings/users/owner-transfer-api", async () => {
  const { useQuery } = await import("@tanstack/react-query");
  const fetchAccountOwner = vi.fn();
  return {
    fetchAccountOwner,
    useAccountOwner: (enabled: boolean) =>
      useQuery({ queryKey: ["settings", "users", "owner"], queryFn: () => fetchAccountOwner(), enabled }),
  };
});

const mockedUseAuth = vi.mocked(useAuth);
const mockedFetchUsers = vi.mocked(fetchUsersCollection);
const mockedUpdateUser = vi.mocked(updateUser);
const mockedFetchOwner = vi.mocked(fetchAccountOwner);

const maya: UserRecord = {
  id: "u1",
  email: "maya@example.com",
  username: "maya@example.com",
  display_name: "Maya Chen",
  roles: ["operator"],
  is_active: true,
  must_change_password: false,
  account_id: "acc-1",
  account_ids: ["acc-1"],
};

const ACCESS_PAGE = {
  key: "user_access",
  page_key: "user_access",
  label: "Access",
  title: "Access",
  path: "/settings/person-access",
  control_surface: {
    kind: "choice_grid",
    grids: [{ key: "access", title: "Access", item_from_query: true, data_path: "/api/modules/fixture/editor/access/{item}", save_path: "/api/modules/fixture/editor/access/{item}" }],
  },
};

function ownerState(state: Partial<AccountOwnerState> = {}): AccountOwnerState {
  return { owner_user_id: "", owner_name: "", is_owner: false, pending_transfer: null, transfer_is_for_me: false, ...state };
}

function authValue(withModule: boolean) {
  const roles = ["admin"];
  return {
    error: null,
    isAuthenticated: true,
    logout: vi.fn(async () => undefined),
    refresh: vi.fn(async () => undefined),
    switchAccount: vi.fn(async () => undefined),
    session: {
      authenticated: true, local_auth_enabled: true, bootstrap_required: false, external_auth_enabled: false, auth_source: "local", roles,
      user: { id: "admin-self", email: "admin@example.com", username: "admin@example.com", display_name: "Admin", roles, permissions: permissionsForRoles(roles), account_id: "acc-1", account_ids: ["acc-1"], account_memberships: [] },
      permissions: { can_read: true, can_mutate: true },
      account_memberships: [], i18n: { locale: "en", fallback_locale: "en", supported_locales: [], messages: {} }, feature_flags: {},
      environment: { edition: "community" },
      settings_pages: withModule
        ? [{ page_key: "roles", path: "/settings/roles", title: "Roles", settings_tab: true, user_access: { access_page_path: "/settings/person-access" } }]
        : [],
      registered_pages: withModule ? [ACCESS_PAGE] : [],
      shell_navigation: {},
    },
    status: "authenticated" as const,
  };
}

function renderPage(withModule = false) {
  const auth = authValue(withModule);
  mockedUseAuth.mockReturnValue(auth as never);
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <I18nContext.Provider value={{ ...fallbackContext, locale: "en", messages: {}, t: (_key, text = "", params) => interpolate(text, params) }}>
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={["/settings/users/u1"]}>
          <AuthContext.Provider value={auth as never}>
            <Routes>
              <Route element={<SettingsUserPage />} path="/settings/users/:userId" />
            </Routes>
          </AuthContext.Provider>
        </MemoryRouter>
      </QueryClientProvider>
    </I18nContext.Provider>,
  );
}

describe("SettingsUserPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockedFetchUsers.mockResolvedValue({ users: [maya], total: 1, page: 1, per_page: 5, total_pages: 1 });
    mockedFetchOwner.mockResolvedValue(ownerState());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("is Core's Edit user page without a module: the dialog's fields, the role included", async () => {
    const user = userEvent.setup();
    mockedUpdateUser.mockResolvedValue({ user: { display_name: "Maya Chen" } });
    renderPage();

    await waitFor(() => expect(screen.getByRole("heading", { level: 1, name: "Edit user" })).toBeInTheDocument());
    // The person is read through the list endpoint, filtered to them, in this company.
    expect(mockedFetchUsers).toHaveBeenCalledWith(expect.anything(), expect.objectContaining({ userIds: ["u1"], accountId: "acc-1" }));
    const form = await screen.findByRole("form", { name: "Edit user form" });
    expect(within(form).getByRole("textbox", { name: /Email address/ })).toHaveAttribute("readonly");
    expect(within(form).getByRole("radio", { name: /Operator/ })).toBeChecked();
    await user.click(within(form).getByText("Admin"));
    await user.click(screen.getByRole("button", { name: "Save user" }));

    await waitFor(() => expect(mockedUpdateUser).toHaveBeenCalledWith("u1", { role: "admin" }));
    await waitFor(() => expect(screen.getByText("Details of Maya Chen were saved.")).toBeInTheDocument());
    expect(screen.queryByRole("region", { name: "Access" })).not.toBeInTheDocument();
  });

  it("keeps the dialog's checks: a name is required and a save needs a change", async () => {
    const user = userEvent.setup();
    renderPage();
    const form = await screen.findByRole("form", { name: "Edit user form" });

    await user.click(screen.getByRole("button", { name: "Save user" }));
    await waitFor(() => expect(within(form).getByText("Change at least one setting before saving.")).toBeInTheDocument());

    await user.clear(within(form).getByRole("textbox", { name: /Display name/ }));
    await user.click(screen.getByRole("button", { name: "Save user" }));
    expect(within(form).getByText("Display name is required.")).toBeInTheDocument();
    expect(mockedUpdateUser).not.toHaveBeenCalled();
  });

  it("reports a refused save without claiming success", async () => {
    const user = userEvent.setup();
    mockedUpdateUser.mockRejectedValue(new Error("You cannot remove your own administrator role"));
    renderPage();
    const form = await screen.findByRole("form", { name: "Edit user form" });
    await user.click(within(form).getByText("Viewer"));
    await user.click(screen.getByRole("button", { name: "Save user" }));

    await waitFor(() => expect(within(form).getByText("You cannot remove your own administrator role")).toBeInTheDocument());
    expect(screen.queryByText("Details of Maya Chen were saved.")).not.toBeInTheDocument();
  });

  it("is Edit user and access with a module: the User block without the role, then the module's access block", async () => {
    const user = userEvent.setup();
    const requests: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(String(input), "http://localhost");
      requests.push(url.pathname);
      return Response.json({ title: "Access", columns: [{ id: "role", label: "Role" }], rows: [], cells: [] });
    }));
    mockedUpdateUser.mockResolvedValue({ user: { display_name: "Maya Chen" } });
    renderPage(true);

    await waitFor(() => expect(screen.getByRole("heading", { level: 1, name: "Edit user and access" })).toBeInTheDocument());
    const form = await screen.findByRole("form", { name: "Edit user form" });
    expect(within(form).queryByRole("radio", { name: /Operator/ })).not.toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Access" })).toBeInTheDocument();
    await waitFor(() => expect(requests).toContain("/api/modules/fixture/editor/access/u1"));

    // Saving the User block is its own action, through Core's endpoint.
    await user.click(within(form).getByText("Require password change"));
    await user.click(screen.getByRole("button", { name: "Save user" }));
    await waitFor(() => expect(mockedUpdateUser).toHaveBeenCalledWith("u1", { must_change_password: true }));
    expect(requests.filter((path) => path.includes("/editor/access/")).every((path) => path.endsWith("/u1"))).toBe(true);
  });

  it("offers nothing on the owner's page to anyone but the owner", async () => {
    mockedFetchOwner.mockResolvedValue(ownerState({ owner_user_id: "u1" }));
    renderPage(true);

    await waitFor(() => expect(screen.getByText("Only the company owner changes their own details and access.")).toBeInTheDocument());
    expect(screen.queryByRole("form", { name: "Edit user form" })).not.toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Access" })).not.toBeInTheDocument();
  });

  it("says so when the person is not in this company", async () => {
    mockedFetchUsers.mockResolvedValue({ users: [], total: 0, page: 1, per_page: 5, total_pages: 1 });
    renderPage();
    await waitFor(() => expect(screen.getByText("This person is not in this company.")).toBeInTheDocument());
  });
});

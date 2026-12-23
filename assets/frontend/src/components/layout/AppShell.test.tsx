import { createElement, useEffect } from "react";
import userEvent from "@testing-library/user-event";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, configure, fireEvent, getConfig, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";

import { AppShell } from "@/components/layout/AppShell";
import { AuthContext } from "@/lib/auth/context";
import { ProjectsListPage } from "@/pages/projects/list";
import { RegistryWorkspacesPage } from "@/pages/registry/workspaces";
import {
  approvalJobSubtitle,
  shouldRefreshApprovalsFromEvent,
} from "@/components/layout/app-shell-helpers";
import { useAuth } from "@/lib/auth/useAuth";
import { useIsAdmin } from "@/lib/auth/use-is-admin";
import { stringFromUnknownValue } from "@/lib/utils/unknown-values";
import { WORKSPACES_CHANGED_EVENT } from "@/lib/utils/workspace-selection";
import { permissionsForRoles } from "@/test/role-permissions";

vi.mock("@/lib/auth/useAuth", () => ({
  useAuth: vi.fn(),
}));

vi.mock("@/lib/auth/use-is-admin", () => ({
  useIsAdmin: vi.fn(() => true),
}));

const mockedUseAuth = vi.mocked(useAuth);
const mockedUseIsAdmin = vi.mocked(useIsAdmin);

class FakeEventSource {
  static instances: FakeEventSource[] = [];

  onerror: ((event: Event) => void) | null = null;
  onmessage: ((event: MessageEvent<string>) => void) | null = null;
  onopen: ((event: Event) => void) | null = null;
  readonly url: string;
  readonly withCredentials: boolean;

  constructor(url: string, init?: EventSourceInit) {
    this.url = url;
    this.withCredentials = Boolean(init?.withCredentials);
    FakeEventSource.instances.push(this);
  }

  close() {
    // Test double.
  }

  emit(payload: unknown) {
    this.onmessage?.({ data: JSON.stringify(payload) } as MessageEvent<string>);
  }
}

function createDeferred<T>() {
  let reject!: (reason?: unknown) => void;
  let resolve!: (value: T | PromiseLike<T>) => void;
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise;
    reject = rejectPromise;
  });
  return { promise, reject, resolve };
}

type SessionMembership = {
  account_id: string;
  account_name: string;
  role: string;
  role_label?: string;
  is_active?: boolean;
  is_default?: boolean;
};

function mockAuthenticatedSession({
  switchAccount,
  sessionOverrides = {},
  userMemberships = [],
  sessionMemberships = [],
}: {
  switchAccount: (accountId: string) => Promise<void>;
  sessionOverrides?: Record<string, unknown>;
  userMemberships?: SessionMembership[];
  sessionMemberships?: SessionMembership[];
}) {
  mockedUseAuth.mockReturnValue({
    error: null,
    isAuthenticated: true,
    logout: vi.fn(async () => undefined),
    refresh: vi.fn(async () => undefined),
    switchAccount,
    status: "authenticated",
    session: {
      authenticated: true,
      local_auth_enabled: true,
      bootstrap_required: false,
      external_auth_enabled: false,
      auth_source: "local",
      roles: ["admin"],
      permissions: {
        can_read: true,
        can_mutate: true,
      },
      account_memberships: sessionMemberships,
      user: {
        id: "7",
        email: "owner@example.com",
        username: "owner",
        display_name: "Owner",
        roles: ["admin"],
        permissions: permissionsForRoles(["admin"]),
        account_id: "acct-primary",
        account_ids: ["acct-primary", "acct-ops"],
        account_memberships: userMemberships,
      },
      i18n: {
        locale: "en",
        fallback_locale: "en",
        supported_locales: [{ code: "en", label: "English", native_label: "English" }],
        messages: {},
      },
      feature_flags: {},
      environment: {
        edition: "community",
      },
      settings_pages: [],
      registered_pages: [],
      shell_navigation: {},
      ...sessionOverrides,
    },
  });
}

async function renderShell(initialEntry = "/") {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: {
        retry: false,
      },
    },
  });
  const view = render(
    createElement(
      QueryClientProvider,
      { client: queryClient },
      createElement(
        MemoryRouter,
        { initialEntries: [initialEntry] },
        createElement(AppShell, null, createElement("div", null, "content")),
      ),
    ),
  );
  await waitFor(() => {
    const fetchMock = vi.mocked(globalThis.fetch);
    const requestedUrls = fetchMock.mock.calls.map(([input]) => stringFromUnknownValue(input));
    expect(requestedUrls).toEqual(
      expect.arrayContaining([
        "/api/workspaces",
        "/api/jobs/awaiting-approval",
        "/api/system/maintenance",
      ]),
    );
  });
  return view;
}

describe("AppShell", () => {
  beforeEach(() => {
    mockedUseAuth.mockReset();
    mockedUseIsAdmin.mockReset();
    mockedUseIsAdmin.mockReturnValue(true);
    document.documentElement.removeAttribute("data-theme");
    document.documentElement.classList.remove("dark", "platform-light");
    const storage = globalThis.localStorage as Partial<Storage> | undefined;
    if (storage && typeof storage.removeItem === "function") {
      storage.removeItem("platform.ui_theme");
      storage.removeItem("platform-theme");
      storage.removeItem("platform:selected-workspace-id");
      storage.removeItem("fsb-rail");
    }
    Object.defineProperty(globalThis, "innerWidth", {
      configurable: true,
      value: 1024,
    });
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = stringFromUnknownValue(input);
        if (url.startsWith("/api/workspaces")) {
          return new Response(JSON.stringify({ workspaces: [] }), {
            headers: { "content-type": "application/json" },
            status: 200,
          });
        }
        if (url.startsWith("/api/jobs/awaiting-approval")) {
          return new Response(JSON.stringify({ jobs: [] }), {
            headers: { "content-type": "application/json" },
            status: 200,
          });
        }
        return new Response(JSON.stringify({ groups: [] }), {
          headers: { "content-type": "application/json" },
          status: 200,
        });
      }) as unknown as typeof fetch,
    );
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    delete (
      globalThis as typeof globalThis & {
        __FS_GLOBAL_SEARCH?: unknown;
      }
    ).__FS_GLOBAL_SEARCH;
  });

  it.each([true, false])("refreshes the mounted workspace picker only after an actual successful create (%s)", async (createSucceeds) => {
    mockAuthenticatedSession({ switchAccount: vi.fn(async () => undefined) });
    const auth = mockedUseAuth.getMockImplementation()?.();
    if (!auth) throw new Error("Authenticated fixture missing");
    localStorage.setItem("platform:selected-workspace-id", "ws-1");
    vi.stubGlobal("EventSource", FakeEventSource as unknown as typeof EventSource);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const original = {
      id: "ws-1", workspace_key: "default", display_name: "Default workspace",
      description: "", projects_count: 0, jobs_count: 0, status: "active",
      metadata_jsonb: {}, deleted_at: "", updated_at: "2026-10-20T06:00:00Z",
    };
    const created = { ...original, id: "ws-created", workspace_key: "created", display_name: "Created workspace" };
    const inventory = [original];
    const pending: Array<ReturnType<typeof createDeferred<Response>>> = [];
    const submitted: unknown[] = [];
    let holdWorkspaceReads = false;
    let mounts = 0;
    let unmounts = 0;
    const json = (payload: unknown, status = 200) => new Response(JSON.stringify(payload), {
      status, headers: { "content-type": "application/json" },
    });
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(stringFromUnknownValue(input), "http://localhost").pathname;
      if (path === "/api/workspaces" && init?.method === "POST") {
        submitted.push(JSON.parse(String(init.body)));
        if (!createSucceeds) return json({ message: "Workspace creation refused" }, 409);
        inventory.push(created);
        holdWorkspaceReads = true;
        return json(created);
      }
      if (path === "/api/workspaces") {
        if (!holdWorkspaceReads) return json({ workspaces: inventory });
        const response = createDeferred<Response>();
        pending.push(response);
        return response.promise;
      }
      if (path === "/api/jobs/awaiting-approval") return json({ jobs: [] });
      if (path === "/api/system/maintenance") return json({ status: "disabled", activated_at: null, owner_kind: null });
      throw new Error(`Unexpected request ${path}`);
    }));
    function RegistryProbe() {
      useEffect(() => { mounts += 1; return () => { unmounts += 1; }; }, []);
      return <RegistryWorkspacesPage />;
    }
    const view = render(
      <AuthContext.Provider value={auth}>
        <QueryClientProvider client={client}>
          <MemoryRouter initialEntries={["/registry/workspaces"]}>
            <AppShell><RegistryProbe /></AppShell>
          </MemoryRouter>
        </QueryClientProvider>
      </AuthContext.Provider>,
    );
    try {
      const user = userEvent.setup();
      await waitFor(() => expect(screen.getByRole("button", { name: "Workspace" })).toHaveTextContent("Default workspace"));
      await user.click(screen.getByRole("button", { name: "New workspace" }));
      await user.type(screen.getByRole("textbox", { name: "Workspace name" }), "Created workspace");
      await user.click(screen.getByRole("button", { name: "Create" }));
      await waitFor(() => expect(submitted).toEqual([{
        workspace_key: "", display_name: "Created workspace", description: "",
      }]));
      if (createSucceeds) {
        await screen.findByText("Workspace created.");
        const search = screen.getByRole("searchbox", { name: "Search workspaces" });
        await user.type(search, "Created");
        expect(search).toHaveFocus();
        await act(async () => {
          holdWorkspaceReads = false;
          for (const response of pending.splice(0)) response.resolve(json({ workspaces: inventory }));
        });
        await screen.findByRole("link", { name: "Created workspace" });
        expect(screen.getByRole("searchbox", { name: "Search workspaces" })).toBe(search);
        expect(search).toHaveValue("Created");
        expect(search).toHaveFocus();
      } else {
        await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Workspace creation refused"));
        await user.click(screen.getByRole("button", { name: "Cancel" }));
      }
      expect(mounts).toBe(1);
      expect(unmounts).toBe(0);
      expect(localStorage.getItem("platform:selected-workspace-id")).toBe("ws-1");
      await user.click(screen.getByRole("button", { name: "Workspace" }));
      expect(screen.getByRole("menuitemradio", { name: "Default workspace" })).toBeChecked();
      if (createSucceeds) {
        await waitFor(() => expect(screen.getByRole("menuitemradio", { name: "Created workspace" })).not.toBeChecked());
      } else {
        expect(screen.queryByRole("menuitemradio", { name: "Created workspace" })).not.toBeInTheDocument();
      }
    } finally {
      view.unmount();
      for (const response of pending) response.resolve(json({ workspaces: inventory }));
      client.clear();
    }
  });

  it("keeps an actual New project draft focused and mounted during 15s and 30s status refreshes", async () => {
    vi.useFakeTimers();
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    mockAuthenticatedSession({ switchAccount: vi.fn(async () => undefined) });
    const auth = mockedUseAuth.getMockImplementation()?.();
    if (!auth) throw new Error("Authenticated fixture missing");
    localStorage.setItem("platform:selected-workspace-id", "ws-1");
    FakeEventSource.instances = [];
    vi.stubGlobal("EventSource", FakeEventSource as unknown as typeof EventSource);
    let polling = false;
    let mounts = 0;
    let unmounts = 0;
    const pending: Array<{ path: string; response: ReturnType<typeof createDeferred<Response>> }> = [];
    const requested: string[] = [];
    const json = (payload: unknown, status = 200) => new Response(JSON.stringify(payload), {
      status, headers: { "content-type": "application/json" },
    });
    const maintenance = (status = "disabled") => ({ status, activated_at: null, owner_kind: status === "disabled" ? null : "manual" });
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(stringFromUnknownValue(input), "http://localhost").pathname;
      requested.push(path);
      if (path === "/api/workspaces") return json({ workspaces: [{
        id: "ws-1", account_id: "acct-primary", tenant_id: "acct-primary", workspace_key: "demo",
        display_name: "Demo workspace", description: "", status: "active", metadata_jsonb: {}, projects_count: 0, jobs_count: 0,
      }] });
      if (path === "/api/v2/projects") return json({ projects: [], page: 1, per_page: 25, total: 0, total_pages: 1 });
      if (path === "/api/workflows") return json([]);
      if (path === "/api/system/maintenance" || path === "/api/jobs/awaiting-approval") {
        if (!polling) return json(path === "/api/system/maintenance" ? maintenance() : { jobs: [] });
        const response = createDeferred<Response>();
        init?.signal?.addEventListener("abort", () => response.reject(new DOMException("Aborted", "AbortError")), { once: true });
        pending.push({ path, response });
        return response.promise;
      }
      throw new Error(`Unexpected request ${path}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    function ProjectFormProbe() {
      useEffect(() => { mounts += 1; return () => { unmounts += 1; }; }, []);
      return <ProjectsListPage />;
    }
    const view = render(
      <AuthContext.Provider value={auth}>
        <QueryClientProvider client={client}>
          <MemoryRouter initialEntries={["/projects"]}>
            <AppShell><ProjectFormProbe /></AppShell>
          </MemoryRouter>
        </QueryClientProvider>
      </AuthContext.Provider>,
    );
    let previousAsyncWrapper: ReturnType<typeof getConfig>["asyncWrapper"] | undefined;
    try {
      previousAsyncWrapper = getConfig().asyncWrapper;
      configure({
        asyncWrapper: async (callback) => {
          const result = await callback();
          await act(async () => { await vi.advanceTimersByTimeAsync(0); });
          return result;
        },
      });
      // Finish initial loads before testing the independent idle polls.
      await act(async () => { await vi.advanceTimersByTimeAsync(0); });
      const user = userEvent.setup({ pointerEventsCheck: 0, advanceTimers: (delay) => { vi.advanceTimersByTime(delay); } });
      await user.click(screen.getByRole("button", { name: "New project" }));
      const form = screen.getByRole("dialog", { name: "Create project" });
      const name = within(form).getByRole("textbox", { name: "Name" });
      let draft = "Unsaved project";
      await user.type(name, draft);
      await act(async () => { await vi.advanceTimersByTimeAsync(0); });
      function expectUninterrupted() {
        expect(within(screen.getByRole("dialog", { name: "Create project" })).getByRole("textbox", { name: "Name" })).toBe(name);
        expect(name).toHaveValue(draft);
        expect(name).toHaveFocus();
        expect(mounts).toBe(1);
        expect(unmounts).toBe(0);
      }
      async function finishPolls(approvalStatus = 200, maintenanceStatus = "disabled", jobs: unknown[] = []) {
        await act(async () => {
          for (const request of pending.splice(0)) {
            request.response.resolve(request.path === "/api/system/maintenance"
              ? json(maintenance(maintenanceStatus))
              : json(approvalStatus === 200 ? { jobs } : { error: "Approvals temporarily unavailable" }, approvalStatus));
          }
          await vi.advanceTimersByTimeAsync(0);
        });
      }
      expectUninterrupted();
      polling = true;
      // Maintenance re-checks every five minutes; approvals refresh every 30 s.
      await act(async () => { await vi.advanceTimersByTimeAsync(30_000); });
      expect(pending.map((request) => request.path)).toEqual(["/api/jobs/awaiting-approval"]);
      expectUninterrupted();
      await act(async () => { await vi.advanceTimersByTimeAsync(400); });
      expectUninterrupted();
      await user.keyboard(" at30"); draft += " at30";
      expectUninterrupted();
      await finishPolls();
      await act(async () => { await vi.advanceTimersByTimeAsync(29_600); });
      expect(pending.map((request) => request.path)).toEqual(["/api/jobs/awaiting-approval"]);
      expectUninterrupted();
      await finishPolls(503);
      expectUninterrupted();
      await user.keyboard(" after error"); draft += " after error";
      expectUninterrupted();
      await act(async () => { globalThis.dispatchEvent(new Event("focus")); });
      expectUninterrupted();
      await finishPolls(200, "draining", [{ job_id: 1001, job_type: "workflow", status: "awaiting_approval", selected_workflow: "weekly_report", project_name: "Demo project", can_decide: true }]);
      expect(screen.getByText("Maintenance Mode is starting")).toBeInTheDocument();
      expect(screen.getByTestId("approval-badge")).toHaveTextContent("1");
      expectUninterrupted();
      expect(requested.filter((path) => path === "/api/jobs/awaiting-approval")).toHaveLength(4);
      expect(requested.filter((path) => path === "/api/system/maintenance")).toHaveLength(2);
      expect(fetchMock.mock.calls.every(([, init]) => !init?.method || init.method === "GET")).toBe(true);
    } finally {
      if (previousAsyncWrapper) configure({ asyncWrapper: previousAsyncWrapper });
      await act(async () => {
        view.unmount();
        for (const request of pending.splice(0)) request.response.resolve(json({}));
        await vi.advanceTimersByTimeAsync(0);
      });
      client.clear();
      vi.clearAllTimers();
      vi.useRealTimers();
    }
  });

  it.each([false, true])("shows the active company and scoped role in the opted-in menu (switcher: %s)", async (multiple) => {
    mockAuthenticatedSession({
      switchAccount: vi.fn(async () => undefined),
      sessionOverrides: { account_admin_labels: {
        installation: "Installation administrator",
        account: "Company administrator",
        installation_account_id: "acct-primary",
      } },
      userMemberships: [
        { account_id: "acct-primary", account_name: "Primary Account", role: "admin", is_active: true },
        ...(multiple ? [{ account_id: "acct-ops", account_name: "Ops Account", role: "admin", is_active: true }] : []),
      ],
    });
    await renderShell("/projects");
    fireEvent.click(screen.getByRole("button", { name: "Account menu" }));
    const menu = within(screen.getByRole("menu", { name: "Account menu" }));
    expect(menu.getAllByText("Primary Account")).toHaveLength(multiple ? 2 : 1);
    expect(menu.getAllByText("Global Admin")).toHaveLength(multiple ? 2 : 1);
    if (multiple) {
      expect(within(menu.getByRole("menuitemradio", { name: "Ops Account" })).getByText("Tenant Admin")).toBeVisible();
    } else {
      expect(menu.queryByRole("group", { name: "Accounts" })).not.toBeInTheDocument();
    }
  });

  it("lets a person in several active accounts switch the session's account", async () => {
    const switchAccount = vi.fn(async () => undefined);
    mockAuthenticatedSession({
      switchAccount,
      userMemberships: [
        {
          account_id: "acct-primary",
          account_name: "Primary Account",
          role: "owner",
          is_active: true,
          is_default: true,
        },
        {
          account_id: "acct-ops",
          account_name: "Ops Account",
          role: "admin",
          is_active: true,
        },
        {
          account_id: "acct-closed",
          account_name: "Closed Account",
          role: "admin",
          is_active: false,
        },
      ],
    });

    await renderShell("/projects");

    fireEvent.click(screen.getByRole("button", { name: "Account menu" }));

    const accounts = screen.getByRole("group", { name: "Accounts" });
    expect(within(accounts).getByRole("menuitemradio", { name: "Primary Account" })).toBeChecked();
    expect(within(accounts).getByRole("menuitemradio", { name: "Ops Account" })).not.toBeChecked();
    // A disabled account cannot be switched into, so it is not offered.
    expect(screen.queryByText("Closed Account")).not.toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: "Account profile" })).toHaveAttribute("href", "/settings/account");
    expect(screen.getByRole("menuitem", { name: "Log out" })).toBeVisible();

    // The current account is already active: choosing it again does nothing.
    fireEvent.click(within(accounts).getByRole("menuitemradio", { name: "Primary Account" }));
    expect(switchAccount).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Account menu" }));
    fireEvent.click(screen.getByRole("menuitemradio", { name: "Ops Account" }));
    await waitFor(() => expect(switchAccount).toHaveBeenCalledWith("acct-ops"));
    expect(switchAccount).toHaveBeenCalledTimes(1);
  });

  it("offers no account switch when only one membership is still active", async () => {
    const switchAccount = vi.fn(async () => undefined);
    mockAuthenticatedSession({
      switchAccount,
      userMemberships: [
        {
          account_id: "acct-primary",
          account_name: "Primary Account",
          role: "owner",
          is_active: true,
          is_default: true,
        },
        {
          account_id: "acct-closed",
          account_name: "Closed Account",
          role: "admin",
          is_active: false,
        },
      ],
    });

    await renderShell();
    fireEvent.click(screen.getByRole("button", { name: "Account menu" }));

    expect(screen.queryByRole("group", { name: "Accounts" })).not.toBeInTheDocument();
    expect(screen.queryByText("Closed Account")).not.toBeInTheDocument();
    expect(switchAccount).not.toHaveBeenCalled();
  });

  it("shows the person's role in each account and hides accounts without a role", async () => {
    const switchAccount = vi.fn(async () => undefined);
    mockAuthenticatedSession({
      switchAccount,
      userMemberships: [
        { account_id: "acct-primary", account_name: "Primary Account", role: "admin", is_active: true, is_default: true },
        { account_id: "acct-ops", account_name: "Ops Account", role: "viewer", is_active: true },
        { account_id: "acct-none", account_name: "Roleless Account", role: "", is_active: true },
      ],
    });

    await renderShell("/projects");
    fireEvent.click(screen.getByRole("button", { name: "Account menu" }));

    const accounts = screen.getByRole("group", { name: "Accounts" });
    expect(within(within(accounts).getByRole("menuitemradio", { name: "Primary Account" })).getByText("Admin")).toBeVisible();
    expect(within(within(accounts).getByRole("menuitemradio", { name: "Ops Account" })).getByText("Viewer")).toBeVisible();
    // ADR 0085: no role there means nothing to do there, so it is not offered.
    expect(screen.queryByText("Roleless Account")).not.toBeInTheDocument();
  });

  it("shows the company role a module names instead of the membership's system role", async () => {
    mockAuthenticatedSession({
      switchAccount: vi.fn(async () => undefined),
      sessionOverrides: { account_admin_labels: {
        installation: "Installation administrator",
        account: "Company administrator",
        installation_account_id: "acct-primary",
      } },
      userMemberships: [
        { account_id: "acct-primary", account_name: "Primary Account", role: "operator", role_label: "Workflow administrator", is_active: true, is_default: true },
        { account_id: "acct-ops", account_name: "Ops Account", role: "viewer", is_active: true },
        { account_id: "acct-places", account_name: "Places Account", role: "operator", role_label: "Selected places", is_active: true },
      ],
    });

    await renderShell("/projects");
    fireEvent.click(screen.getByRole("button", { name: "Account menu" }));

    const menu = within(screen.getByRole("menu", { name: "Account menu" }));
    const accounts = within(menu.getByRole("group", { name: "Accounts" }));
    // The current company's badge in the header and its entry in the list.
    expect(menu.getAllByText("Workflow administrator")).toHaveLength(2);
    expect(within(accounts.getByRole("menuitemradio", { name: "Primary Account" })).queryByText("Operator")).not.toBeInTheDocument();
    expect(within(accounts.getByRole("menuitemradio", { name: "Ops Account" })).getByText("Viewer")).toBeVisible();
    expect(within(accounts.getByRole("menuitemradio", { name: "Places Account" })).getByText("Selected places")).toBeVisible();
  });

  it("reloads the session when a switch is refused", async () => {
    const switchAccount = vi.fn(async () => {
      throw new Error("You have no role in this company. Ask its administrator.");
    });
    mockAuthenticatedSession({
      switchAccount,
      userMemberships: [
        { account_id: "acct-primary", account_name: "Primary Account", role: "admin", is_active: true, is_default: true },
        { account_id: "acct-ops", account_name: "Ops Account", role: "viewer", is_active: true },
      ],
    });

    await renderShell("/projects");
    fireEvent.click(screen.getByRole("button", { name: "Account menu" }));
    fireEvent.click(screen.getByRole("menuitemradio", { name: "Ops Account" }));

    await waitFor(() => expect(switchAccount).toHaveBeenCalledWith("acct-ops"));
    const auth = mockedUseAuth.mock.results.at(-1)?.value as { refresh: ReturnType<typeof vi.fn> };
    await waitFor(() => expect(auth.refresh).toHaveBeenCalled());
  });

  it("does not expose the default tenant in the personal menu", async () => {
    const switchAccount = vi.fn(async () => undefined);
    mockAuthenticatedSession({
      switchAccount,
      userMemberships: [
        {
          account_id: "acct-primary",
          account_name: "Primary Account",
          role: "owner",
          is_active: true,
          is_default: true,
        },
      ],
    });

    await renderShell();
    fireEvent.click(screen.getByRole("button", { name: "Account menu" }));
    expect(screen.queryByText("Primary Account")).not.toBeInTheDocument();
    expect(screen.queryByText("Current account")).not.toBeInTheDocument();
    expect(screen.queryByRole("group", { name: "Accounts" })).not.toBeInTheDocument();
    expect(switchAccount).not.toHaveBeenCalled();
  });

  it("treats resume-pending approval events as approval refresh triggers", () => {
    expect(
      approvalJobSubtitle({
        id: 228,
        project_name: "Demo",
        selected_workflow: "weekly_report",
        status: "resume_pending",
      }),
    ).toBe("Demo · Weekly Report · Resume queued");
    expect(
      shouldRefreshApprovalsFromEvent({
        job_id: 228,
        event_type: "job.status.changed",
        status: "resume_pending",
      }),
    ).toBe(true);
  });

  it("lists the workspaces a signed-in non-admin reaches", async () => {
    const switchAccount = vi.fn(async () => undefined);
    mockAuthenticatedSession({ switchAccount });
    mockedUseIsAdmin.mockReturnValue(false);

    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      createElement(
        QueryClientProvider,
        { client: queryClient },
        createElement(
          MemoryRouter,
          null,
          createElement(AppShell, null, createElement("div", null, "content")),
        ),
      ),
    );

    // Wait for the shell to settle by observing an ungated request.
    await waitFor(() => {
      const fetchMock = vi.mocked(globalThis.fetch);
      const requestedUrls = fetchMock.mock.calls.map(([input]) => stringFromUnknownValue(input));
      expect(requestedUrls).toEqual(
        expect.arrayContaining(["/api/jobs/awaiting-approval"]),
      );
    });

    // Anyone who reads projects lists the workspaces they reach; the server filters them.
    const fetchMock = vi.mocked(globalThis.fetch);
    const requestedUrls = fetchMock.mock.calls.map(([input]) => stringFromUnknownValue(input));
    expect(requestedUrls.some((url) => url.startsWith("/api/workspaces"))).toBe(true);
  });

  it.each([
    { role: "admin", installationAdmin: true },
    { role: "admin", installationAdmin: false },
    { role: "operator", installationAdmin: false },
    { role: "viewer", installationAdmin: false },
  ])("checks update notices in the authorized context ($role, installation admin: $installationAdmin)", async ({ role, installationAdmin }) => {
    mockAuthenticatedSession({
      switchAccount: vi.fn(async () => undefined),
      sessionOverrides: {
        roles: [role],
        installation_admin: installationAdmin,
        user: { id: "7", account_id: "acct-primary", roles: [role], permissions: permissionsForRoles([role]) },
      },
    });
    mockedUseIsAdmin.mockReturnValue(role === "admin");
    const fallbackFetch = globalThis.fetch;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (stringFromUnknownValue(input) === "/api/system/core-updates") {
        return new Response(JSON.stringify({
          status: "update_available", current_version: "0.9.17", latest_version: "0.9.18",
          release_url: "https://github.com/Flow-Steward/flow-steward-app/releases/tag/v0.9.18",
        }), { headers: { "content-type": "application/json" } });
      }
      if (stringFromUnknownValue(input) === "/api/extensions/catalog/updates") {
        return new Response(JSON.stringify({ count: 2, items: [], checked: true }), {
          headers: { "content-type": "application/json" },
        });
      }
      return fallbackFetch(input, init);
    }));
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter><AppShell>content</AppShell></MemoryRouter>
      </QueryClientProvider>,
    );
    await waitFor(() => expect(globalThis.fetch).toHaveBeenCalledWith("/api/jobs/awaiting-approval", expect.anything()));
    if (role === "admin") {
      await waitFor(() => expect(screen.getByRole("link", { name: "Extensions, 2 updates available" })).toBeVisible());
      expect(screen.getByRole("link", { name: "Extensions, 2 updates available" })).toHaveAttribute("href", "/extensions");
    } else {
      expect(screen.queryByRole("link", { name: /Extensions/ })).not.toBeInTheDocument();
      expect(vi.mocked(globalThis.fetch).mock.calls.some(([input]) => String(input).startsWith("/api/extensions/catalog/updates"))).toBe(false);
    }
    if (installationAdmin) {
      await waitFor(() => expect(screen.getByText("Flow Steward 0.9.18 is available")).toBeVisible());
    } else {
      expect(screen.queryByText("Flow Steward 0.9.18 is available")).not.toBeInTheDocument();
      expect(vi.mocked(globalThis.fetch).mock.calls.some(([input]) => String(input).startsWith("/api/system/core-updates"))).toBe(false);
    }
  });

  it("keeps product navigation and approvals accessible without an assistant surface", async () => {
    const switchAccount = vi.fn(async () => undefined);
    mockAuthenticatedSession({ switchAccount });

    await renderShell();

    expect(screen.getByRole("link", { name: "Projects" })).toHaveAttribute("href", "/projects");
    expect(screen.getByRole("link", { name: "Jobs" })).toHaveAttribute("href", "/jobs");
    expect(screen.getByRole("link", { name: "Workflows" })).toHaveAttribute("href", "/registry/workflows");
    expect(screen.queryByRole("button", { name: /assistant/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /chat|assistant/i })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /approvals/i }));
    await waitFor(() => expect(screen.getByText("No approvals are waiting.")).toBeInTheDocument());
  });

  it("keeps approval queue failures visible and reloads the queue on retry", async () => {
    mockAuthenticatedSession({ switchAccount: vi.fn(async () => undefined) });
    let approvalsAvailable = false;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      if (stringFromUnknownValue(input).startsWith("/api/jobs/awaiting-approval")) {
        return new Response(JSON.stringify(approvalsAvailable
          ? { jobs: [{ id: "42", display_summary: "Review deployment", can_decide: true }] }
          : { detail: "Approval queue unavailable" }), {
          status: approvalsAvailable ? 200 : 503,
          headers: { "content-type": "application/json" },
        });
      }
      return new Response(JSON.stringify({ workspaces: [] }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    }));

    await renderShell();
    fireEvent.click(screen.getByRole("button", { name: "Open approvals" }));

    await waitFor(() => expect(screen.getByText("Approval queue unavailable")).toBeInTheDocument());
    expect(screen.queryByText("No approvals are waiting.")).not.toBeInTheDocument();
    approvalsAvailable = true;
    fireEvent.click(screen.getByRole("button", { name: "Retry approvals" }));

    await waitFor(() => expect(screen.getByRole("button", { name: "Review deployment" })).toBeInTheDocument());
    expect(screen.getByTestId("approval-badge")).toHaveTextContent("1");
    expect(screen.queryByText("Approval queue unavailable")).not.toBeInTheDocument();
  });

  it("hides the account switcher when the user has one account", async () => {
    mockAuthenticatedSession({
      switchAccount: vi.fn(async () => undefined),
      userMemberships: [
        {
          account_id: "acct-primary",
          account_name: "Primary Account",
          role: "owner",
          is_active: true,
          is_default: true,
        },
      ],
    });

    await renderShell();
    fireEvent.click(screen.getByRole("button", { name: "Account menu" }));

    expect(screen.queryByRole("menuitemradio", { name: /Primary Account/i })).not.toBeInTheDocument();
    expect(screen.queryByText("acct-primary")).not.toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: "Log out" })).toBeInTheDocument();
  });

  it("does not expose session-level tenants when user memberships are missing", async () => {
    mockAuthenticatedSession({
      switchAccount: vi.fn(async () => undefined),
      userMemberships: [],
      sessionMemberships: [
        {
          account_id: "acct-primary",
          account_name: "Primary Account",
          role: "owner",
          is_active: true,
        },
        {
          account_id: "acct-analytics",
          account_name: "Analytics Account",
          role: "viewer",
          is_active: true,
        },
      ],
    });

    await renderShell();
    fireEvent.click(screen.getByRole("button", { name: "Account menu" }));

    expect(screen.queryByText("Analytics Account")).not.toBeInTheDocument();
    expect(screen.queryByText("Primary Account")).not.toBeInTheDocument();
    expect(screen.queryByText("acct-analytics")).not.toBeInTheDocument();
  });

  it("adds primary navigation to the sidebar without removing role-based sections", async () => {
    mockAuthenticatedSession({
      switchAccount: vi.fn(async () => undefined),
    });

    await renderShell();

    const sidebar = screen.getByTestId("app-shell-sidebar");
    expect(sidebar).toHaveTextContent("Dashboard");
    expect(sidebar).toHaveTextContent("Projects");
    expect(sidebar).toHaveTextContent("Jobs");
    // Built-in management chat is retired.
    expect(sidebar).not.toHaveTextContent("Chat");
    expect(sidebar).toHaveTextContent("MCP");
    expect(sidebar).toHaveTextContent("Settings");
    expect(sidebar).not.toHaveTextContent("User settings");
    expect(sidebar).not.toHaveTextContent("Users & access");
  });

  it.each([
    ["admin", true],
    ["operator", false],
    ["viewer", false],
  ])("shows Users & access in the account menu to %s: %s", async (role, visible) => {
    mockAuthenticatedSession({
      switchAccount: vi.fn(async () => undefined),
      sessionOverrides: {
        roles: [role],
        user: { id: "7", account_id: "acct-primary", roles: [role], permissions: permissionsForRoles([role]) },
      },
    });
    mockedUseIsAdmin.mockReturnValue(role === "admin");
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter><AppShell>content</AppShell></MemoryRouter>
      </QueryClientProvider>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "Account menu" }));

    const menu = screen.getByRole("menu", { name: "Account menu" });
    if (visible) {
      expect(within(menu).getByRole("menuitem", { name: "Users & access" })).toBeInTheDocument();
    } else {
      expect(within(menu).queryByRole("menuitem", { name: "Users & access" })).not.toBeInTheDocument();
    }
  });

  // ADR 0076: the menus come from the permissions in the session, not from role names.
  it.each([
    ["admin", { system: true, operatorSecrets: false, sections: false }],
    ["operator", { system: false, operatorSecrets: true, sections: true }],
    // secrets.read opens the Secrets page read-only (ADR 0076 §8c, 2026-12-22).
    ["viewer", { system: false, operatorSecrets: true, sections: true }],
  ] as const)("shows %s the menus of their permissions", async (role, expected) => {
    mockAuthenticatedSession({
      switchAccount: vi.fn(async () => undefined),
      sessionOverrides: {
        roles: [role],
        user: { id: "7", account_id: "acct-primary", roles: [role], permissions: permissionsForRoles([role]) },
      },
    });
    mockedUseIsAdmin.mockReturnValue(role === "admin");
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter><AppShell>content</AppShell></MemoryRouter>
      </QueryClientProvider>,
    );

    const sidebar = await screen.findByTestId("app-shell-sidebar");
    const links = () => within(sidebar).queryAllByRole("link").map((link) => link.getAttribute("href"));
    expect(links().includes("/monitoring")).toBe(expected.system);
    expect(links().includes("/trash")).toBe(expected.system);
    expect(links().includes("/extensions")).toBe(expected.system);
    expect(links().includes("/registry/secrets")).toBe(expected.system);
    expect(links().includes("/secrets")).toBe(expected.operatorSecrets);
    expect(links().includes("/dashboard")).toBe(!expected.sections);
  });

  // ADR 0076 §8c: building the workflows of one's places opens the Workflows page only.
  it.each(["operator", "viewer"] as const)(
    "shows a %s who builds workflows through a role of a place the Workflows registry page only",
    async (role) => {
      mockAuthenticatedSession({
        switchAccount: vi.fn(async () => undefined),
        sessionOverrides: {
          roles: [role],
          user: {
            id: "7",
            account_id: "acct-primary",
            roles: [role],
            permissions: permissionsForRoles([role]),
            project_permissions: { "project-finance": ["projects.read", "workflows.read", "workflows.manage"] },
            place_only_permissions: ["workflows.manage"],
          },
        },
      });
      mockedUseIsAdmin.mockReturnValue(false);
      render(
        <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
          <MemoryRouter><AppShell>content</AppShell></MemoryRouter>
        </QueryClientProvider>,
      );

      const sidebar = await screen.findByTestId("app-shell-sidebar");
      const links = within(sidebar).queryAllByRole("link").map((link) => link.getAttribute("href"));
      expect(links).toContain("/registry/workflows");
      expect(links).toContain("/jobs");
      expect(links).not.toContain("/extensions");
      for (const adminOnly of ["/registry/agents", "/registry/mcp", "/registry/tools", "/registry/skills", "/registry/guardrails", "/registry/workspaces", "/registry/datasets", "/registry/data-connections", "/registry/secrets", "/monitoring"]) {
        expect(links).not.toContain(adminOnly);
      }
    },
  );

  // ADR 0076 §8c "company sections": what a workflow is built from, as the admin sees it.
  it("shows a workflow administrator the sections a workflow is built from", async () => {
    mockAuthenticatedSession({
      switchAccount: vi.fn(async () => undefined),
      sessionOverrides: {
        roles: ["viewer"],
        user: {
          id: "7",
          account_id: "acct-primary",
          roles: ["viewer"],
          permissions: permissionsForRoles(["viewer"]),
          project_permissions: { "project-finance": ["projects.read", "workflows.read", "workflows.manage"] },
          place_only_permissions: [
            "workflows.manage", "agents.manage", "skills.manage", "tools.manage",
            "guardrails.manage", "datasets.manage", "extensions.request",
          ],
        },
      },
    });
    mockedUseIsAdmin.mockReturnValue(false);
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter><AppShell>content</AppShell></MemoryRouter>
      </QueryClientProvider>,
    );

    const sidebar = await screen.findByTestId("app-shell-sidebar");
    const links = within(sidebar).queryAllByRole("link").map((link) => link.getAttribute("href"));
    for (const shown of ["/jobs", "/registry/agents", "/registry/tools", "/registry/skills", "/registry/workflows", "/registry/guardrails", "/registry/datasets", "/extensions"]) {
      expect(links).toContain(shown);
    }
    for (const adminOnly of ["/registry/mcp", "/registry/workspaces", "/registry/data-connections", "/registry/secrets", "/monitoring", "/trash"]) {
      expect(links).not.toContain(adminOnly);
    }
  });

  it("keeps the Workflows registry page from a person whose place role does not build workflows", async () => {
    mockAuthenticatedSession({
      switchAccount: vi.fn(async () => undefined),
      sessionOverrides: {
        roles: ["viewer"],
        user: {
          id: "7",
          account_id: "acct-primary",
          roles: ["viewer"],
          permissions: permissionsForRoles(["viewer"]),
          project_permissions: { "project-finance": ["projects.read", "workflows.read", "workflows.run"] },
          place_only_permissions: ["workflows.run"],
        },
      },
    });
    mockedUseIsAdmin.mockReturnValue(false);
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter><AppShell>content</AppShell></MemoryRouter>
      </QueryClientProvider>,
    );

    const sidebar = await screen.findByTestId("app-shell-sidebar");
    expect(within(sidebar).queryAllByRole("link").map((link) => link.getAttribute("href"))).not.toContain("/registry/workflows");
  });

  it("shows a person whose session carries no permissions no configuration menus", async () => {
    mockAuthenticatedSession({
      switchAccount: vi.fn(async () => undefined),
      sessionOverrides: {
        roles: ["admin"],
        // A principal that is not role-based: the interface does not guess from the role name.
        user: { id: "7", account_id: "acct-primary", roles: ["admin"], permissions: null },
      },
    });
    mockedUseIsAdmin.mockReturnValue(false);
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter><AppShell>content</AppShell></MemoryRouter>
      </QueryClientProvider>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "Account menu" }));

    const sidebar = screen.getByTestId("app-shell-sidebar");
    expect(within(sidebar).queryByRole("link", { name: /Monitoring/ })).not.toBeInTheDocument();
    expect(within(screen.getByRole("menu", { name: "Account menu" })).queryByRole("menuitem", { name: "Users & access" })).not.toBeInTheDocument();
  });

  it("keeps workspace, theme, and account controls out of the Header", async () => {
    mockAuthenticatedSession({
      switchAccount: vi.fn(async () => undefined),
    });

    await renderShell();

    const header = within(screen.getByTestId("app-shell-header-frame"));
    expect(header.queryByRole("button", { name: "Workspace" })).not.toBeInTheDocument();
    expect(header.queryByRole("button", { name: "Light theme" })).not.toBeInTheDocument();
    expect(header.queryByRole("button", { name: "Dark theme" })).not.toBeInTheDocument();
    expect(header.queryByRole("button", { name: "Account menu" })).not.toBeInTheDocument();
  });

  it("opens and focuses one Advanced Search surface from the keyboard", async () => {
    mockAuthenticatedSession({
      switchAccount: vi.fn(async () => undefined),
    });
    await renderShell();
    const returnTarget = screen.getByRole("button", { name: "Account menu" });
    returnTarget.focus();

    fireEvent.keyDown(globalThis.window, { ctrlKey: true, key: "k" });

    const dialog = await screen.findByRole("dialog", { name: "Advanced search" });
    const combobox = within(dialog).getByRole("combobox", {
      name: "Search Flow Steward",
    });
    await waitFor(() => expect(combobox).toHaveFocus());

    fireEvent.keyDown(dialog, { key: "Escape" });

    expect(
      screen.queryByRole("dialog", { name: "Advanced search" }),
    ).not.toBeInTheDocument();
    await waitFor(() => expect(returnTarget).toHaveFocus());
  });

  it("opens Advanced Search from the compact trigger and returns focus to it", async () => {
    mockAuthenticatedSession({
      switchAccount: vi.fn(async () => undefined),
    });
    await renderShell();
    const trigger = screen.getByRole("button", { name: "Global search" });
    trigger.focus();

    fireEvent.click(trigger);

    const dialog = await screen.findByRole("dialog", { name: "Advanced search" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Close advanced search" }));

    expect(
      screen.queryByRole("dialog", { name: "Advanced search" }),
    ).not.toBeInTheDocument();
    await waitFor(() => expect(trigger).toHaveFocus());
  });

  it("preserves the original return target across repeated Search shortcuts", async () => {
    mockAuthenticatedSession({
      switchAccount: vi.fn(async () => undefined),
    });
    await renderShell();
    const returnTarget = screen.getByRole("button", { name: "Account menu" });
    returnTarget.focus();

    fireEvent.keyDown(globalThis.window, { ctrlKey: true, key: "k" });
    const dialog = await screen.findByRole("dialog", { name: "Advanced search" });
    // Re-triggering while open must not adopt a control inside the dialog as the target.
    fireEvent.keyDown(globalThis.window, { ctrlKey: true, key: "k" });

    fireEvent.keyDown(dialog, { key: "Escape" });

    await waitFor(() => expect(returnTarget).toHaveFocus());
  });

  it("opens the Search surface from the Header without issuing a search request", async () => {
    mockAuthenticatedSession({
      switchAccount: vi.fn(async () => undefined),
    });
    await renderShell();
    const fetchMock = vi.mocked(globalThis.fetch);
    fetchMock.mockClear();

    fireEvent.click(screen.getByRole("button", { name: "Global search" }));

    await screen.findByRole("dialog", { name: "Advanced search" });
    const searched = fetchMock.mock.calls
      .map(([input]) => stringFromUnknownValue(input))
      .filter((url) => url.startsWith("/api/search?"));
    // An empty query never reaches the backend.
    expect(searched).toEqual([]);
  });

  it("uses the configured title for a registered route breadcrumb", async () => {
    mockAuthenticatedSession({
      switchAccount: vi.fn(async () => undefined),
      sessionOverrides: {
        registered_pages: [
          {
            component_key: "audit_center",
            page_key: "audit_center",
            path: "/custom/audit-center",
            title: "Audit Center",
          },
        ],
      },
    });

    await renderShell("/custom/audit-center");

    expect(
      screen.getByRole("navigation", { name: "Breadcrumb" }),
    ).toHaveTextContent("Audit Center");
  });

  it("uses the configured title for a settings route breadcrumb", async () => {
    mockAuthenticatedSession({
      switchAccount: vi.fn(async () => undefined),
      sessionOverrides: {
        settings_pages: [
          {
            page_key: "custom_models",
            path: "/settings/custom-models",
            settings_tab: true,
            title: "Custom Model Providers",
          },
        ],
      },
    });

    await renderShell("/settings/custom-models");

    expect(
      screen.getByRole("navigation", { name: "Breadcrumb" }),
    ).toHaveTextContent("Custom Model Providers");
  });

  it("uses the breakpoint rail default and persists an explicit toggle", async () => {
    mockAuthenticatedSession({
      switchAccount: vi.fn(async () => undefined),
    });
    Object.defineProperty(globalThis, "innerWidth", {
      configurable: true,
      value: 768,
    });

    await renderShell();

    // The rail edge has the same name; Header's PanelLeft is the one asserted here.
    const sidebarTrigger = within(screen.getByRole("banner")).getByRole("button", {
      name: "Toggle sidebar",
    });
    expect(screen.getByTestId("app-shell-layout")).toHaveAttribute(
      "data-rail-state",
      "collapsed",
    );
    expect(sidebarTrigger).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(sidebarTrigger);
    expect(screen.getByTestId("app-shell-layout")).toHaveAttribute(
      "data-rail-state",
      "expanded",
    );
    expect(sidebarTrigger).toHaveAttribute("aria-expanded", "true");
    expect(localStorage.getItem("fsb-rail")).toBe("expanded");
  });

  it("opens the navigation as a drawer from the header's menu button and closes it on navigation", async () => {
    mockAuthenticatedSession({
      switchAccount: vi.fn(async () => undefined),
    });

    await renderShell();

    const layout = screen.getByTestId("app-shell-layout");
    const menuButton = within(screen.getByRole("banner")).getByRole("button", { name: "Open menu" });
    expect(menuButton).toHaveAttribute("aria-controls", "app-shell-navigation");
    expect(menuButton).toHaveAttribute("aria-expanded", "false");
    expect(layout).toHaveAttribute("data-mobile-nav", "closed");
    fireEvent.click(menuButton);
    expect(layout).toHaveAttribute("data-mobile-nav", "open");
    expect(menuButton).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("button", { name: "Close menu" })).toHaveFocus();
    fireEvent.click(screen.getByRole("link", { name: "Jobs" }));
    await waitFor(() => expect(layout).toHaveAttribute("data-mobile-nav", "closed"));
  });

  it("shows workspace failure without removing the current shell and retries", async () => {
    mockAuthenticatedSession({
      switchAccount: vi.fn(async () => undefined),
    });
    let workspaceRequests = 0;
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = stringFromUnknownValue(input);
      if (url.startsWith("/api/workspaces")) {
        workspaceRequests += 1;
        if (workspaceRequests === 1) {
          throw new Error("Workspace load failed");
        }
        return new Response(
          JSON.stringify({
            workspaces: [
              {
                id: "workspace-atlas",
                workspace_key: "atlas",
                display_name: "Atlas",
              },
            ],
          }),
          {
            status: 200,
            headers: { "content-type": "application/json" },
          },
        );
      }
      if (url.startsWith("/api/jobs/awaiting-approval")) {
        return new Response(JSON.stringify({ jobs: [] }), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }
      return new Response(JSON.stringify({ groups: [] }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock as unknown as typeof fetch);

    await renderShell();
    fireEvent.click(screen.getByRole("button", { name: "Workspace" }));
    expect(screen.getByText("Unable to load workspaces.")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Retry workspaces" }));

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Workspace" })).toHaveTextContent(
        "Atlas",
      );
    });
    expect(screen.getByRole("navigation", { name: "Primary" })).toBeVisible();
  });

  it("ignores an older workspace failure after a newer refresh succeeds", async () => {
    mockAuthenticatedSession({
      switchAccount: vi.fn(async () => undefined),
    });
    const firstWorkspaceRequest = createDeferred<Response>();
    let workspaceRequests = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = stringFromUnknownValue(input);
        if (url.startsWith("/api/workspaces")) {
          workspaceRequests += 1;
          if (workspaceRequests === 1) return firstWorkspaceRequest.promise;
          return new Response(
            JSON.stringify({
              workspaces: [
                {
                  id: "workspace-new",
                  workspace_key: "new",
                  display_name: "Newest workspace",
                },
              ],
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        if (url.startsWith("/api/jobs/awaiting-approval")) {
          return new Response(JSON.stringify({ jobs: [] }), {
            status: 200,
            headers: { "content-type": "application/json" },
          });
        }
        return new Response(JSON.stringify({ groups: [] }), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }) as unknown as typeof fetch,
    );

    await renderShell();
    await act(async () => {
      globalThis.dispatchEvent(new Event(WORKSPACES_CHANGED_EVENT));
    });
    await waitFor(() => expect(workspaceRequests).toBe(2));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Workspace" })).toHaveTextContent(
        "Newest workspace",
      ),
    );

    await act(async () => {
      firstWorkspaceRequest.reject(new Error("stale failure"));
      await Promise.resolve();
    });
    fireEvent.click(screen.getByRole("button", { name: "Workspace" }));
    expect(screen.queryByText("Unable to load workspaces.")).not.toBeInTheDocument();
  });

  it("ignores an older workspace success after a newer refresh fails", async () => {
    mockAuthenticatedSession({
      switchAccount: vi.fn(async () => undefined),
    });
    const firstWorkspaceRequest = createDeferred<Response>();
    let workspaceRequests = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = stringFromUnknownValue(input);
        if (url.startsWith("/api/workspaces")) {
          workspaceRequests += 1;
          if (workspaceRequests === 1) return firstWorkspaceRequest.promise;
          throw new Error("newest failure");
        }
        if (url.startsWith("/api/jobs/awaiting-approval")) {
          return new Response(JSON.stringify({ jobs: [] }), {
            status: 200,
            headers: { "content-type": "application/json" },
          });
        }
        return new Response(JSON.stringify({ groups: [] }), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }) as unknown as typeof fetch,
    );

    await renderShell();
    await act(async () => {
      globalThis.dispatchEvent(new Event(WORKSPACES_CHANGED_EVENT));
    });
    await waitFor(() => expect(workspaceRequests).toBe(2));
    fireEvent.click(screen.getByRole("button", { name: "Workspace" }));
    await waitFor(() => expect(screen.getByText("Unable to load workspaces.")).toBeVisible());

    await act(async () => {
      firstWorkspaceRequest.resolve(
        new Response(
          JSON.stringify({
            workspaces: [
              {
                id: "workspace-stale",
                workspace_key: "stale",
                display_name: "Stale workspace",
              },
            ],
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );
      await Promise.resolve();
    });

    expect(screen.getByText("Unable to load workspaces.")).toBeVisible();
    expect(screen.queryByText("Stale workspace")).not.toBeInTheDocument();
  });

  it("invalidates an in-flight workspace request after the signed-in user is gone", async () => {
    mockAuthenticatedSession({
      switchAccount: vi.fn(async () => undefined),
    });
    const adminWorkspaceRequest = createDeferred<Response>();
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = stringFromUnknownValue(input);
        if (url.startsWith("/api/workspaces")) return adminWorkspaceRequest.promise;
        if (url.startsWith("/api/jobs/awaiting-approval")) {
          return new Response(JSON.stringify({ jobs: [] }), {
            status: 200,
            headers: { "content-type": "application/json" },
          });
        }
        return new Response(JSON.stringify({ groups: [] }), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }) as unknown as typeof fetch,
    );

    const view = await renderShell();
    // Anyone signed in lists the workspaces they reach, so the request is dropped once
    // the session has no user any more.
    mockAuthenticatedSession({
      switchAccount: vi.fn(async () => undefined),
      sessionOverrides: { user: null },
    });
    view.rerender(
      createElement(
        QueryClientProvider,
        { client: new QueryClient({ defaultOptions: { queries: { retry: false } } }) },
        createElement(
          MemoryRouter,
          null,
          createElement(AppShell, null, createElement("div", null, "content")),
        ),
      ),
    );

    await act(async () => {
      adminWorkspaceRequest.resolve(
        new Response(
          JSON.stringify({
            workspaces: [
              {
                id: "workspace-admin",
                workspace_key: "admin",
                display_name: "Stale admin workspace",
              },
            ],
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );
      await Promise.resolve();
    });

    // The superseded response is ignored, so no workspace ever resolves and the
    // trigger keeps its not-loaded label. It used to read "All workspaces";
    // there is no such scope now.
    expect(screen.getByRole("button", { name: "Workspace" })).toHaveTextContent(
      "Workspace",
    );
    fireEvent.click(screen.getByRole("button", { name: "Workspace" }));
    expect(screen.queryByText("Stale admin workspace")).not.toBeInTheDocument();
  });

  it.each(["admin", "operator", "viewer"])("renders authorized module links for %s", async (role) => {
    mockAuthenticatedSession({
      switchAccount: vi.fn(async () => undefined),
      sessionOverrides: {
        roles: [role],
        user: { id: "7", account_id: "acct-primary", roles: [role], permissions: permissionsForRoles([role]) },
        shell_navigation: {
          system: [
            { page_key: "module_fixture", path: "/modules/fixture", nav_label: "Module Fixture" },
          ],
          private_tools: [
            {
              page_key: "private_fixture",
              path: "/private/fixture",
              nav_label: "private_fixture",
              nav_icon: "extension",
            },
          ],
        },
      },
    });

    await renderShell();

    const sidebar = screen.getByTestId("app-shell-sidebar");
    expect(sidebar).toHaveTextContent("Private Tools");
    expect(screen.getByRole("link", { name: "Private Fixture" })).toHaveAttribute(
      "href",
      "/private/fixture",
    );
    expect(screen.getByRole("link", { name: "Module Fixture" })).toHaveAttribute("href", "/modules/fixture");
    if (role !== "admin") {
      expect(screen.queryByRole("link", { name: "Monitoring" })).not.toBeInTheDocument();
    }
  });

  it("does not render locale switching options in the user menu", async () => {
    mockAuthenticatedSession({
      switchAccount: vi.fn(async () => undefined),
    });

    await renderShell();
    fireEvent.click(screen.getByRole("button", { name: "Account menu" }));

    expect(screen.queryByText("Language")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Русский/i })).not.toBeInTheDocument();
  });

  it("includes MCP in the registry navigation", async () => {
    mockAuthenticatedSession({
      switchAccount: vi.fn(async () => undefined),
    });

    await renderShell();

    expect(screen.getAllByText("MCP").length).toBeGreaterThan(0);
  });

  it("toggles root theme attributes when theme switch is clicked", async () => {
    mockAuthenticatedSession({
      switchAccount: vi.fn(async () => undefined),
    });

    await renderShell();

    const root = document.documentElement;
    expect(root).toHaveAttribute("data-theme", "dark");
    expect(root).toHaveClass("dark");

    fireEvent.click(screen.getByRole("button", { name: "Account menu" }));
    fireEvent.click(screen.getByRole("menuitemradio", { name: "Light theme" }));

    await waitFor(() => {
      expect(root).toHaveAttribute("data-theme", "light");
      expect(root).not.toHaveClass("dark");
    });
    expect(localStorage.getItem("platform.ui_theme")).toBe("light");
    expect(localStorage.getItem("platform-theme")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Account menu" }));
    fireEvent.click(screen.getByRole("menuitemradio", { name: "Dark theme" }));

    await waitFor(() => expect(root).toHaveAttribute("data-theme", "dark"));
    expect(root).toHaveClass("dark");
    expect(localStorage.getItem("platform.ui_theme")).toBe("dark");
    expect(localStorage.getItem("platform-theme")).toBeNull();
  });

  it("ignores an old-only preference and uses the dark default", async () => {
    mockAuthenticatedSession({
      switchAccount: vi.fn(async () => undefined),
    });
    localStorage.setItem("platform-theme", "light");

    await renderShell();

    await waitFor(() => expect(document.documentElement).toHaveAttribute("data-theme", "dark"));
    expect(document.documentElement).toHaveClass("dark");
    expect(document.documentElement).not.toHaveClass("platform-light");
    expect(localStorage.getItem("platform.ui_theme")).toBe("dark");
    expect(localStorage.getItem("platform-theme")).toBe("light");
  });

  it("restores the current light preference", async () => {
    mockAuthenticatedSession({ switchAccount: vi.fn(async () => undefined) });
    localStorage.setItem("platform.ui_theme", "light");

    await renderShell();

    expect(document.documentElement).toHaveAttribute("data-theme", "light");
    expect(document.documentElement).toHaveAttribute("data-platform-theme", "light");
    expect(document.documentElement).toHaveClass("platform-light");
    expect(document.documentElement).toHaveStyle({ colorScheme: "light" });
    expect(localStorage.getItem("platform-theme")).toBeNull();
  });

  it("synchronizes shell theme when root data-theme is changed externally", async () => {
    mockAuthenticatedSession({
      switchAccount: vi.fn(async () => undefined),
    });

    await renderShell();

    const root = document.documentElement;
    expect(root).toHaveAttribute("data-theme", "dark");

    root.setAttribute("data-theme", "light");

    await waitFor(() => {
      expect(root).toHaveClass("platform-light");
      expect(root).not.toHaveClass("dark");
    });
  });


  it("refreshes approval jobs from the global realtime stream", async () => {
    mockAuthenticatedSession({
      switchAccount: vi.fn(async () => undefined),
    });
    FakeEventSource.instances = [];
    vi.stubGlobal("EventSource", FakeEventSource as unknown as typeof EventSource);
    let approvalJobs: unknown[] = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = stringFromUnknownValue(input);
      if (url.startsWith("/api/jobs/awaiting-approval")) {
        return new Response(JSON.stringify({ jobs: approvalJobs }), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }
      return new Response(JSON.stringify({ groups: [] }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock as unknown as typeof fetch);

    await renderShell();

    await waitFor(() => {
      expect(fetchMock.mock.calls.some(([input]) => stringFromUnknownValue(input) === "/api/jobs/awaiting-approval")).toBe(
        true,
      );
    });
    expect(FakeEventSource.instances).toHaveLength(0);

    fireEvent.click(screen.getByTestId("approval-bell"));

    await waitFor(() => {
      expect(FakeEventSource.instances[0]?.url).toBe("/api/events/stream");
    });
    const callsAfterInitialLoad = fetchMock.mock.calls.filter(([input]) =>
      stringFromUnknownValue(input).startsWith("/api/jobs/awaiting-approval"),
    ).length;

    act(() => {
      FakeEventSource.instances[0]?.emit({
        id: 9000,
        job_id: 228,
        event_type: "runtime.message",
        status: "completed",
        message: "Log captured",
      });
    });

    await new Promise((resolve) => {
      setTimeout(resolve, 220);
    });
    expect(
      fetchMock.mock.calls.filter(([input]) => stringFromUnknownValue(input).startsWith("/api/jobs/awaiting-approval")),
    ).toHaveLength(callsAfterInitialLoad);

    approvalJobs = [
      {
        id: 228,
        project_name: "Demo",
        selected_workflow: "weekly_report",
        status: "awaiting_approval",
        task_summary: "Review generated plan",
        can_decide: true,
      },
    ];
    act(() => {
      FakeEventSource.instances[0]?.emit({
        id: 9001,
        job_id: 228,
        event_type: "job.status.changed",
        status: "awaiting_approval",
      });
    });

    await waitFor(() => {
      expect(screen.getByTestId("approval-badge")).toHaveTextContent("1");
    });

    const approvalLink = await screen.findByTestId("approval-job-link");
    expect(screen.getByText(/Weekly Report · Waiting for approval/)).toBeInTheDocument();
    fireEvent.click(approvalLink);
    expect(screen.queryByRole("dialog", { name: "Approvals" })).not.toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "Breadcrumb" })).toHaveTextContent(
      "Job details",
    );
  });

  it("combines approvals and authorized feeds, rejects unsafe links, and opens a valid notice in the shell", async () => {
    const feedPath = "/api/modules/notice-fixture/inbox";
    const failingFeed = "/api/modules/unavailable/inbox";
    const source = { page_key: "fixture", title: "Fixture", path: "/settings/fixture", notification_feed_path: feedPath };
    mockAuthenticatedSession({
      switchAccount: vi.fn(async () => undefined),
      sessionOverrides: { settings_pages: [
        source,
        { ...source, page_key: "duplicate" },
        { ...source, page_key: "unavailable", notification_feed_path: failingFeed },
      ] },
    });
    const fallbackFetch = globalThis.fetch;
    const href = "/settings/users?search=sam%2Bwork%40example.com&status=inactive&focus_user=u1";
    const unsafe = [
      "//example.com", "javascript:alert(1)", "/%2fexample.com", "/%252fexample.com",
      "/settings/../users", "/settings/%2e%2e/users", "/api/private", "/API",
      "/settings//users", "/settings%5cusers", "/settings/users?search=%0A",
      "/settings/users?search=%", "https://example.com",
    ];
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = stringFromUnknownValue(input);
      if (url === failingFeed) return Response.json({}, { status: 503 });
      if (url === feedPath) return Response.json({ items: [
        { id: "valid", title: "<b>Review a person</b>", description: "A module notice", href },
        { id: "valid", title: "Duplicate", href },
        ...unsafe.map((url, index) => ({ id: `bad-${index}`, title: "Unsafe link", href: url })),
      ], total: 30 });
      if (url === "/api/jobs/awaiting-approval") return Response.json({
        jobs: [{ id: 1, task_summary: "Workflow approval", can_decide: true }],
      });
      return fallbackFetch(input, init);
    });
    vi.stubGlobal("fetch", fetchMock);
    await renderShell();
    await waitFor(() => expect(screen.getByTestId("approval-badge")).toHaveTextContent("2"));
    fireEvent.click(screen.getByRole("button", { name: /Open notifications/ }));
    const dropdown = screen.getByRole("dialog", { name: "Notifications" });
    expect(within(dropdown).getByRole("button", { name: /Workflow approval/ })).toBeVisible();
    expect(within(dropdown).queryByText("Unsafe link")).not.toBeInTheDocument();
    expect(within(dropdown).queryByText("Duplicate")).not.toBeInTheDocument();
    expect(within(dropdown).queryByText("No approvals are waiting.")).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.filter(([url]) => url === feedPath)).toHaveLength(1);
    const link = within(dropdown).getByRole("link", { name: /<b>Review a person<\/b>/ });
    expect(link).toHaveAttribute("href", href);
    fireEvent.click(link);
    expect(dropdown).not.toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "Breadcrumb" })).toHaveTextContent("Users");
  });

  it("uses a truncated feed's total and links to its authorized directory view", async () => {
    const path = "/api/modules/notice-fixture/inbox";
    mockAuthenticatedSession({
      switchAccount: vi.fn(async () => undefined),
      sessionOverrides: { settings_pages: [
        { page_key: "fixture_directory", title: "Fixture", path: "/settings/fixture", notification_feed_path: path, user_directory_filter_label: "Needs review" },
      ] },
    });
    const fallbackFetch = globalThis.fetch;
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (input !== path) return fallbackFetch(input, init);
      return Response.json({ items: [{ id: "one", title: "First notice", href: "/settings" }], total: 51 });
    });
    vi.stubGlobal("fetch", fetchMock);
    await renderShell();

    await waitFor(() => expect(screen.getByTestId("approval-badge")).toHaveTextContent(/^51$/));
    const request = fetchMock.mock.calls.find(([input]) => input === path);
    expect(new Headers(request?.[1]?.headers).get("x-fs-expected-account")).toBe("acct-primary");
    fireEvent.click(screen.getByRole("button", { name: /Open notifications/ }));
    const more = screen.getByRole("link", { name: /View all/ });
    expect(more).toHaveAttribute("href", "/settings/users?user_view=fixture_directory");
    fireEvent.click(more);
    expect(screen.queryByRole("dialog", { name: "Notifications" })).not.toBeInTheDocument();
  });

  it("shows the person's own notifications, marks one read on open and marks all read", async () => {
    mockAuthenticatedSession({ switchAccount: vi.fn(async () => undefined) });
    const fallbackFetch = globalThis.fetch;
    let unread = [
      { id: "n1", kind: "extension_install_request_approved", title: "CRM sync is now available in your company.", body: "", link: "/extensions/acme.crm-sync", created_at: new Date(Date.now() - 5 * 60_000).toISOString(), read_at: null },
      { id: "n2", kind: "extension_install_request_declined", title: "Your request for Mailer was declined.", body: "Reason: Not this year", link: "//example.com", created_at: new Date().toISOString(), read_at: null },
    ];
    const posted: string[] = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = stringFromUnknownValue(input);
      if (url.startsWith("/api/notifications/mine")) {
        return Response.json({ items: unread, unread_count: unread.length });
      }
      if (url === "/api/notifications/n1/read" && init?.method === "POST") {
        posted.push(url);
        unread = unread.filter(({ id }) => id !== "n1");
        return Response.json({ id: "n1", read_at: new Date().toISOString() });
      }
      if (url === "/api/notifications/read-all" && init?.method === "POST") {
        posted.push(url);
        unread = [];
        return Response.json({ updated: 1 });
      }
      return fallbackFetch(input, init);
    });
    vi.stubGlobal("fetch", fetchMock);
    await renderShell();

    await waitFor(() => expect(screen.getByTestId("approval-badge")).toHaveTextContent(/^2$/));
    const request = fetchMock.mock.calls.find(([input]) => stringFromUnknownValue(input).startsWith("/api/notifications/mine"));
    expect(stringFromUnknownValue(request?.[0])).toBe("/api/notifications/mine?unread_only=true&limit=20");
    expect(new Headers(request?.[1]?.headers).get("x-fs-expected-account")).toBe("acct-primary");
    fireEvent.click(screen.getByRole("button", { name: /Open notifications/ }));
    const dropdown = screen.getByRole("dialog", { name: "Notifications" });
    expect(within(dropdown).getAllByTestId("personal-notification")).toHaveLength(2);
    // An unsafe link is dropped: the notification still shows, as a button.
    const declined = within(dropdown).getByRole("button", { name: /Your request for Mailer was declined\./ });
    expect(within(declined).getByText("Reason: Not this year")).toBeVisible();
    const link = within(dropdown).getByRole("link", { name: /CRM sync is now available in your company\./ });
    expect(link).toHaveAttribute("href", "/extensions/acme.crm-sync");
    expect(within(link).getByText(/5 minutes ago/)).toBeVisible();

    fireEvent.click(link);
    expect(screen.queryByRole("dialog", { name: "Notifications" })).not.toBeInTheDocument();
    await waitFor(() => expect(posted).toEqual(["/api/notifications/n1/read"]));
    await waitFor(() => expect(screen.getByTestId("approval-badge")).toHaveTextContent(/^1$/));

    fireEvent.click(screen.getByRole("button", { name: /Open notifications/ }));
    fireEvent.click(screen.getByRole("button", { name: "Mark all as read" }));
    await waitFor(() => expect(posted).toEqual(["/api/notifications/n1/read", "/api/notifications/read-all"]));
    await waitFor(() => expect(screen.queryByTestId("approval-badge")).not.toBeInTheDocument());
  });

  it("never shows a notice response from the previous account", async () => {
    const path = "/api/modules/notice-fixture/inbox";
    const sessionOverrides = { settings_pages: [
      { page_key: "fixture", title: "Fixture", path: "/settings/fixture", notification_feed_path: path },
    ] };
    mockAuthenticatedSession({ switchAccount: vi.fn(async () => undefined), sessionOverrides });
    const previous = createDeferred<Response>();
    const next = createDeferred<Response>();
    const fallbackFetch = globalThis.fetch;
    let requests = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (input !== path) return fallbackFetch(input, init);
      requests += 1;
      if (requests === 1) return previous.promise;
      if (requests === 2) return next.promise;
      return Response.json({}, { status: 403 });
    }));
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const shell = () => createElement(QueryClientProvider, { client: queryClient },
      createElement(MemoryRouter, null, createElement(AppShell, null, "content")));
    const { rerender } = render(shell());
    await waitFor(() => expect(requests).toBe(1));
    fireEvent.click(screen.getByRole("button", { name: /Open notifications/ }));

    const auth = mockedUseAuth();
    const session = auth.session;
    if (!session?.user) throw new Error("Expected a signed-in fixture");
    mockedUseAuth.mockReturnValue({
      ...auth,
      session: { ...session, user: { ...session.user, account_id: "acct-ops" } },
    });
    rerender(shell());
    await waitFor(() => expect(requests).toBe(2));

    await act(async () => {
      previous.resolve(Response.json({ items: [{ id: "old", title: "Previous account notice", href: "/settings" }], total: 1 }));
      await previous.promise;
    });
    expect(screen.queryByText("Previous account notice")).not.toBeInTheDocument();
    expect(screen.queryByTestId("approval-badge")).not.toBeInTheDocument();
    await act(async () => {
      next.resolve(Response.json({ items: [{ id: "new", title: "Current account notice", href: "/settings" }], total: 1 }));
      await next.promise;
    });
    await waitFor(() => expect(screen.getByTestId("approval-badge")).toHaveTextContent("1"));
    if (!screen.queryByRole("dialog", { name: "Notifications" })) {
      fireEvent.click(screen.getByRole("button", { name: /Open notifications/ }));
    }
    expect(screen.getByRole("link", { name: "Current account notice" })).toBeVisible();
    await act(async () => {
      await queryClient.invalidateQueries({ queryKey: ["shell", "module-notices"] });
    });
    await waitFor(() => {
      expect(screen.queryByRole("link", { name: "Current account notice" })).not.toBeInTheDocument();
      expect(screen.queryByTestId("approval-badge")).not.toBeInTheDocument();
    });
  });

  it("shows only actionable assigned and unassigned decisions in the personal inbox", async () => {
    mockAuthenticatedSession({ switchAccount: vi.fn(async () => undefined) });
    const fallbackFetch = globalThis.fetch;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (stringFromUnknownValue(input) !== "/api/jobs/awaiting-approval") return fallbackFetch(input, init);
      return Response.json({ jobs: [
        { id: 1, task_summary: "Assigned to me", can_decide: true, approvers: [{ display_name: "Owner" }] },
        { id: 2, task_summary: "Assigned to another person", can_decide: false, approvers: [{ display_name: "Reviewer" }] },
        { id: 3, task_summary: "Unassigned and eligible", can_decide: true, approvers: [] },
        { id: 4, task_summary: "Unassigned and ineligible", can_decide: false, approvers: [] },
        { id: 5, task_summary: "Decision eligibility unavailable" },
      ] });
    }));
    await renderShell();
    await waitFor(() => expect(screen.getByTestId("approval-badge")).toHaveTextContent("2"));
    fireEvent.click(screen.getByRole("button", { name: /Open approvals/ }));
    const inbox = within(screen.getByRole("dialog", { name: "Approvals" }));
    expect(inbox.getAllByTestId("approval-job-link")).toHaveLength(2);
    expect(inbox.getByRole("button", { name: /Assigned to me/ })).toBeVisible();
    expect(inbox.getByRole("button", { name: /Unassigned and eligible/ })).toBeVisible();
  });

  it("normalizes a stale stored workspace selection to the only active workspace", async () => {
    mockAuthenticatedSession({
      switchAccount: vi.fn(async () => undefined),
    });
    globalThis.localStorage.setItem("platform:selected-workspace-id", "workspace-deleted");
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = stringFromUnknownValue(input);
      if (url.startsWith("/api/workspaces")) {
        return new Response(
          JSON.stringify({
            workspaces: [
              {
                id: "workspace-test",
                workspace_key: "test",
                display_name: "Test",
              },
            ],
          }),
          {
            status: 200,
            headers: { "content-type": "application/json" },
          },
        );
      }
      if (url.startsWith("/api/jobs/awaiting-approval")) {
        return new Response(JSON.stringify({ jobs: [] }), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }
      return new Response(JSON.stringify({ groups: [] }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock as unknown as typeof fetch);

    await renderShell();

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Workspace" })).toHaveTextContent(
        "Test",
      );
    });
    expect(globalThis.localStorage.getItem("platform:selected-workspace-id")).toBe("workspace-test");
  });
});

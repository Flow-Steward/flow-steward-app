import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";

import { AuthContext, type AuthContextValue } from "@/lib/auth/context";
import { RequireAdmin, RequireAuth, RequireCapability, RequireSection, RequireSettingsPage } from "@/lib/auth/guards";
import { I18nContext, fallbackContext } from "@/lib/i18n/context";
import { permissionsForRoles } from "@/test/role-permissions";

function authValue(role: "admin" | "operator" | "viewer"): AuthContextValue {
  return {
    error: null,
    isAuthenticated: true,
    logout: vi.fn(async () => undefined),
    refresh: vi.fn(async () => undefined),
    switchAccount: vi.fn(async () => undefined),
    session: {
      authenticated: true,
      roles: [role],
      user: { roles: [role], permissions: permissionsForRoles([role]) },
    } as AuthContextValue["session"],
    status: "authenticated",
  };
}

describe("RequireCapability", () => {
  it("localizes denied access without rendering privileged content", () => {
    const messages: Record<string, string> = { "react.auth.access_denied": "Prieiga uždrausta" };
    render(
      <I18nContext.Provider value={{ ...fallbackContext, locale: "lt", t: (key, fallback = "") => messages[key] || fallback || key }}>
        <AuthContext.Provider value={authValue("viewer")}>
          <MemoryRouter>
            <RequireCapability capability="administer_platform"><div>Sensitive inventory fetched</div></RequireCapability>
          </MemoryRouter>
        </AuthContext.Provider>
      </I18nContext.Provider>,
    );
    expect(screen.getByRole("heading", { name: "Prieiga uždrausta" })).toBeInTheDocument();
    expect(screen.queryByText("Sensitive inventory fetched")).not.toBeInTheDocument();
  });
  it("denies a viewer before the privileged route element renders", () => {
    render(
      <AuthContext.Provider value={authValue("viewer")}>
        <MemoryRouter>
          <RequireCapability capability="administer_platform">
            <div>Sensitive inventory fetched</div>
          </RequireCapability>
        </MemoryRouter>
      </AuthContext.Provider>,
    );

    expect(screen.getByRole("heading", { name: "Access denied" })).toBeInTheDocument();
    expect(screen.queryByText("Sensitive inventory fetched")).not.toBeInTheDocument();
  });

  // ADR 0066 amendment (ADR 0075): the registry is configuration, the admin's.
  // Operators and viewers work in their sections instead.
  it.each([
    ["admin", true],
    ["operator", false],
    ["viewer", false],
  ] as const)("renders registry read surfaces for %s: %s", (role, allowed) => {
    render(
      <AuthContext.Provider value={authValue(role)}>
        <MemoryRouter>
          <RequireCapability capability="read_registry">
            <div>Registry inventory</div>
          </RequireCapability>
        </MemoryRouter>
      </AuthContext.Provider>,
    );

    if (allowed) {
      expect(screen.getByText("Registry inventory")).toBeInTheDocument();
    } else {
      expect(screen.getByRole("heading", { name: "Access denied" })).toBeInTheDocument();
      expect(screen.queryByText("Registry inventory")).not.toBeInTheDocument();
    }
  });
});

describe("RequireSection", () => {
  // ADR 0076 §8c "company sections": the key held in any place opens only its section.
  it.each([
    ["admin", [], "agents", true],
    ["viewer", ["agents.manage"], "agents", true],
    ["viewer", ["agents.manage"], "tools", false],
    ["viewer", ["workflows.manage"], "extensions", false],
    ["operator", ["extensions.request"], "extensions", true],
  ] as const)("for %s with %j opens %s: %s", (role, placeOnly, section, allowed) => {
    const value = authValue(role);
    value.session!.user!.place_only_permissions = [...placeOnly];
    render(
      <AuthContext.Provider value={value}>
        <MemoryRouter>
          <RequireSection section={section}><div>Section</div></RequireSection>
        </MemoryRouter>
      </AuthContext.Provider>,
    );
    expect(Boolean(screen.queryByText("Section"))).toBe(allowed);
  });
});

describe("RequireAuth", () => {
  it("discards the form when the confirmed company changes", () => {
    const sessionFor = (accountId: string) => {
      const auth = authValue("admin");
      return {
        ...auth,
        session: auth.session && {
          ...auth.session,
          user: auth.session.user && { ...auth.session.user, account_id: accountId },
        },
      };
    };

    function guardedForm(accountId: string) {
      return (
        <AuthContext.Provider value={sessionFor(accountId)}>
          <MemoryRouter>
            <RequireAuth><input aria-label="Project name" defaultValue="" /></RequireAuth>
          </MemoryRouter>
        </AuthContext.Provider>
      );
    }

    const { rerender } = render(guardedForm("acct-a"));
    fireEvent.change(screen.getByRole("textbox", { name: "Project name" }), { target: { value: "Company A draft" } });
    expect(screen.getByRole("textbox", { name: "Project name" })).toHaveValue("Company A draft");

    rerender(guardedForm("acct-b"));

    expect(screen.getByRole("textbox", { name: "Project name" })).toHaveValue("");
  });
});

describe("RequireAdmin", () => {
  it.each([
    ["admin", true],
    ["operator", false],
    ["viewer", false],
  ] as const)("opens the workflow builder for %s only according to its role", (role, allowed) => {
    render(
      <AuthContext.Provider value={authValue(role)}>
        <MemoryRouter initialEntries={["/registry/workflows/example/builder"]}>
          <Routes>
            <Route path="/registry/workflows/example/builder" element={
              <RequireAdmin><h1>Workflow builder</h1></RequireAdmin>
            } />
            <Route path="/registry/workflows/example" element={<h1>Workflow overview</h1>} />
          </Routes>
        </MemoryRouter>
      </AuthContext.Provider>,
    );

    expect(screen.getByRole("heading", { name: allowed ? "Workflow builder" : "Workflow overview" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: allowed ? "Workflow overview" : "Workflow builder" })).not.toBeInTheDocument();
  });
});

describe("RequireSettingsPage", () => {
  it.each([
    ["admin", "core", true],
    ["operator", "core", false],
    ["viewer", "core", false],
    ["operator", "listed", true],
    ["viewer", "listed", true],
    ["operator", "missing", false],
    ["viewer", "missing", false],
  ] as const)("resolves the %s role against the %s settings entry", (role, entry, allowed) => {
    const auth = authValue(role);
    const settingsPages = entry === "missing" ? [] : [{
      page_key: "example",
      title: "Example",
      path: "/settings/example",
      core_page: entry === "core",
      required_permission: "viewer",
    }];

    render(
      <AuthContext.Provider value={{ ...auth, session: auth.session && { ...auth.session, settings_pages: settingsPages } }}>
        <MemoryRouter initialEntries={["/settings/example"]}>
          <RequireSettingsPage><h1>Example settings</h1></RequireSettingsPage>
        </MemoryRouter>
      </AuthContext.Provider>,
    );

    expect(screen.getByRole("heading", { name: allowed ? "Example settings" : "Access denied" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: allowed ? "Access denied" : "Example settings" })).not.toBeInTheDocument();
  });
});

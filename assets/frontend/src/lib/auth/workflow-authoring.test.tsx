import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";

import { AuthContext, type AuthContextValue } from "@/lib/auth/context";
import { RequireWorkflowRegistry } from "@/lib/auth/guards";
import { sessionBuildsWorkflowsInPlaces, sessionWorkflowManageProjectIds } from "@/lib/auth/workflow-authoring";
import { permissionsForRoles } from "@/test/role-permissions";

type User = NonNullable<NonNullable<AuthContextValue["session"]>["user"]>;

const FINANCE = "11111111-1111-4111-8111-111111111111";
const SALES = "22222222-2222-4222-8222-222222222222";

function session(role: "admin" | "operator" | "viewer", user: Partial<User> = {}) {
  return { user: { roles: [role], permissions: permissionsForRoles([role]), ...user } } as Pick<NonNullable<AuthContextValue["session"]>, "user">;
}

const placeAuthor = {
  project_permissions: {
    [FINANCE]: ["projects.read", "workflows.read", "workflows.manage"],
    [SALES]: ["projects.read", "workflows.read"],
  },
  place_only_permissions: ["workflows.manage"],
} satisfies Partial<User>;

describe("workflow authoring through a role of a place (ADR 0076 §8c)", () => {
  it.each(["operator", "viewer"] as const)("lists the projects where a %s builds workflows", (role) => {
    expect(sessionWorkflowManageProjectIds(session(role, placeAuthor))).toEqual([FINANCE]);
    expect(sessionBuildsWorkflowsInPlaces(session(role, placeAuthor))).toBe(true);
  });

  it("needs workflows.manage held only through a place, and a project that holds it", () => {
    expect(sessionBuildsWorkflowsInPlaces(session("viewer", { ...placeAuthor, place_only_permissions: [] }))).toBe(false);
    expect(sessionBuildsWorkflowsInPlaces(session("viewer", {
      ...placeAuthor,
      project_permissions: { [SALES]: ["projects.read"] },
    }))).toBe(false);
  });

  it("leaves a person without a limit and an administrator to their own role", () => {
    expect(sessionWorkflowManageProjectIds(session("operator"))).toEqual([]);
    expect(sessionBuildsWorkflowsInPlaces(session("operator"))).toBe(false);
    expect(sessionBuildsWorkflowsInPlaces(session("admin", placeAuthor))).toBe(false);
  });
});

function renderGate(value: Pick<NonNullable<AuthContextValue["session"]>, "user">) {
  const auth: AuthContextValue = {
    error: null,
    isAuthenticated: true,
    logout: vi.fn(async () => undefined),
    refresh: vi.fn(async () => undefined),
    switchAccount: vi.fn(async () => undefined),
    session: { authenticated: true, roles: value.user?.roles ?? [], ...value } as AuthContextValue["session"],
    status: "authenticated",
  };
  render(
    <AuthContext.Provider value={auth}>
      <MemoryRouter>
        <RequireWorkflowRegistry><div>Workflows page</div></RequireWorkflowRegistry>
      </MemoryRouter>
    </AuthContext.Provider>,
  );
}

describe("RequireWorkflowRegistry", () => {
  it.each([
    ["an administrator", session("admin"), true],
    ["a viewer who builds the workflows of a place", session("viewer", placeAuthor), true],
    ["an operator who builds the workflows of a place", session("operator", placeAuthor), true],
    ["an operator", session("operator"), false],
    ["a viewer", session("viewer"), false],
  ])("opens the Workflows registry page for %s: %s", (_label, value, allowed) => {
    renderGate(value);
    if (allowed) {
      expect(screen.getByText("Workflows page")).toBeInTheDocument();
    } else {
      expect(screen.getByRole("heading", { name: "Access denied" })).toBeInTheDocument();
      expect(screen.queryByText("Workflows page")).not.toBeInTheDocument();
    }
  });
});

describe("workflow authoring follows the selected workspace (ADR 0076 §8c)", () => {
  const WS_A = "aaaaaaaa-0000-4000-8000-00000000000a";
  const WS_B = "bbbbbbbb-0000-4000-8000-00000000000b";
  const located = { ...placeAuthor, project_workspace_ids: { [FINANCE]: WS_A, [SALES]: WS_B } } satisfies Partial<User>;

  it("counts only the projects of the selected workspace", () => {
    expect(sessionWorkflowManageProjectIds(session("viewer", located), WS_A)).toEqual([FINANCE]);
    expect(sessionBuildsWorkflowsInPlaces(session("viewer", located), WS_A)).toBe(true);
    expect(sessionWorkflowManageProjectIds(session("viewer", located), WS_B)).toEqual([]);
    expect(sessionBuildsWorkflowsInPlaces(session("viewer", located), WS_B)).toBe(false);
  });

  it("keeps every project without a selected workspace or without the server's map", () => {
    expect(sessionWorkflowManageProjectIds(session("viewer", located), "")).toEqual([FINANCE]);
    expect(sessionWorkflowManageProjectIds(session("viewer", placeAuthor), WS_B)).toEqual([FINANCE]);
  });

  it("closes and reopens the Workflows registry page when the workspace switches, without a reload", async () => {
    const { persistWorkspaceSelection } = await import("@/lib/utils/workspace-selection");
    const { act } = await import("@testing-library/react");
    persistWorkspaceSelection(WS_A);
    renderGate(session("viewer", located));
    expect(screen.getByText("Workflows page")).toBeInTheDocument();
    act(() => {
      persistWorkspaceSelection(WS_B);
    });
    expect(screen.queryByText("Workflows page")).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Access denied" })).toBeInTheDocument();
    act(() => {
      persistWorkspaceSelection(WS_A);
    });
    expect(screen.getByText("Workflows page")).toBeInTheDocument();
    persistWorkspaceSelection("");
  });
});

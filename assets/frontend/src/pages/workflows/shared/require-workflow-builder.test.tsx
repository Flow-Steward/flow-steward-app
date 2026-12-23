import { render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes, useLocation } from "react-router";

import { AuthContext, type AuthContextValue } from "@/lib/auth/context";
import { useIsAdmin } from "@/lib/auth/use-is-admin";
import { fetchWorkflows } from "@/pages/workflows/shared/api";
import { RequireWorkflowBuilder } from "@/pages/workflows/shared/require-workflow-builder";
import { permissionsForRoles } from "@/test/role-permissions";

vi.mock("@/lib/auth/use-is-admin", () => ({ useIsAdmin: vi.fn(), useCanReadWorkflowRegistry: vi.fn() }));
vi.mock("@/pages/workflows/shared/api", () => ({ fetchWorkflows: vi.fn() }));

const FINANCE = "11111111-1111-4111-8111-111111111111";

function auth(role: "admin" | "operator" | "viewer", placeAuthor: boolean): AuthContextValue {
  return {
    error: null,
    isAuthenticated: true,
    logout: vi.fn(async () => undefined),
    refresh: vi.fn(async () => undefined),
    switchAccount: vi.fn(async () => undefined),
    status: "authenticated",
    session: {
      authenticated: true,
      roles: [role],
      user: {
        id: "7",
        account_id: "acct-primary",
        roles: [role],
        permissions: permissionsForRoles([role]),
        ...(placeAuthor ? {
          project_permissions: { [FINANCE]: ["projects.read", "workflows.read", "workflows.manage"] },
          place_only_permissions: ["workflows.manage"],
        } : {}),
      },
    } as AuthContextValue["session"],
  };
}

function Location() {
  const location = useLocation();
  return <output data-testid="location">{location.pathname}</output>;
}

function renderBuilder(value: AuthContextValue, workflowId: string) {
  render(
    <AuthContext.Provider value={value}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={[`/registry/workflows/${workflowId}/builder`]}>
          <Routes>
            <Route
              element={<RequireWorkflowBuilder><div>Builder canvas</div></RequireWorkflowBuilder>}
              path="/registry/workflows/:workflowId/builder"
            />
            <Route element={<Location />} path="*" />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    </AuthContext.Provider>,
  );
}

beforeEach(() => {
  vi.mocked(fetchWorkflows).mockResolvedValue([
    { workflow_id: "finance_intake", can_manage: true },
    { workflow_id: "sales_report", can_manage: false },
  ]);
});

afterEach(() => {
  vi.clearAllMocks();
});

it("opens the builder for an administrator as before, without asking which workflows", async () => {
  vi.mocked(useIsAdmin).mockReturnValue(true);
  renderBuilder(auth("admin", false), "sales_report");

  await waitFor(() => expect(screen.getByText("Builder canvas")).toBeInTheDocument());
  expect(fetchWorkflows).not.toHaveBeenCalled();
});

it("opens the builder for a role of a place only on a workflow it may change", async () => {
  vi.mocked(useIsAdmin).mockReturnValue(false);
  renderBuilder(auth("viewer", true), "finance_intake");

  await waitFor(() => expect(screen.getByText("Builder canvas")).toBeInTheDocument());
});

it("sends a role of a place from any other workflow's builder to its page", async () => {
  vi.mocked(useIsAdmin).mockReturnValue(false);
  renderBuilder(auth("viewer", true), "sales_report");

  await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent("/registry/workflows/sales_report"));
  expect(screen.queryByText("Builder canvas")).not.toBeInTheDocument();
});

it("sends a person without a place role from the builder, as before", async () => {
  vi.mocked(useIsAdmin).mockReturnValue(false);
  renderBuilder(auth("operator", false), "finance_intake");

  await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent("/registry/workflows/finance_intake"));
  expect(fetchWorkflows).not.toHaveBeenCalled();
});

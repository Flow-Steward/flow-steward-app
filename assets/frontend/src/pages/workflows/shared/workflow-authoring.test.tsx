import { renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { PropsWithChildren } from "react";

import { AuthContext, type AuthContextValue } from "@/lib/auth/context";
import { useIsAdmin } from "@/lib/auth/use-is-admin";
import { useSelectedWorkspaceId } from "@/lib/utils/use-selected-workspace-id";
import { fetchWorkflows } from "@/pages/workflows/shared/api";
import { manageableWorkflowsQueryKey, useWorkflowAuthoring } from "@/pages/workflows/shared/workflow-authoring";
import { permissionsForRoles } from "@/test/role-permissions";

vi.mock("@/lib/auth/use-is-admin", () => ({ useIsAdmin: vi.fn(), useCanReadWorkflowRegistry: vi.fn() }));
vi.mock("@/lib/utils/use-selected-workspace-id", () => ({ useSelectedWorkspaceId: vi.fn() }));
vi.mock("@/pages/workflows/shared/api", () => ({ fetchWorkflows: vi.fn() }));

const FINANCE = "11111111-1111-4111-8111-111111111111";

function placeAuthor(accountId: string, keys: string[]): AuthContextValue {
  return {
    error: null,
    isAuthenticated: true,
    logout: vi.fn(async () => undefined),
    refresh: vi.fn(async () => undefined),
    switchAccount: vi.fn(async () => undefined),
    status: "authenticated",
    session: {
      authenticated: true,
      roles: ["viewer"],
      user: {
        id: "7",
        account_id: accountId,
        roles: ["viewer"],
        permissions: permissionsForRoles(["viewer"]),
        project_permissions: { [FINANCE]: keys },
        place_only_permissions: ["workflows.manage"],
      },
    } as unknown as AuthContextValue["session"],
  };
}

function renderAuthoring(initial: AuthContextValue) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  let value = initial;
  function Wrapper({ children }: Readonly<PropsWithChildren>) {
    return (
      <AuthContext.Provider value={value}>
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      </AuthContext.Provider>
    );
  }
  const view = renderHook(() => useWorkflowAuthoring("finance_intake"), { wrapper: Wrapper });
  return {
    ...view,
    signInAs(next: AuthContextValue) {
      value = next;
      view.rerender();
    },
  };
}

beforeEach(() => {
  vi.mocked(useIsAdmin).mockReturnValue(false);
  vi.mocked(useSelectedWorkspaceId).mockReturnValue("ws-a");
});

afterEach(() => {
  vi.clearAllMocks();
});

it("keys the manageable workflows by account, selected workspace and grants", () => {
  expect(manageableWorkflowsQueryKey("acct-1", "ws-a", "k1")).not.toEqual(manageableWorkflowsQueryKey("acct-1", "ws-b", "k1"));
  expect(manageableWorkflowsQueryKey("acct-1", "ws-a", "k1")).not.toEqual(manageableWorkflowsQueryKey("acct-2", "ws-a", "k1"));
  expect(manageableWorkflowsQueryKey("acct-1", "ws-a", "k1")).not.toEqual(manageableWorkflowsQueryKey("acct-1", "ws-a", "k2"));
});

it("does not keep can_manage after the person's grants change", async () => {
  vi.mocked(fetchWorkflows).mockResolvedValueOnce([{ workflow_id: "finance_intake", can_manage: true }]);
  const view = renderAuthoring(placeAuthor("acct-1", ["projects.read", "workflows.manage"]));
  await waitFor(() => expect(view.result.current).toMatchObject({ canAuthor: true, pending: false }));

  // The server took workflows.manage away from the workflow; the session's grants changed.
  vi.mocked(fetchWorkflows).mockResolvedValueOnce([{ workflow_id: "finance_intake", can_manage: false }]);
  view.signInAs(placeAuthor("acct-1", ["projects.read", "workflows.read", "workflows.manage"]));

  await waitFor(() => expect(view.result.current).toMatchObject({ canAuthor: false, pending: false }));
  expect(fetchWorkflows).toHaveBeenCalledTimes(2);
});

it("asks again in another workspace instead of reusing the answer", async () => {
  vi.mocked(fetchWorkflows).mockResolvedValueOnce([{ workflow_id: "finance_intake", can_manage: true }]);
  const view = renderAuthoring(placeAuthor("acct-1", ["projects.read", "workflows.manage"]));
  await waitFor(() => expect(view.result.current.canAuthor).toBe(true));

  vi.mocked(fetchWorkflows).mockResolvedValueOnce([]);
  vi.mocked(useSelectedWorkspaceId).mockReturnValue("ws-b");
  view.rerender();

  await waitFor(() => expect(view.result.current).toMatchObject({ canAuthor: false, pending: false }));
  expect(fetchWorkflows).toHaveBeenCalledTimes(2);
});

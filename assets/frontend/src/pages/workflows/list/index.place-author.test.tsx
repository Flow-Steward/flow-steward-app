/**
 * The Workflows page of a person who builds the workflows of their places through
 * a role of a place (ADR 0076 §8c): the rows the server lists, the builder only on
 * a row it marks can_manage, and Create workflow in one of their projects only.
 */
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router";

import { AuthContext, type AuthContextValue } from "@/lib/auth/context";
import { useCanReadWorkflowRegistry, useIsAdmin } from "@/lib/auth/use-is-admin";
import { fetchJson } from "@/lib/http/client";
import { WorkflowsListPage } from "@/pages/workflows/list";
import { fetchWorkflows } from "@/pages/workflows/shared/api";
import { permissionsForRoles } from "@/test/role-permissions";

vi.mock("@/lib/auth/use-is-admin", () => ({
  useCanReadWorkflowRegistry: vi.fn(),
  useIsAdmin: vi.fn(),
}));
vi.mock("@/pages/workflows/shared/api", () => ({ fetchWorkflows: vi.fn() }));
vi.mock("@/lib/http/client", () => ({ fetchJson: vi.fn() }));
vi.mock("@/pages/workflows/catalog/api", () => ({
  fetchWorkflowCatalogAvailability: vi.fn(async () => ({ configured: false })),
  fetchWorkflowCatalog: vi.fn(),
  fetchInstallationVersion: vi.fn(),
  preflightWorkflowCatalogItem: vi.fn(),
  createWorkflowFromCatalogItem: vi.fn(),
}));

const FINANCE = "11111111-1111-4111-8111-111111111111";
const SALES = "22222222-2222-4222-8222-222222222222";

const mockedFetchJson = vi.mocked(fetchJson);

const ELSEWHERE = "33333333-3333-4333-8333-333333333333";
let extraManageProjects: Record<string, string[]> = {};

function auth(): AuthContextValue {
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
        account_id: "acct-primary",
        roles: ["viewer"],
        permissions: permissionsForRoles(["viewer"]),
        project_permissions: {
          [FINANCE]: ["projects.read", "workflows.read", "workflows.manage"],
          [SALES]: ["projects.read", "workflows.read"],
          ...extraManageProjects,
        },
        place_only_permissions: ["workflows.manage"],
      },
    } as unknown as AuthContextValue["session"],
  };
}

function renderPage() {
  return render(
    <AuthContext.Provider value={auth()}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={["/registry/workflows"]}>
          <Routes>
            <Route element={<WorkflowsListPage />} path="/registry/workflows" />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    </AuthContext.Provider>,
  );
}

beforeEach(() => {
  vi.mocked(useIsAdmin).mockReturnValue(false);
  vi.mocked(useCanReadWorkflowRegistry).mockReturnValue(false);
  vi.mocked(fetchWorkflows).mockResolvedValue([
    { workflow_id: "finance_intake", display_name: "Finance intake", can_manage: true, portability: { workflow_id: "finance_intake", structure_change_allowed: true, clone_allowed: true, full_export_allowed: true } },
    { workflow_id: "sales_report", display_name: "Sales report", can_manage: false, portability: { workflow_id: "sales_report", structure_change_allowed: true, clone_allowed: true, full_export_allowed: true } },
  ]);
  mockedFetchJson.mockImplementation(async (input, init) => {
    const url = new URL(String(input), "http://localhost");
    const method = init?.method || "GET";
    if (method === "GET" && url.pathname === "/api/v2/projects") {
      return {
        projects: [
          { id: FINANCE, name: "Finance", workflow_ids: ["finance_intake"] },
          { id: SALES, name: "Sales", workflow_ids: ["sales_report"] },
        ],
        page: 1,
        per_page: 200,
        total: 2,
        total_pages: 1,
      } as never;
    }
    if (method === "POST" && url.pathname === "/api/workflows") return { workflow_id: "my_flow" } as never;
    throw new Error(`Unexpected fixture request: ${method} ${url.pathname}`);
  });
});

afterEach(() => {
  vi.clearAllMocks();
  extraManageProjects = {};
});

it("lists what the server answers, even for a viewer, and opens the builder only where it may change", async () => {
  renderPage();

  await waitFor(() => expect(screen.getByText("Finance intake")).toBeInTheDocument());
  expect(screen.getByText("Sales report")).toBeInTheDocument();
  expect(fetchWorkflows).toHaveBeenCalled();

  fireEvent.click(screen.getByRole("button", { name: "Actions for finance_intake" }));
  let menu = await screen.findByRole("menu");
  expect(within(menu).getByRole("menuitem", { name: "Builder" })).toBeInTheDocument();
  // Cloning stays the administrator's.
  expect(within(menu).queryByRole("menuitem", { name: "Clone" })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Actions for finance_intake" }));
  await waitFor(() => expect(screen.queryByRole("menu")).not.toBeInTheDocument());

  fireEvent.click(screen.getByRole("button", { name: "Actions for sales_report" }));
  menu = await screen.findByRole("menu");
  expect(within(menu).queryByRole("menuitem", { name: "Builder" })).not.toBeInTheDocument();
  expect(within(menu).queryByRole("menuitem", { name: "View workflow" })).not.toBeInTheDocument();
  expect(within(menu).getByRole("menuitem", { name: "Export YAML" })).toBeInTheDocument();
});

it("creates a workflow in a project of the person's places, without Import YAML", async () => {
  renderPage();
  await waitFor(() => expect(screen.getByText("Finance intake")).toBeInTheDocument());

  expect(screen.queryByRole("button", { name: "Import YAML" })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Create workflow" }));
  const dialog = await screen.findByRole("dialog");
  const project = within(dialog).getByLabelText(/^Project/);
  expect(within(project).getAllByRole("option").map((option) => option.textContent)).toEqual(["Finance"]);

  fireEvent.change(within(dialog).getByLabelText(/^Display name/), { target: { value: "My flow" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Create" }));

  await waitFor(() => {
    const create = mockedFetchJson.mock.calls.find(([input, init]) => String(input) === "/api/workflows" && init?.method === "POST");
    expect(create).toBeDefined();
    expect(JSON.parse(String(create?.[1]?.body))).toMatchObject({ workflow_id: "my_flow", project_id: FINANCE });
  });
});

it("names each project of the picker and leaves out a project of another workspace", async () => {
  // A project of the person's places that the selected workspace's project list does
  // not hold (another workspace): never offered, never shown by its id.
  extraManageProjects = { [ELSEWHERE]: ["projects.read", "workflows.read", "workflows.manage"] };
  renderPage();
  await waitFor(() => expect(screen.getByText("Finance intake")).toBeInTheDocument());

  fireEvent.click(screen.getByRole("button", { name: "Create workflow" }));
  const dialog = await screen.findByRole("dialog");
  const project = within(dialog).getByLabelText(/^Project/);
  const labels = within(project).getAllByRole("option").map((option) => option.textContent);
  expect(labels).toEqual(["Finance"]);
  expect(labels.join(" ")).not.toContain(ELSEWHERE);
  expect(labels.join(" ")).not.toContain(FINANCE);
});

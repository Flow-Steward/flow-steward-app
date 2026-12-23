import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { AuthContext, type AuthContextValue } from "@/lib/auth/context";
import { fetchJson } from "@/lib/http/client";
import { sessionUser } from "@/test/role-permissions";

import { ProjectSecretsPanel } from "./project-secrets-panel";

vi.mock("@/lib/http/client", () => ({ fetchJson: vi.fn() }));
const mockedFetchJson = vi.mocked(fetchJson);

const P1 = "11111111-1111-4111-8111-111111111111";

function placeViewer(keys: string[]): AuthContextValue {
  return {
    session: {
      user: sessionUser("viewer", {
        project_permissions: { [P1]: ["projects.read", "secrets.read", ...keys] },
        place_only_permissions: keys,
      }),
    },
  } as AuthContextValue;
}

function renderPanel(auth: AuthContextValue) {
  return render(
    <AuthContext.Provider value={auth}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <ProjectSecretsPanel projectId={P1} />
      </QueryClientProvider>
    </AuthContext.Provider>,
  );
}

beforeEach(() => {
  mockedFetchJson.mockReset();
  mockedFetchJson.mockImplementation(async (input, init) => {
    const method = init?.method || "GET";
    if (method === "GET") return { secrets: [{ id: "s1", name: "Shop key", description: "", usage_count: 0 }] } as never;
    return { id: "s2", name: "New key", description: "" } as never;
  });
});

it("lists the names of the project's own secrets for secrets.read, with nothing to change", async () => {
  renderPanel(placeViewer([]));

  await waitFor(() => expect(screen.getByText("Shop key")).toBeInTheDocument());
  expect(mockedFetchJson).toHaveBeenCalledWith(`/api/projects/${P1}/secrets`);
  expect(screen.queryByTestId("project-secret-new")).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Replace value" })).not.toBeInTheDocument();
});

it("creates, replaces and deletes the project's secrets with secrets.project.manage", async () => {
  renderPanel(placeViewer(["secrets.project.manage"]));
  await screen.findByText("Shop key");

  fireEvent.click(screen.getByTestId("project-secret-new"));
  const dialog = await screen.findByRole("dialog");
  fireEvent.change(within(dialog).getByRole("textbox", { name: /^Name/ }), { target: { value: "New key" } });
  fireEvent.change(within(dialog).getByLabelText(/^Value/), { target: { value: "s3cret" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Create secret" }));
  await waitFor(() => {
    const create = mockedFetchJson.mock.calls.find(([, init]) => init?.method === "POST");
    expect(String(create?.[0])).toBe(`/api/projects/${P1}/secrets`);
  });

  expect(screen.getByRole("button", { name: "Replace value" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Delete" }));
  fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Delete" }));
  await waitFor(() => expect(mockedFetchJson).toHaveBeenCalledWith(`/api/projects/${P1}/secrets/s1`, { method: "DELETE" }));
});

it("shows nothing without secrets.read in the project", () => {
  renderPanel({ session: { user: sessionUser("viewer", { project_permissions: {} }) } } as AuthContextValue);

  expect(screen.queryByTestId("project-secrets-panel")).not.toBeInTheDocument();
  expect(mockedFetchJson).not.toHaveBeenCalled();
});

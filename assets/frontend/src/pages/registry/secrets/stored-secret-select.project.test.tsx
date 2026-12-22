/**
 * A person limited to places (ADR 0076 §8c) chooses among the project's own secrets
 * and creates one in the project, never in the company's catalogue.
 */
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { AuthContext, type AuthContextValue } from "@/lib/auth/context";
import { fetchJson } from "@/lib/http/client";
import { sessionUser } from "@/test/role-permissions";

import { StoredSecretSelect } from "./stored-secret-select";

vi.mock("@/lib/http/client", () => ({ fetchJson: vi.fn() }));
const mockedFetchJson = vi.mocked(fetchJson);

function renderSelect(auth: AuthContextValue, readOnly = false) {
  const onChange = vi.fn();
  render(
    <AuthContext.Provider value={auth}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <StoredSecretSelect fieldLabel="api_key" onChange={onChange} projectId="p1" readOnly={readOnly} value="" />
      </QueryClientProvider>
    </AuthContext.Provider>,
  );
  return onChange;
}

function placeViewer(keys: string[]): AuthContextValue {
  return {
    session: { user: sessionUser("viewer", { project_permissions: { p1: ["secrets.read", ...keys] }, place_only_permissions: keys }) },
  } as AuthContextValue;
}

beforeEach(() => {
  mockedFetchJson.mockReset();
  mockedFetchJson.mockImplementation(async (input, init) => {
    if ((init?.method || "GET") === "GET") return { secrets: [{ id: "own-1", name: "Project key", description: "" }] } as never;
    return { id: "own-2", name: "api_key", description: "" } as never;
  });
});

it("lists and creates the project's own secrets for a limited person who manages them", async () => {
  const onChange = renderSelect(placeViewer(["secrets.project.manage"]));

  await waitFor(() => expect(mockedFetchJson).toHaveBeenCalledWith("/api/projects/p1/secrets"));
  expect(mockedFetchJson).not.toHaveBeenCalledWith("/api/secrets");
  fireEvent.click(screen.getByRole("button", { name: "New secret for api_key" }));
  const dialog = await screen.findByRole("dialog");
  fireEvent.change(within(dialog).getByLabelText(/^Value/), { target: { value: "s3cret" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Create secret" }));
  await waitFor(() => expect(onChange).toHaveBeenCalledWith("own-2"));
  const create = mockedFetchJson.mock.calls.find(([, init]) => init?.method === "POST");
  expect(create?.[0]).toBe("/api/projects/p1/secrets");
});

it("offers no New secret to a limited person without secrets.project.manage, nor in read-only mode", async () => {
  renderSelect(placeViewer([]));
  await waitFor(() => expect(mockedFetchJson).toHaveBeenCalled());
  expect(screen.queryByRole("button", { name: "New secret for api_key" })).not.toBeInTheDocument();
});

it("keeps the company catalogue for a person without a limit", async () => {
  renderSelect({ session: { user: sessionUser("admin") } } as AuthContextValue);
  await waitFor(() => expect(mockedFetchJson).toHaveBeenCalledWith("/api/secrets"));
  expect(screen.getByRole("button", { name: "New secret for api_key" })).toBeInTheDocument();
});

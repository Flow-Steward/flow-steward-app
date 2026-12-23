import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { AuthContext, type AuthContextValue } from "@/lib/auth/context";
import { fetchJson } from "@/lib/http/client";
import { sessionUser } from "@/test/role-permissions";

import { ProjectNotificationDispatch } from "./dispatch";

vi.mock("@/lib/http/client", () => ({ fetchJson: vi.fn() }));
const mockedFetchJson = vi.mocked(fetchJson);

function placeViewer(keys: string[]): AuthContextValue {
  return {
    session: { user: sessionUser("viewer", { project_permissions: { p1: ["notify.read", ...keys] }, place_only_permissions: keys }) },
  } as AuthContextValue;
}

function renderForm(auth: AuthContextValue) {
  return render(
    <AuthContext.Provider value={auth}>
      <QueryClientProvider client={new QueryClient()}>
        <ProjectNotificationDispatch projectId="p1" />
      </QueryClientProvider>
    </AuthContext.Provider>,
  );
}

it("is not offered without notify.dispatch in the project", () => {
  renderForm(placeViewer([]));
  expect(screen.queryByTestId("project-notification-dispatch")).not.toBeInTheDocument();
});

it("sends an event about one job through the project's routes and says why nothing was sent", async () => {
  mockedFetchJson.mockResolvedValue({ project_id: "p1", notification_deliveries: [], routes_matched: 0, reason: "no_enabled_route", message: "No notification was sent: no route." } as never);
  renderForm(placeViewer(["notify.dispatch"]));

  fireEvent.click(screen.getByTestId("project-notification-dispatch-send"));
  await waitFor(() => expect(screen.getByText("Enter the job the notification is about.")).toBeInTheDocument());
  expect(mockedFetchJson).not.toHaveBeenCalled();

  fireEvent.change(screen.getByRole("textbox", { name: /^Job ID/ }), { target: { value: "job-7" } });
  fireEvent.change(screen.getByRole("textbox", { name: /^Message/ }), { target: { value: "Check the invoice" } });
  fireEvent.click(screen.getByTestId("project-notification-dispatch-send"));

  await waitFor(() => expect(mockedFetchJson).toHaveBeenCalled());
  const [url, init] = mockedFetchJson.mock.calls[0];
  expect(url).toBe("/api/projects/p1/notifications/dispatch");
  expect(JSON.parse(String(init?.body))).toEqual({
    event_type: "manual.notification",
    severity: "info",
    job_id: "job-7",
    payload: { message: "Check the invoice" },
  });
  await waitFor(() => expect(screen.getByText("No notification was sent: no route.")).toBeInTheDocument());
});

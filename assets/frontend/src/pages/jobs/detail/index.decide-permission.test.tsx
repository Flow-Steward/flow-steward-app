/**
 * Deciding an approval on the job page is approvals.decide, apart from jobs.write
 * (ADR 0076 §8c): either may be held without the other.
 */
import { screen, waitFor } from "@testing-library/react";

import {
  jobPayload,
  mockedFetchJobApproval,
  mockedUseAuth,
  primeApi,
  renderPage,
} from "./index.test-helpers";

function signIn(permissions: string[]) {
  mockedUseAuth.mockReturnValue({
    error: null,
    isAuthenticated: true,
    logout: vi.fn(async () => undefined),
    refresh: vi.fn(async () => undefined),
    switchAccount: vi.fn(async () => undefined),
    status: "authenticated",
    session: {
      authenticated: true,
      roles: ["viewer"],
      timezone: "Europe/Vilnius",
      user: { roles: ["viewer"], permissions, timezone: "Europe/Vilnius" },
    },
  } as never);
}

function awaitingApproval(canDecide = true) {
  primeApi(
    jobPayload({
      status: "awaiting_approval",
      job: { id: 42, status: "awaiting_approval", thread_id: "thread-stable" },
      lifecycle: {
        status: { code: "awaiting_approval", label: "Waiting for approval" },
        approval: { state: "awaiting_approval" },
      },
    }),
  );
  mockedFetchJobApproval.mockResolvedValue({
    job_id: "42",
    approval_id: "gate-1",
    can_decide: canDecide,
    approvers: canDecide ? [] : [{ username: "ann", display_name: "Ann" }],
    payload: { approval_id: "gate-1", gate_kind: "autonomy_gate", stage: "Review" },
  } as never);
}

it("lets approvals.decide decide without jobs.write", async () => {
  signIn(["jobs.read", "approvals.decide"]);
  awaitingApproval();
  renderPage();

  await waitFor(() => expect(screen.getByRole("button", { name: "Approve and continue" })).toBeInTheDocument());
});

it("does not let jobs.write decide without approvals.decide", async () => {
  signIn(["jobs.read", "jobs.write"]);
  awaitingApproval();
  renderPage();

  await screen.findByText(/Status: Waiting for approval/i);
  await waitFor(() => expect(mockedFetchJobApproval).toHaveBeenCalled());
  expect(screen.queryByRole("button", { name: "Approve and continue" })).not.toBeInTheDocument();
});

it("offers no decision to a holder of approvals.decide who is not an assigned approver", async () => {
  signIn(["jobs.read", "approvals.decide"]);
  awaitingApproval(false);
  renderPage();

  await screen.findByText(/Status: Waiting for approval/i);
  await waitFor(() => expect(mockedFetchJobApproval).toHaveBeenCalled());
  expect(screen.queryByRole("button", { name: "Approve and continue" })).not.toBeInTheDocument();
});

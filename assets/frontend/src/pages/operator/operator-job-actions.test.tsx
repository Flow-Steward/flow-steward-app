/**
 * A job of a section for a person whose role of a place (ADR 0076 §8c) acts on the
 * runs of the workflow: Acknowledge, Cancel and Restart by the job's state with
 * jobs.write, Generate report with reports.write, the download with reports.read and
 * the link to the full job page with jobs.read or jobs.write.
 */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";

import { AuthContext, type AuthContextValue } from "@/lib/auth/context";
import { fetchJson } from "@/lib/http/client";
import { sessionUser } from "@/test/role-permissions";

import { OperatorJobView } from "./operator-job-view";
import type { JobReview } from "./review-model";
import type { OperatorSectionDetail } from "./types";

vi.mock("@/lib/http/client", () => ({ fetchJson: vi.fn(), fetchText: vi.fn(), fetchArrayBuffer: vi.fn() }));
vi.mock("@/lib/auth/capabilities", () => ({ useHasCapability: vi.fn(() => false) }));

const mockedFetchJson = vi.mocked(fetchJson);

const SECTION = {
  project_id: "p1",
  project_name: "Acme",
  workflow_id: "wf.contracts",
  workflow_name: "Contracts",
  title: "Contracts",
  runnable: true,
  blocked_reasons: [],
  workflow_revision: 7,
  effects_acknowledged: true,
  operator: {
    workflow_id: "wf.contracts",
    workflow_name: "Contracts",
    workflow_revision: 7,
    title: "Contracts",
    published: true,
    runnable: true,
    effects_acknowledged: true,
    settings: null,
    form_fields: [],
    filters: [],
    input_schema: {},
    output_schema: {},
    issues: [],
  },
} as unknown as OperatorSectionDetail;

function review(status: string, acknowledged = false): JobReview {
  return {
    job_id: "j1",
    status,
    waiting: false,
    review_job_id: null,
    access: null,
    gate: null,
    job_values: { status, inputs: {}, outputs: null, acknowledged },
    decision: null,
  } as unknown as JobReview;
}

function placeViewer(keys: string[]): AuthContextValue {
  return {
    session: {
      user: sessionUser("viewer", {
        project_permissions: { p1: ["jobs.read", "projects.read", "workflows.read", ...keys] },
        place_only_permissions: keys,
      }),
    },
  } as AuthContextValue;
}

function renderView(auth: AuthContextValue, status: string, acknowledged = false) {
  return render(
    <AuthContext.Provider value={auth}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <OperatorJobView jobId="j1" listPath="/projects/p1/workflows/wf.contracts/work" review={review(status, acknowledged)} section={SECTION} />
        </MemoryRouter>
      </QueryClientProvider>
    </AuthContext.Provider>,
  );
}

beforeEach(() => {
  mockedFetchJson.mockReset();
  vi.spyOn(globalThis, "confirm").mockReturnValue(true);
});

afterEach(() => {
  vi.restoreAllMocks();
});

it("acts on a failed job through a role of the place", async () => {
  mockedFetchJson.mockImplementation(async (input) => {
    const url = String(input);
    if (url === "/api/reports/generate") return { id: "r1", summary_text: "Job j1 failed at step OCR.", created_at: "2026-12-22T10:00:00Z" } as never;
    return {} as never;
  });
  renderView(placeViewer(["jobs.write", "reports.write", "reports.read"]), "failed");

  expect(screen.getByTestId("operator-job-details-link")).toHaveAttribute("href", "/jobs/j1");
  expect(screen.getByTestId("operator-job-acknowledge")).toHaveTextContent("Acknowledge");
  expect(screen.getByTestId("operator-job-restart")).toBeInTheDocument();
  expect(screen.queryByTestId("operator-job-cancel")).not.toBeInTheDocument();
  expect(screen.getByTestId("operator-job-download-report")).toBeInTheDocument();

  fireEvent.click(screen.getByTestId("operator-job-acknowledge"));
  await waitFor(() => expect(mockedFetchJson).toHaveBeenCalledWith("/api/jobs/j1/acknowledge", expect.objectContaining({ method: "POST" })));

  fireEvent.click(screen.getByTestId("operator-job-generate-report"));
  await waitFor(() => expect(screen.getByTestId("operator-job-report-summary")).toHaveTextContent("Job j1 failed at step OCR."));
  const generate = mockedFetchJson.mock.calls.find(([input]) => String(input) === "/api/reports/generate");
  expect(JSON.parse(String(generate?.[1]?.body))).toEqual({ report_type: "job_summary", params: { job_id: "j1" }, persist: true });
});

it("cancels a running job and offers no restart while it runs", async () => {
  mockedFetchJson.mockResolvedValue({} as never);
  renderView(placeViewer(["jobs.write"]), "in_progress");

  expect(screen.queryByTestId("operator-job-restart")).not.toBeInTheDocument();
  expect(screen.queryByTestId("operator-job-acknowledge")).not.toBeInTheDocument();
  fireEvent.click(screen.getByTestId("operator-job-cancel"));
  await waitFor(() => expect(mockedFetchJson).toHaveBeenCalledWith("/api/jobs/j1/cancel", expect.objectContaining({ method: "POST" })));
});

it("gives a reader the link to the full job and no action", () => {
  renderView(placeViewer([]), "failed");

  expect(screen.getByTestId("operator-job-details-link")).toBeInTheDocument();
  for (const id of ["operator-job-acknowledge", "operator-job-restart", "operator-job-cancel", "operator-job-generate-report"]) {
    expect(screen.queryByTestId(id)).not.toBeInTheDocument();
  }
});

it("shows nothing of the job's actions outside the person's places", () => {
  renderView({ session: { user: sessionUser("viewer", { project_permissions: {} }) } } as AuthContextValue, "failed");

  expect(screen.queryByTestId("operator-job-details-link")).not.toBeInTheDocument();
  expect(screen.queryByTestId("operator-job-restart")).not.toBeInTheDocument();
});

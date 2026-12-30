import { act, screen, waitFor } from "@testing-library/react";

import {
  jobPayload,
  mockJobStream,
  mockedFetchJobDecisionOverrides,
  mockedFetchJobDefinition,
  mockedFetchJobDetail,
  mockedFetchJobIncident,
  mockedFetchJobUsageBreakdown,
  primeApi,
  renderPage,
} from "./index.test-helpers";

const failed = {
  status: "failed",
  failure_summary: { present: true, title: "The run did not finish" },
  lifecycle: { status: { code: "failed", label: "Failed", terminal: true } },
};

describe("a run that used a closed knowledge base", () => {
  it("says who sees it in full and asks for nothing that would be refused", async () => {
    primeApi(jobPayload({ ...failed, job: { id: 42, restricted: true } }));
    renderPage();
    await waitFor(() => expect(screen.getByText("Only an administrator can see this run in full")).toBeInTheDocument());
    await waitFor(() => expect(mockedFetchJobDefinition).toHaveBeenCalled());
    for (const query of [mockedFetchJobIncident, mockedFetchJobDecisionOverrides, mockedFetchJobUsageBreakdown]) expect(query).not.toHaveBeenCalled();
    expect(screen.queryByTestId("job-download-report")).not.toBeInTheDocument();
  });

  it("asks for nothing either when a live frame comes before the run is read", async () => {
    const run = jobPayload({ ...failed, job: { id: 42, restricted: true } });
    primeApi(run);
    let answer: (value: unknown) => void = () => undefined;
    mockedFetchJobDetail.mockImplementation(() => new Promise((resolve) => { answer = resolve as typeof answer; }));
    renderPage();
    await waitFor(() => expect(mockedFetchJobDetail).toHaveBeenCalled());
    act(() => mockJobStream.latestOptions?.onMessage?.({ type: "status", data: { status: "failed" } }));
    await act(async () => answer(run));
    await waitFor(() => expect(screen.getByText("Only an administrator can see this run in full")).toBeInTheDocument());
    for (const query of [mockedFetchJobIncident, mockedFetchJobDecisionOverrides, mockedFetchJobUsageBreakdown]) expect(query).not.toHaveBeenCalled();
  });

  it("is an ordinary run for whoever may see all of it", async () => {
    primeApi(jobPayload({ ...failed, job: { id: 42, restricted: false } }));
    renderPage();
    await waitFor(() => expect(screen.getByTestId("job-download-report")).toBeInTheDocument());
    await waitFor(() => expect(mockedFetchJobUsageBreakdown).toHaveBeenCalled());
    expect(screen.queryByText("Only an administrator can see this run in full")).not.toBeInTheDocument();
  });
});

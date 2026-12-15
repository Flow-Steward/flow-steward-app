import { act, screen, waitFor, within } from "@testing-library/react";

import { HttpError } from "@/lib/http/errors";
import { queryKeys } from "@/lib/query/keys";

import { jobPayload, mockJobStream, mockedFetchJobDetail, primeApi, renderPage } from "./index.test-helpers";

const file = {
  artifact_id: "report", filename: "sales.csv", content_type: "text/csv",
  size_bytes: 20, download_url: "/api/jobs/42/artifacts/report",
};

it.each([401, 403, 404, 503])("applies a background HTTP %i to a previously visible job and its file", async (status) => {
  const key = queryKeys.jobDetail("42");
  primeApi({
    ...jobPayload({ status: "completed", execution_steps: [] }), workflow_run: null,
    workflow_result: { outputs: {}, artifacts: { sales: file } },
  });
  const { queryClient } = renderPage();
  const files = await screen.findByRole("region", { name: "Final artifacts" });
  expect(within(files).getByRole("link", { name: "Download" })).toHaveAttribute("href", file.download_url);
  const lateStatus = mockJobStream.latestOptions?.onMessage;
  const refresh = async () => { await act(async () => { await queryClient.refetchQueries({ queryKey: key, exact: true }); }); };

  mockedFetchJobDetail.mockRejectedValue(new HttpError({ url: "/api/v2/jobs/42", status, payload: { detail: "Refresh failed" } }));
  await refresh();
  if (status === 503) {
    await waitFor(() => expect(screen.getByText("Refresh failed")).toBeVisible());
    expect(screen.getByText(file.filename)).toBeVisible();
    return;
  }

  await waitFor(() => expect(screen.getByText("Failed to load job detail.")).toBeVisible());
  expect(screen.queryByTestId("job-result-panel")).not.toBeInTheDocument();
  expect(screen.queryByText(file.filename)).not.toBeInTheDocument();
  expect(queryClient.getQueryData(key)).toBeNull();
  act(() => { lateStatus?.({ type: "status", data: { status: "completed" } }); });
  mockedFetchJobDetail.mockRejectedValue(new TypeError("Offline"));
  await refresh();
  expect(screen.queryByText(file.filename)).not.toBeInTheDocument();
  expect(queryClient.getQueryData(key)).toBeNull();
});

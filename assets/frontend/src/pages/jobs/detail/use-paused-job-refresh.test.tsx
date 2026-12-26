import { act, renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { PropsWithChildren } from "react";

import { usePausedJobRefresh } from "./use-paused-job-refresh";

it("refreshes on a changed gate version and falls back when the status read fails", async () => {
  const client = new QueryClient();
  const refresh = vi.fn();
  const key = ["jobs", "refresh-state", "job", "project", "workflow"];
  let revision = "first";
  let failed = false;
  const fetchStatus = vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
    new Response(JSON.stringify(failed ? { error: "Unavailable" } : {
      status: "awaiting_approval", approval_id: "gate", revision: [revision],
    }), { status: failed ? 503 : 200, headers: { "content-type": "application/json" } }),
  );
  const view = renderHook(() => usePausedJobRefresh({
    jobId: "job", projectId: "project", workflowId: "workflow",
    approvalId: "gate", enabled: true, refresh,
  }), {
    wrapper: ({ children }: PropsWithChildren) => <QueryClientProvider client={client}>{children}</QueryClientProvider>,
  });
  const poll = async () => {
    await act(async () => { await client.refetchQueries({ queryKey: key }); });
  };
  try {
    await waitFor(() => expect(client.getQueryData(key)).toMatchObject({ revision: ["first"] }));
    await poll();
    expect(refresh).not.toHaveBeenCalled();
    revision = "second";
    await poll();
    await waitFor(() => expect(refresh).toHaveBeenCalledTimes(1));
    failed = true;
    await poll();
    await waitFor(() => expect(refresh).toHaveBeenCalledTimes(2));
  } finally {
    view.unmount();
    client.clear();
    fetchStatus.mockRestore();
  }
});

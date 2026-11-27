import { useQuery, useQueryClient } from "@tanstack/react-query";
import { isHttpError } from "@/lib/http/errors";
import { queryKeys } from "@/lib/query/keys";
import { fetchJobDetail, type JobDetail } from "./api";
import { jobDetailPollingInterval } from "./job-detail-view-model";

/** One compact job detail cache/runner; the disabled handoff observer reads cache. */
export function useJobDetailQuery(jobId: string, enabled = true) {
  const client = useQueryClient();
  const queryKey = queryKeys.jobDetail(jobId);
  return useQuery<JobDetail | null>({
    queryKey,
    queryFn: async ({ signal }) => {
      try {
        return await fetchJobDetail(jobId);
      } catch (error) {
        if (!signal.aborted && isHttpError(error) && [401, 403, 404].includes(error.status)) {
          // A later transport failure must not bring back the last authorized result.
          client.setQueryData<JobDetail | null>(queryKey, null);
        }
        throw error;
      }
    },
    enabled: Boolean(jobId) && enabled,
    refetchInterval: (query) => jobDetailPollingInterval(query.state.data ?? undefined, 10_000),
  });
}

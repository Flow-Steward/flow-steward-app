import { useEffect, useRef } from "react";
import { useQuery } from "@tanstack/react-query";

import { fetchJson } from "@/lib/http/client";

type JobRefreshState = {
  status: string;
  approval_id: string;
  revision: string[] | null;
};

export function usePausedJobRefresh({
  approvalId,
  approvalIdentityOnly = false,
  enabled,
  jobId,
  projectId = "",
  workflowId = "",
  refresh,
}: Readonly<{
  approvalId: string;
  approvalIdentityOnly?: boolean;
  enabled: boolean;
  jobId: string;
  projectId?: string;
  workflowId?: string;
  refresh: () => void;
}>) {
  const identity = JSON.stringify([jobId, projectId, workflowId]);
  const observed = useRef<{ identity: string; version: string } | null>(null);
  const poll = useQuery({
    queryKey: ["jobs", "refresh-state", jobId, projectId, workflowId],
    queryFn: ({ signal }) => {
      const params = new URLSearchParams({ project_id: projectId, workflow_id: workflowId });
      return fetchJson<JobRefreshState>(`/api/v2/jobs/${encodeURIComponent(jobId)}/refresh-state?${params}`, { signal });
    },
    enabled: enabled && Boolean(jobId),
    refetchInterval: 5_000,
    retry: false,
  });
  const { data, dataUpdatedAt, errorUpdatedAt, isError } = poll;

  useEffect(() => {
    if (!enabled) {
      observed.current = null;
      return;
    }
    if (approvalIdentityOnly) {
      if (!data?.status || isError) return;
      const version = JSON.stringify([data.status, data.approval_id]);
      const previous = observed.current;
      observed.current = { identity, version };
      if (previous?.identity === identity && previous.version === version) return;
      if (data.status !== "awaiting_approval" || data.approval_id !== approvalId) refresh();
      return;
    }
    if (!data && !isError) return;
    const stable = !isError && data?.status === "awaiting_approval" && data.revision;
    const version = stable ? JSON.stringify(data.revision) : `fallback:${isError ? errorUpdatedAt : dataUpdatedAt}`;
    const previous = observed.current;
    observed.current = { identity, version };
    if (previous?.identity === identity && previous.version === version) return;
    if (previous?.identity !== identity && (isError || (!stable && data?.status === "awaiting_approval" && data.approval_id === approvalId))) return;
    if (!stable || data?.approval_id !== approvalId || previous?.identity === identity) refresh();
  }, [approvalId, approvalIdentityOnly, data, dataUpdatedAt, enabled, errorUpdatedAt, identity, isError, refresh]);
}

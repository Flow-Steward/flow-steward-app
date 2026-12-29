import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import {
  APPROVALS_REFRESH_EVENT,
  shouldRefreshApprovalsFromEvent,
  type AwaitingApprovalJob,
} from "@/components/layout/app-shell-helpers";
import type { AuthSession } from "@/lib/auth/AuthProvider";
import { sessionPermissions } from "@/lib/auth/permissions";
import { fetchJson } from "@/lib/http/client";
import { useEventStream } from "@/lib/realtime/useEventStream";
import { ignoreAsyncResult } from "@/lib/utils/async";

const APPROVALS_URL = "/api/jobs/awaiting-approval";
const REFRESH_MS = 30_000;
const PAGE_SIZE = 25;

type ApprovalPage = {
  jobs: AwaitingApprovalJob[];
  page: number;
  total: number;
  total_pages: number;
};

export function useApprovalQueue(session: AuthSession | null, open: boolean) {
  const client = useQueryClient();
  const [page, setPage] = useState(1);
  const pendingRefresh = useRef<ReturnType<typeof setTimeout> | null>(null);
  const allowed = Boolean(session?.authenticated || session?.user);
  const account = session?.user?.account_id || session?.account_memberships?.[0]?.account_id || "";
  const actor = session?.user?.id || "";
  const permissionKey = [...sessionPermissions(session)].sort().join(",");
  const key = useMemo(() => ["shell", "approval-queue", account, actor, permissionKey], [account, actor, permissionKey]);
  const count = useQuery({
    queryKey: [...key, "count"],
    queryFn: ({ signal }) => fetchJson<{ total: number }>(`${APPROVALS_URL}/count`, { signal }),
    enabled: allowed,
    refetchInterval: REFRESH_MS,
    refetchOnWindowFocus: false,
    retry: false,
  });
  const queue = useQuery({
    queryKey: [...key, "page", page],
    queryFn: ({ signal }) => fetchJson<ApprovalPage>(`${APPROVALS_URL}?page=${page}&per_page=${PAGE_SIZE}`, { signal }),
    enabled: allowed && open,
    refetchInterval: open ? REFRESH_MS : false,
    refetchOnWindowFocus: false,
    retry: false,
  });
  const totalPages = queue.data?.total_pages ?? Math.max(1, Math.ceil((count.data?.total ?? 0) / PAGE_SIZE));
  if (open && queue.data && page > totalPages) setPage(totalPages);

  const refresh = useCallback(() => {
    ignoreAsyncResult(client.invalidateQueries({ queryKey: key }));
  }, [client, key]);

  useEffect(() => {
    if (!allowed) return;
    globalThis.addEventListener("focus", refresh);
    globalThis.addEventListener(APPROVALS_REFRESH_EVENT, refresh);
    return () => {
      globalThis.removeEventListener("focus", refresh);
      globalThis.removeEventListener(APPROVALS_REFRESH_EVENT, refresh);
      if (pendingRefresh.current !== null) {
        clearTimeout(pendingRefresh.current);
        pendingRefresh.current = null;
      }
    };
  }, [allowed, refresh]);

  const handleStream = useCallback((event: MessageEvent<string>) => {
    try {
      if (!shouldRefreshApprovalsFromEvent(JSON.parse(event.data || "{}"))) return;
    } catch {
      return;
    }
    if (pendingRefresh.current !== null) return;
    pendingRefresh.current = setTimeout(() => {
      pendingRefresh.current = null;
      refresh();
    }, 150);
  }, [refresh]);

  useEventStream("/api/events/stream", {
    enabled: allowed && open && typeof globalThis.EventSource !== "undefined",
    onMessage: handleStream,
  });

  return {
    jobs: queue.data?.jobs ?? [],
    total: (open ? queue.data?.total : undefined) ?? count.data?.total ?? 0,
    page,
    totalPages,
    setPage,
    loaded: !allowed || queue.isSuccess || queue.isError,
    loading: queue.isFetching,
    error: queue.error?.message ?? "",
    retry: () => ignoreAsyncResult(queue.refetch()),
  };
}

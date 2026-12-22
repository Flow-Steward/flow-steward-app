import { useCallback } from "react";

import { useQuery, useQueryClient } from "@tanstack/react-query";

import { isInternalHref } from "@/components/layout/use-notice-feeds";
import type { AuthSession } from "@/lib/auth/AuthProvider";
import { EXPECTED_SESSION_ACCOUNT_HEADER, fetchJson } from "@/lib/http/client";

/** One unread personal notification of the account the person works in now. */
export type PersonalNotification = {
  id: string;
  /** What happened (Core's `event_type`), e.g. `account.access_removed`. */
  kind?: string;
  title: string;
  body?: string;
  /** A same-origin path in the product; unsafe links are dropped. */
  link?: string;
  createdAt?: string;
};

export const PERSONAL_NOTIFICATIONS_PATH = "/api/notifications/mine?unread_only=true&limit=20";

function normalizePersonalNotifications(payload: unknown): { items: PersonalNotification[]; unread: number } {
  if (!payload || typeof payload !== "object" || !("items" in payload) || !Array.isArray(payload.items)) {
    return { items: [], unread: 0 };
  }
  const items = new Map<string, PersonalNotification>();
  for (const value of payload.items as unknown[]) {
    if (!value || typeof value !== "object") continue;
    const { id, kind, title, body, link, created_at: createdAt } = value as Record<string, unknown>;
    if (typeof id !== "string" || !id.trim() || items.has(id)
      || typeof title !== "string" || !title.trim()) continue;
    items.set(id, {
      id,
      kind: typeof kind === "string" && kind.trim() ? kind : undefined,
      title,
      body: typeof body === "string" && body.trim() ? body : undefined,
      link: typeof link === "string" && isInternalHref(link) ? link : undefined,
      createdAt: typeof createdAt === "string" ? createdAt : undefined,
    });
  }
  const list = [...items.values()];
  const unread = "unread_count" in payload && typeof payload.unread_count === "number"
    && Number.isSafeInteger(payload.unread_count) && payload.unread_count >= list.length
    ? payload.unread_count
    : list.length;
  return { items: list, unread };
}

/** The person's own unread notifications, polled like the module notice feeds. */
export function usePersonalNotifications(session: AuthSession | null) {
  const queryClient = useQueryClient();
  const accountId = session?.user?.account_id ?? "";
  const userId = session?.user?.id;
  const enabled = Boolean(session?.authenticated && accountId && userId);
  const queryKey = ["shell", "personal-notifications", accountId, userId] as const;
  const query = useQuery({
    queryKey,
    queryFn: async ({ signal }) =>
      normalizePersonalNotifications(await fetchJson<unknown>(PERSONAL_NOTIFICATIONS_PATH, {
        signal,
        redirect: "error",
        cache: "no-store",
        headers: { [EXPECTED_SESSION_ACCOUNT_HEADER]: accountId },
      })),
    enabled,
    gcTime: 0,
    refetchInterval: 30_000,
    retry: false,
  });
  const visible = enabled && query.isSuccess && !query.isPlaceholderData ? query.data : undefined;
  const refresh = useCallback(
    () => queryClient.invalidateQueries({ queryKey: ["shell", "personal-notifications"] }),
    [queryClient],
  );
  const markRead = useCallback(async (id: string) => {
    try {
      await fetchJson(`/api/notifications/${encodeURIComponent(id)}/read`, { method: "POST" });
    } finally {
      await refresh();
    }
  }, [refresh]);
  const markAllRead = useCallback(async () => {
    try {
      await fetchJson("/api/notifications/read-all", { method: "POST" });
    } finally {
      await refresh();
    }
  }, [refresh]);
  return {
    items: visible?.items ?? [],
    unread: visible?.unread ?? 0,
    markRead,
    markAllRead,
  };
}

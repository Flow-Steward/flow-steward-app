import { useQueries } from "@tanstack/react-query";

import type { AuthSession } from "@/lib/auth/AuthProvider";
import { hasCapability } from "@/lib/auth/capabilities";
import { isModuleSettingsApiPath, userDirectoryViews } from "@/lib/auth/module-settings-metadata";
import { sessionPermissions } from "@/lib/auth/permissions";
import { EXPECTED_SESSION_ACCOUNT_HEADER, fetchJson } from "@/lib/http/client";

export type ShellNotice = {
  key: string;
  title: string;
  description?: string;
  href: string;
};

export function isInternalHref(href: string): boolean {
  if (href !== href.trim() || /[\\#]/.test(href)) return false;
  const queryStart = href.indexOf("?");
  const path = queryStart < 0 ? href : href.slice(0, queryStart);
  try {
    const decodedPath = decodeURIComponent(path);
    return /^\/[\w./~-]*$/.test(decodedPath)
      && !/%2f/i.test(path)
      && !decodedPath.includes("//")
      && !decodedPath.split("/").some((segment) => segment === "." || segment === "..")
      && !/^\/api(?:\/|$)/i.test(decodedPath)
      && !Array.from(decodeURIComponent(href)).some((character) => {
        const code = character.charCodeAt(0);
        return character === "\\" || code < 32 || (code >= 127 && code <= 159);
      });
  } catch {
    return false;
  }
}

function normalizeNotices(payload: unknown, source: string) {
  if (!payload || typeof payload !== "object" || !("items" in payload) || !Array.isArray(payload.items)) {
    return { items: [], total: 0 };
  }
  const notices = new Map<string, ShellNotice>();
  for (const value of payload.items as unknown[]) {
    if (!value || typeof value !== "object") continue;
    const { id, title, description, href } = value as Record<string, unknown>;
    if (typeof id !== "string" || !id.trim() || notices.has(id)
      || typeof title !== "string" || !title.trim()
      || typeof href !== "string" || !isInternalHref(href)) continue;
    notices.set(id, {
      key: `${source}:${id}`,
      title,
      description: typeof description === "string" ? description : undefined,
      href,
    });
  }
  const items = [...notices.values()];
  const total = "total" in payload && typeof payload.total === "number"
    && Number.isSafeInteger(payload.total) && payload.total >= items.length
    && payload.items.length === items.length
    ? payload.total
    : items.length;
  return { items, total };
}

export function useNoticeFeeds(session: AuthSession | null) {
  const accountId = session?.user?.account_id ?? "";
  const userId = session?.user?.id;
  const paths = session?.authenticated && accountId && userId
    ? [...new Set(session.settings_pages.flatMap(({ notification_feed_path: path }) =>
      isModuleSettingsApiPath(path) ? [path] : [],
    ))]
    : [];
  const feeds = useQueries({
    queries: paths.map((path) => ({
      queryKey: ["shell", "module-notices", accountId, userId, path],
      queryFn: async ({ signal }: { signal: AbortSignal }) =>
        normalizeNotices(await fetchJson<unknown>(path, {
          signal,
          redirect: "error",
          cache: "no-store",
          headers: { [EXPECTED_SESSION_ACCOUNT_HEADER]: accountId },
        }), path),
      gcTime: 0,
      refetchInterval: 30_000,
      retry: false,
    })),
  });
  const views = session && hasCapability(sessionPermissions(session), "manage_users")
    ? userDirectoryViews(session.settings_pages)
    : [];
  const visible = feeds.flatMap(({ data, isSuccess, isPlaceholderData }, index) =>
    isSuccess && !isPlaceholderData ? [{ ...data, path: paths[index] }] : [],
  );
  return {
    hasFeeds: paths.length > 0,
    items: visible.flatMap(({ items }) => items),
    total: visible.reduce((count, feed) => count + feed.total, 0),
    overflowLinks: visible.flatMap(({ path, total, items }) => {
      const view = total > items.length ? views.find(({ sourcePath }) => sourcePath === path) : undefined;
      return view ? [{
        href: `/settings/users?${new URLSearchParams({ user_view: view.key })}`,
        label: view.label,
      }] : [];
    }),
  };
}

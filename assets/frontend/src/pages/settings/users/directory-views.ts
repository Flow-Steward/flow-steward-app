import type { UserDirectoryView } from "@/lib/auth/module-settings-metadata";
import { EXPECTED_SESSION_ACCOUNT_HEADER, fetchJson } from "@/lib/http/client";
import { fetchUsersCollection } from "@/pages/settings/shared/api";
import type { UserFilters, UserPage } from "@/pages/settings/shared/types";

const USER_UUID = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i;

export function directoryFocusUserId(value: string | null): string {
  return value && USER_UUID.test(value) ? value.toLowerCase() : "";
}

export async function fetchUserDirectoryView(
  view: UserDirectoryView,
  filters: UserFilters,
  accountId: string,
  focusUserId: string,
  signal: AbortSignal,
): Promise<UserPage> {
  const { page, perPage, search, role } = filters;
  const query = new URLSearchParams({
    limit: String(perPage),
    offset: String((page - 1) * perPage),
    search: search.trim(),
    role,
  });
  if (focusUserId) query.set("user_id", focusUserId);
  const result = await fetchJson<unknown>(`${view.sourcePath}?${query}`, {
    signal,
    redirect: "error",
    cache: "no-store",
    headers: { [EXPECTED_SESSION_ACCOUNT_HEADER]: accountId },
  });
  if (!result || typeof result !== "object"
    || !("items" in result) || !Array.isArray(result.items) || result.items.length > perPage
    || !("total" in result) || typeof result.total !== "number"
    || !Number.isSafeInteger(result.total) || result.total < 0) {
    throw new Error("Invalid user directory view response");
  }

  const sourceUsers = new Map<string, boolean | undefined>();
  for (const item of result.items as unknown[]) {
    if (!item || typeof item !== "object" || !("user_id" in item)
      || typeof item.user_id !== "string" || !USER_UUID.test(item.user_id)) {
      throw new Error("Invalid user directory view entry");
    }
    const userId = item.user_id.toLowerCase();
    if (focusUserId && userId !== focusUserId) continue;
    if ("is_active" in item && typeof item.is_active !== "boolean") {
      throw new Error("Invalid user directory view entry status");
    }
    sourceUsers.set(userId, "is_active" in item ? item.is_active as boolean : undefined);
  }
  const projection = sourceUsers.size
    ? await fetchUsersCollection({ ...filters, page: 1 }, { userIds: [...sourceUsers.keys()], accountId, signal })
    : null;
  const usersById = new Map(projection?.users.map((user) => [user.id, user]));
  return {
    users: [...sourceUsers].flatMap(([id, expectedActive]) => {
      const user = usersById.get(id);
      return user && (expectedActive === undefined || expectedActive === user.is_active) ? [user] : [];
    }),
    total: result.total,
    page,
    per_page: perPage,
    total_pages: Math.max(1, Math.ceil(result.total / perPage)),
  };
}

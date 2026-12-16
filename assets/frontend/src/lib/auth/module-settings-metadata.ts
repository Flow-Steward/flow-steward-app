import type { SettingsPageRecord } from "@/lib/auth/AuthProvider";

export function isModuleSettingsApiPath(path: unknown): path is string {
  return typeof path === "string"
    && path === path.trim()
    && /^\/api\/modules\/[\w.-]+\/[\w./-]+$/.test(path)
    && !path.includes("//")
    && !path.includes("..")
    && !path.split("/").includes(".");
}

export type UserDirectoryView = {
  key: string;
  label: string;
  sourcePath: string;
};

export function userDirectoryViews(pages: readonly SettingsPageRecord[]): UserDirectoryView[] {
  return pages.flatMap(({ page_key: key, user_directory_filter_label: label, notification_feed_path: path }) =>
    key && typeof label === "string" && label.trim() && isModuleSettingsApiPath(path)
      ? [{ key, label: label.trim(), sourcePath: path }]
      : [],
  );
}

/**
 * What a module adds to Users & access (a settings tab's `user_access`): further
 * roles offered when a person is added (`roleOptionsPath`, given through
 * `roleApplyPath` once Core created the person), and a page that opens a person's
 * access (`accessPagePath?item=<user id>`). Empty paths: not offered.
 */
export type UserAccessExtension = {
  accessPagePath: string;
  roleApplyPath: string;
  roleOptionsPath: string;
  /** Each person's role as the users list shows it (`{items: {<user id>: {label, title?}}}`). */
  roleSummaryPath: string;
};

const APP_PATH = /^\/[a-z0-9][a-z0-9_-]*(?:\/[a-z0-9][a-z0-9_-]*)*$/;

export function userAccessExtension(pages: readonly SettingsPageRecord[]): UserAccessExtension | null {
  for (const page of pages) {
    const raw = page.user_access;
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) continue;
    const record = raw as Record<string, unknown>;
    const options = isModuleSettingsApiPath(record.role_options_path) ? record.role_options_path : "";
    const apply = isModuleSettingsApiPath(record.role_apply_path) ? record.role_apply_path : "";
    const access = typeof record.access_page_path === "string" && APP_PATH.test(record.access_page_path) ? record.access_page_path : "";
    const summary = isModuleSettingsApiPath(record.role_summary_path) ? record.role_summary_path : "";
    const roles = Boolean(options && apply);
    if (roles || access || summary) {
      return { accessPagePath: access, roleApplyPath: roles ? apply : "", roleOptionsPath: roles ? options : "", roleSummaryPath: summary };
    }
  }
  return null;
}

/** A role a module offers when a person is added; Core creates them with `baseRole` first. */
export type UserRoleChoice = { baseRole: "operator" | "viewer"; description: string; group: string; label: string; value: string };

export function normalizeUserRoleChoices(payload: unknown, reserved: readonly string[]): UserRoleChoice[] {
  const record = payload && typeof payload === "object" && !Array.isArray(payload) ? (payload as Record<string, unknown>) : {};
  const seen = new Set(reserved);
  const choices: UserRoleChoice[] = [];
  for (const raw of Array.isArray(record.options) ? record.options : []) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) continue;
    const item = raw as Record<string, unknown>;
    const value = typeof item.value === "string" ? item.value.trim() : "";
    const label = typeof item.label === "string" ? item.label.trim() : "";
    if (!value || !label || seen.has(value)) continue;
    seen.add(value);
    choices.push({
      baseRole: item.base_role === "operator" ? "operator" : "viewer",
      description: typeof item.description === "string" ? item.description.trim() : "",
      group: typeof item.group === "string" ? item.group.trim() : "",
      label,
      value,
    });
  }
  return choices.slice(0, 200);
}

/** A person's role as a module words it for the users list. */
export type UserRoleSummary = { label: string; title: string };

export function normalizeUserRoleSummaries(payload: unknown): Record<string, UserRoleSummary> {
  const record = payload && typeof payload === "object" && !Array.isArray(payload) ? (payload as Record<string, unknown>) : {};
  const items = record.items && typeof record.items === "object" && !Array.isArray(record.items) ? (record.items as Record<string, unknown>) : {};
  const result: Record<string, UserRoleSummary> = {};
  for (const [userId, raw] of Object.entries(items)) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) continue;
    const entry = raw as Record<string, unknown>;
    const label = typeof entry.label === "string" ? entry.label.trim() : "";
    if (userId && label) result[userId] = { label, title: typeof entry.title === "string" ? entry.title.trim() : "" };
  }
  return result;
}

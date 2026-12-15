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

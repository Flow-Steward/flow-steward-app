import type { I18nContextValue } from "@/lib/i18n/context";

import type { PlacePermission } from "./user-project-access-api";

/** The areas of the matrix, in the order a reader looks for them. */
export const PERMISSION_AREA_ORDER = [
  "workflows",
  "jobs",
  "approvals",
  "reports",
  "projects",
  "workspaces",
  "notify",
  "secrets",
  "extensions",
  "registry",
] as const;

/** Plain-language names of the areas a role of a place covers. */
export function permissionAreaLabels(t: I18nContextValue["t"]): Record<string, string> {
  return {
    workflows: t("react.settings.permission_area_workflows", "Workflows"),
    jobs: t("react.settings.permission_area_jobs", "Runs"),
    approvals: t("react.settings.permission_area_approvals", "Approvals"),
    reports: t("react.settings.permission_area_reports", "Reports"),
    projects: t("react.settings.permission_area_projects", "Projects"),
    workspaces: t("react.settings.permission_area_workspaces", "Workspaces"),
    notify: t("react.settings.permission_area_notify", "Notifications"),
    secrets: t("react.settings.permission_area_secrets", "Stored secrets"),
    extensions: t("react.settings.permission_area_extensions", "Extensions"),
    registry: t("react.settings.permission_area_registry", "Agents, tools and data"),
  };
}

/** Plain-language names of the permissions a role of a place can hold. */
export function permissionLabels(t: I18nContextValue["t"]): Record<string, string> {
  return {
    "workflows.read": t("react.settings.permission_workflows_read", "See workflows and their settings"),
    "workflows.run": t("react.settings.permission_workflows_run", "Start workflows"),
    "workflows.manage": t("react.settings.permission_workflows_manage", "Build, change and delete workflows"),
    "jobs.read": t("react.settings.permission_jobs_read", "See runs, their results, files and logs"),
    "jobs.write": t("react.settings.permission_jobs_write", "Cancel, restart and retry runs"),
    "jobs.manage": t("react.settings.permission_jobs_manage", "Delete runs and recover stuck ones"),
    "approvals.decide": t("react.settings.permission_approvals_decide", "Decide approvals"),
    "reports.read": t("react.settings.permission_reports_read", "See reports"),
    "reports.write": t("react.settings.permission_reports_write", "Make reports"),
    "projects.read": t("react.settings.permission_projects_read", "See the project, its connections and schedules"),
    "projects.write": t("react.settings.permission_projects_write", "Change the project, its connections and schedules"),
    "workspaces.manage": t("react.settings.permission_workspaces_manage", "Change the workspace"),
    "notify.read": t("react.settings.permission_notify_read", "See notification routes and what was sent"),
    "notify.dispatch": t("react.settings.permission_notify_dispatch", "Send notifications"),
    "secrets.read": t("react.settings.permission_secrets_read", "See which stored secrets exist and where they are used, never their values"),
    "secrets.bind": t("react.settings.permission_secrets_bind", "Choose which stored secret a connection or workflow uses"),
    "extensions.read": t("react.settings.permission_extensions_read", "See installed extensions"),
    "extensions.use": t("react.settings.permission_extensions_use", "Use extension pages and actions"),
    "registry.read": t("react.settings.permission_registry_read", "See agents, tools, skills and data"),
    "registry.manage": t("react.settings.permission_registry_manage", "Change agents, tools, skills and data"),
  };
}

export type PermissionGroup = { area: string; label: string; permissions: Array<{ key: string; label: string }> };

/**
 * The place-level permissions grouped by area for the matrix. A permission the
 * screen has no plain name for shows the server's description; one that is not
 * place level is never offered.
 */
export function permissionGroups(permissions: ReadonlyArray<PlacePermission>, t: I18nContextValue["t"]): PermissionGroup[] {
  const areas = permissionAreaLabels(t);
  const labels = permissionLabels(t);
  const order = (area: string) => {
    const index = (PERMISSION_AREA_ORDER as readonly string[]).indexOf(area);
    return index < 0 ? PERMISSION_AREA_ORDER.length : index;
  };
  const groups = new Map<string, PermissionGroup>();
  for (const permission of permissions) {
    if (permission.place_level === false || !permission.key) continue;
    const area = permission.area || permission.key.split(".")[0];
    if (!groups.has(area)) groups.set(area, { area, label: areas[area] ?? area, permissions: [] });
    groups.get(area)!.permissions.push({ key: permission.key, label: labels[permission.key] ?? permission.description ?? permission.key });
  }
  return [...groups.values()].sort((left, right) => order(left.area) - order(right.area) || left.area.localeCompare(right.area));
}

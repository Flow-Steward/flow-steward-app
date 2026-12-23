import type { ProjectTabKey } from "@/pages/projects/detail/project-edit-helpers";

/**
 * The tabs a person may use on the project page. The administrator and an editor of
 * the project (`projects.write` there) keep every tab of the form, an editor who is
 * not the administrator gaining the project's own secrets with `secrets.read`.
 * Anyone else gets only what their role in the project lets them use (ADR 0076
 * §8c): the overview and history with `projects.read`, the workflows' secrets with
 * `secrets.bind` or `secrets.project.manage`, notifications with `notify.read` or
 * `notify.dispatch` and the project's own secrets with `secrets.read`.
 */
export function projectTabsFor<T extends { key: ProjectTabKey; label: string }>(
  tabs: readonly T[],
  {
    isAdmin,
    canMutate,
    ownPermissions,
    placePermissions,
    secretsLabel,
  }: Readonly<{
    isAdmin: boolean;
    canMutate: boolean;
    ownPermissions: ReadonlySet<string>;
    placePermissions: ReadonlySet<string>;
    secretsLabel: string;
  }>,
): Array<T | { key: ProjectTabKey; label: string }> {
  if (isAdmin) return [...tabs];
  const secretsTab = placePermissions.has("secrets.read") ? [{ key: "secrets" as const, label: secretsLabel }] : [];
  if (canMutate) {
    const historyAt = tabs.findIndex((tab) => tab.key === "history");
    const before = historyAt < 0 ? [...tabs] : tabs.slice(0, historyAt);
    const after = historyAt < 0 ? [] : tabs.slice(historyAt);
    return [...before, ...secretsTab, ...after];
  }
  const allowed = new Set<ProjectTabKey>();
  if (placePermissions.has("projects.read")) {
    allowed.add("overview");
    allowed.add("history");
  }
  if (ownPermissions.has("secrets.bind") || placePermissions.has("secrets.project.manage")) allowed.add("workflows");
  if (placePermissions.has("notify.read") || placePermissions.has("notify.dispatch")) allowed.add("notifications");
  const shown: Array<T | { key: ProjectTabKey; label: string }> = tabs.filter((tab) => allowed.has(tab.key) && tab.key !== "history");
  shown.push(...secretsTab);
  shown.push(...tabs.filter((tab) => tab.key === "history" && allowed.has("history")));
  return shown;
}

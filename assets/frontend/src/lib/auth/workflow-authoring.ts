import { useContext, useMemo } from "react";

import type { AuthSession } from "@/lib/auth/AuthProvider";
import { AuthContext } from "@/lib/auth/context";
import { sessionPermissions } from "@/lib/auth/permissions";
import { sessionHasProjectLimit, sessionPlaceProjectIds, sessionProjectPermissions } from "@/lib/auth/project-permissions";
import { useSelectedWorkspaceId } from "@/lib/utils/use-selected-workspace-id";

const WORKFLOWS_MANAGE = "workflows.manage";
const NO_PROJECTS: readonly string[] = [];

/**
 * The projects where a person limited to places builds and changes workflows through
 * a role of a place (ADR 0076 §8c): `workflows.manage` is one of the
 * `place_only_permissions` and the project's keys hold it. Empty for an
 * administrator and for anyone without a limit: their own role decides everywhere.
 * With `workspaceId` only the projects of that workspace count: the menu, the list
 * and Create follow the workspace switcher.
 */
export function sessionWorkflowManageProjectIds(
  session: Pick<AuthSession, "user"> | null | undefined,
  workspaceId?: string | null,
): readonly string[] {
  if (!sessionHasProjectLimit(session)) return NO_PROJECTS;
  const placeOnly = session?.user?.place_only_permissions;
  if (!Array.isArray(placeOnly) || !placeOnly.map((key) => String(key).trim()).includes(WORKFLOWS_MANAGE)) {
    return NO_PROJECTS;
  }
  return [...sessionPlaceProjectIds(session, workspaceId)]
    .filter((projectId) => sessionProjectPermissions(session, projectId).has(WORKFLOWS_MANAGE))
    .sort();
}

/**
 * Whether the person builds workflows only in their places: not an administrator,
 * and some project holds `workflows.manage` through a role of a place. Such a person
 * sees the Workflows registry page and the builder for the workflows the server
 * marks `can_manage`; every other registry page stays the administrator's.
 */
export function sessionBuildsWorkflowsInPlaces(
  session: Pick<AuthSession, "user"> | null | undefined,
  workspaceId?: string | null,
): boolean {
  // The administrator (`settings.manage`, the `administer_platform` capability) keeps
  // every authoring tool through their own role.
  if (sessionPermissions(session).has("settings.manage")) return false;
  return sessionWorkflowManageProjectIds(session, workspaceId).length > 0;
}

/** The projects of the selected workspace where the current person builds workflows through a role of a place. */
export function useWorkflowManageProjectIds(): readonly string[] {
  const session = useContext(AuthContext)?.session;
  const workspaceId = useSelectedWorkspaceId();
  return useMemo(() => sessionWorkflowManageProjectIds(session, workspaceId), [session, workspaceId]);
}

/** Whether the current person builds workflows only in their places, in the selected workspace. */
export function useBuildsWorkflowsInPlaces(): boolean {
  const session = useContext(AuthContext)?.session;
  const workspaceId = useSelectedWorkspaceId();
  return useMemo(() => sessionBuildsWorkflowsInPlaces(session, workspaceId), [session, workspaceId]);
}

/**
 * Whether the person is limited to places and not an administrator. For such a person
 * a workflow's project links (`PUT /api/projects/{id}/workflows`), its hooks and its
 * connection slots stay the administrator's (ADR 0076 §8c): the builder hides them
 * and does not ask for what the server refuses.
 */
export function sessionLimitedToPlaces(session: Pick<AuthSession, "user"> | null | undefined): boolean {
  return sessionHasProjectLimit(session) && !sessionPermissions(session).has("settings.manage");
}

/**
 * Whether the person reads a project's workflow links (`GET /api/projects/{id}/workflows`):
 * their own role without a limit, or `workflows.manage` in that project for a person
 * limited to places (a role of a place lifts the read there, ADR 0076 §8c).
 */
export function sessionReadsProjectWorkflowLinks(
  session: Pick<AuthSession, "user"> | null | undefined,
  projectId: string | null | undefined,
): boolean {
  if (!sessionLimitedToPlaces(session)) return true;
  const id = String(projectId ?? "").trim();
  return Boolean(id) && sessionProjectPermissions(session, id).has(WORKFLOWS_MANAGE);
}

/** {@link sessionLimitedToPlaces} for the current person. */
export function useLimitedToPlaces(): boolean {
  const session = useContext(AuthContext)?.session;
  return useMemo(() => sessionLimitedToPlaces(session), [session]);
}

/** {@link sessionReadsProjectWorkflowLinks} for the current person. */
export function useReadsProjectWorkflowLinks(projectId: string | null | undefined): boolean {
  const session = useContext(AuthContext)?.session;
  return useMemo(() => sessionReadsProjectWorkflowLinks(session, projectId), [session, projectId]);
}

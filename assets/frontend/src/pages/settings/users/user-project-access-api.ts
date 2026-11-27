import { fetchJson } from "@/lib/http/client";

/**
 * The access of people to workspaces, projects and workflows (ADR 0076 §8b), read
 * and written through the endpoint the bootstrap names for the `scoped_roles`
 * feature (ADR 0082). Core holds the data; the endpoint belongs to the module that
 * offers the feature.
 *
 * - `GET {base}/grants[?user_id=]` → `{ grants: PlaceGrant[], limited_user_ids?: string[] }`
 * - `GET {base}/candidates` → `{ workspaces, projects, workflows }`
 * - `PUT {base}/users/{user_id}/grants` `{ grants: [{ scope, id, role, project_id? }] }`: limit the person
 * - `DELETE {base}/users/{user_id}/grants`: lift the limit
 * - `GET {base}/roles` → `{ roles, permissions, presets }`: the account's own roles
 *   (ADR 0076 §8c), the place-level permissions a role may hold and ready presets
 * - `POST {base}/roles`, `PUT {base}/roles/{key}`, `DELETE {base}/roles/{key}`
 */

/** The system roles a person can hold in a place; their own role stays the ceiling. */
export const PROJECT_ROLES = ["operator", "viewer"] as const;
export type ProjectRole = (typeof PROJECT_ROLES)[number];
/** `account` is the whole company: every workspace without a choice of its own. */
export type PlaceScope = "account" | "workspace" | "project" | "workflow";

/** One of the account's own roles: a named set of place-level permissions. */
export type PlaceRole = { key: string; label: string; description: string; permissions: string[]; holders: number };
export type PlacePermission = { key: string; area: string; description: string; place_level?: boolean };
export type PlaceRolePreset = { id: string; label: Record<string, string>; description: Record<string, string>; permissions: string[] };
export type PlaceRolesData = { roles: PlaceRole[]; permissions: PlacePermission[]; presets: PlaceRolePreset[] };
export type PlaceRoleInput = { label: string; description: string; permissions: string[] };

export type PlaceGrant = {
  user_id: string;
  scope: PlaceScope;
  /** The granted place: a workspace id, a project id or a workflow id. */
  id: string;
  name?: string;
  role: string;
  workspace_id?: string;
  workspace_name?: string;
  /** A project grant's project, or a workflow grant's project. */
  project_id?: string;
  project_name?: string;
  workflow_id?: string;
  workflow_name?: string;
  username?: string;
  display_name?: string;
};
export type WorkspaceCandidate = { workspace_id: string; name: string };
export type ProjectCandidate = { project_id: string; workspace_id: string; name: string };
export type WorkflowCandidate = { workflow_id: string; project_id: string; name: string };
export type PlaceCandidates = {
  workspaces: WorkspaceCandidate[];
  projects: ProjectCandidate[];
  workflows: WorkflowCandidate[];
};
/** `role` is a system role or the key of one of the account's own roles. */
export type PlaceGrantInput = { scope: PlaceScope; id: string; role: string; project_id?: string };
export type ProjectAccessGrants = { grants: PlaceGrant[]; limitedUserIds: ReadonlySet<string> };

export const projectAccessQueryKeys = {
  all: (base: string) => ["scoped-roles", base] as const,
  grants: (base: string, userId = "") => ["scoped-roles", base, "grants", userId] as const,
  candidates: (base: string) => ["scoped-roles", base, "candidates"] as const,
  roles: (base: string) => ["scoped-roles", base, "roles"] as const,
};

function userGrantsPath(base: string, userId: string): string {
  return `${base}/users/${encodeURIComponent(userId)}/grants`;
}

function list<T>(value: unknown): T[] {
  return Array.isArray(value) ? (value as T[]) : [];
}

/**
 * The account's grants, or one person's. A person is limited when the server
 * lists them as limited or holds a grant for them: a limit whose places were all
 * deleted still limits, so it is listed without grants.
 */
export async function fetchProjectGrants(base: string, userId = ""): Promise<ProjectAccessGrants> {
  const query = userId ? `?${new URLSearchParams({ user_id: userId }).toString()}` : "";
  const response = await fetchJson<{ grants?: PlaceGrant[]; limited_user_ids?: string[] }>(`${base}/grants${query}`, { method: "GET" });
  const grants = list<PlaceGrant>(response?.grants);
  const limited = new Set<string>(list<string>(response?.limited_user_ids).map(String));
  for (const grant of grants) if (grant.user_id) limited.add(grant.user_id);
  return { grants, limitedUserIds: limited };
}

export async function fetchPlaceCandidates(base: string): Promise<PlaceCandidates> {
  const response = await fetchJson<Partial<PlaceCandidates>>(`${base}/candidates`, { method: "GET" });
  return {
    workspaces: list<WorkspaceCandidate>(response?.workspaces),
    projects: list<ProjectCandidate>(response?.projects),
    workflows: list<WorkflowCandidate>(response?.workflows),
  };
}

export async function limitUserToPlaces(base: string, userId: string, grants: ReadonlyArray<PlaceGrantInput>): Promise<void> {
  await fetchJson(userGrantsPath(base, userId), { method: "PUT", body: JSON.stringify({ grants }) });
}

export async function liftUserProjectLimit(base: string, userId: string): Promise<void> {
  await fetchJson(userGrantsPath(base, userId), { method: "DELETE" });
}

/** The account's roles, what a role may hold and the presets; empty lists when absent. */
export async function fetchPlaceRoles(base: string): Promise<PlaceRolesData> {
  const response = await fetchJson<Partial<PlaceRolesData>>(`${base}/roles`, { method: "GET" });
  return {
    roles: list<PlaceRole>(response?.roles),
    permissions: list<PlacePermission>(response?.permissions),
    presets: list<PlaceRolePreset>(response?.presets),
  };
}

function rolePath(base: string, key: string): string {
  return `${base}/roles/${encodeURIComponent(key)}`;
}

/** A new role from a preset (an editable copy, named in `locale`) or from scratch. */
export async function createPlaceRole(
  base: string,
  body: { preset: string; locale: string } | PlaceRoleInput,
): Promise<PlaceRole | null> {
  const response = await fetchJson<{ role?: PlaceRole }>(`${base}/roles`, { method: "POST", body: JSON.stringify(body) });
  return response?.role ?? null;
}

export async function updatePlaceRole(base: string, key: string, body: PlaceRoleInput): Promise<void> {
  await fetchJson(rolePath(base, key), { method: "PUT", body: JSON.stringify(body) });
}

export async function deletePlaceRole(base: string, key: string): Promise<void> {
  await fetchJson(rolePath(base, key), { method: "DELETE" });
}

import { fetchJson } from "@/lib/http/client";
import type { CatalogSecret } from "@/pages/registry/secrets/api";

/**
 * A project's own stored secrets (ADR 0076 §8c): names and use only, never a value.
 * Listing needs `secrets.read`; creating, replacing and deleting need
 * `secrets.project.manage` in the project, which a role of a place may hold.
 */
export type ProjectSecret = CatalogSecret & { project_id?: string };

export function projectSecretsQueryKey(projectId: string) {
  return ["secrets", "project", projectId] as const;
}

function secretsPath(projectId: string): string {
  return `/api/projects/${encodeURIComponent(projectId)}/secrets`;
}

export async function fetchProjectSecrets(projectId: string): Promise<ProjectSecret[]> {
  const payload = await fetchJson<{ secrets?: ProjectSecret[] }>(secretsPath(projectId));
  return Array.isArray(payload?.secrets) ? payload.secrets : [];
}

export async function createProjectSecret(
  projectId: string,
  payload: { name: string; description: string; value: string },
): Promise<ProjectSecret> {
  return fetchJson<ProjectSecret>(secretsPath(projectId), { method: "POST", body: JSON.stringify(payload) });
}

export async function replaceProjectSecretValue(projectId: string, secretId: string, value: string): Promise<ProjectSecret> {
  return fetchJson<ProjectSecret>(`${secretsPath(projectId)}/${encodeURIComponent(secretId)}/value`, {
    method: "PUT",
    body: JSON.stringify({ value }),
  });
}

export async function deleteProjectSecret(projectId: string, secretId: string): Promise<unknown> {
  return fetchJson<unknown>(`${secretsPath(projectId)}/${encodeURIComponent(secretId)}`, { method: "DELETE" });
}

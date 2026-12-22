import type { DatasetQueryVersion } from "@/pages/registry/datasets/api";

export type SavedQueryRow = Record<string, unknown>;

export function savedNumber(value: unknown): number | null {
  const number = Number(value);
  return Number.isInteger(number) && number > 0 ? number : null;
}

/**
 * The version a step gets when its author picks a query: the newest approved one, or the
 * newest one while none is approved. A query of an extension follows its release instead.
 */
export function versionForStep(query: SavedQueryRow | undefined): number | undefined {
  if (!query || query.versioned_by === "extension") return undefined;
  return savedNumber(query.approved_version) ?? savedNumber(query.version) ?? undefined;
}

/** Whether the step runs an older version, whose details the list of queries does not carry. */
export function olderStepVersion(query: SavedQueryRow, stepVersion: unknown): boolean {
  const version = savedNumber(stepVersion);
  const latest = savedNumber(query.version);
  return Boolean(query.query_template_id && version && latest && version !== latest);
}

/** The approval and the parameters of the version the step runs. */
export function stepQueryVersion(
  query: SavedQueryRow, versions: DatasetQueryVersion[] | undefined, stepVersion: unknown,
): { approved: boolean | undefined; paramsSchema: Record<string, unknown> | undefined } {
  const version = savedNumber(stepVersion);
  if (!version) return { approved: undefined, paramsSchema: undefined };
  if (!olderStepVersion(query, stepVersion)) {
    return { approved: typeof query.approved === "boolean" ? query.approved : undefined, paramsSchema: undefined };
  }
  const row = versions?.find((item) => item.version === version);
  return { approved: row?.approved, paramsSchema: row?.params_schema_jsonb };
}

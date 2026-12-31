import { HttpError } from "@/lib/http/errors";
import type { I18nContextValue } from "@/lib/i18n/context";
import { stringFromUnknownValue } from "@/lib/utils/unknown-values";

/** One object the server named in an id or name conflict; only objects the caller may see. */
export type RegistryConflictMatch = {
  id: string;
  display_name: string;
  enabled: boolean;
  usedBy: Array<{ entity_type: string; id: string; display_name: string }>;
};

/** The 409 an agent, skill or workflow writer returns for a taken id or display name. */
export type RegistryConflict = {
  code: "registry_id_conflict" | "registry_name_conflict";
  matches: RegistryConflictMatch[];
  suggestedDisplayName: string;
  suggestedId: string;
};

function recordOrNull(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function recordList(value: unknown): Array<Record<string, unknown>> {
  return Array.isArray(value)
    ? value.map(recordOrNull).filter((item): item is Record<string, unknown> => item !== null)
    : [];
}

/** The structured conflict in a failed write, or null for any other failure. */
export function registryConflictFromError(error: unknown): RegistryConflict | null {
  if (!(error instanceof HttpError) || error.status !== 409) return null;
  const detail = recordOrNull(recordOrNull(error.payload)?.detail);
  const code = detail?.code;
  if (!detail || (code !== "registry_id_conflict" && code !== "registry_name_conflict")) return null;
  return {
    code,
    matches: recordList(detail.matches).map((match) => ({
      id: stringFromUnknownValue(match.id),
      display_name: stringFromUnknownValue(match.display_name),
      enabled: match.enabled === true,
      usedBy: recordList(match.used_by).map((row) => ({
        entity_type: stringFromUnknownValue(row.entity_type),
        id: stringFromUnknownValue(row.id),
        display_name: stringFromUnknownValue(row.display_name),
      })),
    })),
    suggestedDisplayName: stringFromUnknownValue(detail.suggested_display_name),
    suggestedId: stringFromUnknownValue(detail.suggested_id),
  };
}

function dependentLabel(dependent: string, t: I18nContextValue["t"]): string {
  const separator = dependent.indexOf(":");
  const kind = dependent.slice(0, separator);
  const id = dependent.slice(separator + 1);
  if (kind === "agent") return t("react.registry.dependent_agent", "agent {id}", { id });
  if (kind === "workflow_step") return t("react.registry.dependent_workflow_step", "workflow step {id}", { id });
  if (kind === "published_block") return t("react.registry.dependent_published_block", "published block {id}", { id });
  return dependent;
}

/** Why a delete failed; a refusal over dependents names each object that still uses the entry. */
export function registryDeleteErrorMessage(error: unknown, t: I18nContextValue["t"]): string {
  const fallback = t("react.registry.failed_to_delete_entity", "Failed to delete entity.");
  const message = error instanceof Error ? error.message : fallback;
  if (!(error instanceof HttpError) || error.status !== 409) return message;
  const detail = recordOrNull(recordOrNull(error.payload)?.detail);
  if (detail?.error !== "registry_dependency_conflict" || !Array.isArray(detail.dependent_ids)) return message;
  const all = detail.dependent_ids.map((id) => stringFromUnknownValue(id)).filter((id) => id !== "");
  const entityId = stringFromUnknownValue(detail.entity_id);
  // A listed agent's own block follows the agent, so naming both would ask for the same step twice.
  // Any other block still holds the entry by itself: an agent keeps its block after the skill is unassigned.
  const ownBlocks = new Set(
    all
      .filter((id) => id.startsWith("agent:"))
      .map((id) => `published_block:agent.${id.slice("agent:".length)}.${entityId}`),
  );
  const dependents = all.filter((id) => !ownBlocks.has(id));
  if (!dependents.length) return message;
  const names = dependents.map((id) => dependentLabel(id, t));
  if (detail.dependent_ids_truncated === true) names.push("…");
  return t(
    "react.registry.delete_blocked_by_dependents",
    "{name} can’t be deleted because it is still used by: {dependents}. Remove it there first. An agent in Trash counts until it is deleted permanently.",
    { name: entityId, dependents: names.join(", ") },
  );
}

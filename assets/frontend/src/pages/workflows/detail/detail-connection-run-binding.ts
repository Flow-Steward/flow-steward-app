import { listFromUnknown, objectOrEmpty, textOrEmpty } from "@/pages/workflows/detail/detail-helpers";

/** The step's map from a connection's credential field to the input that brings it (ADR 0083). */
export const SECRET_INPUTS_KEY = "secret_inputs"; // pragma: allowlist secret - a binding key, not a value

type CredentialField = { name: string; label: string; runSupplied: boolean };

/** The credential fields of a connection row that a run can supply. */
export function connectionCredentialFields(connection: unknown): CredentialField[] {
  return listFromUnknown(objectOrEmpty(connection).credential_fields)
    .map((row) => ({
      name: textOrEmpty(row.name),
      label: textOrEmpty(row.label) || textOrEmpty(row.name),
      runSupplied: row.run_supplied === true,
    }))
    .filter((field) => Boolean(field.name));
}

function withSecretInputs(binding: Record<string, unknown>, entries: [string, unknown][]): Record<string, unknown> {
  const rest = Object.fromEntries(Object.entries(binding).filter(([key]) => key !== SECRET_INPUTS_KEY));
  return entries.length ? { ...rest, [SECRET_INPUTS_KEY]: Object.fromEntries(entries) } : rest;
}

/** The binding with one credential taken from a workflow input, or from the connection when `input` is empty. */
export function bindingWithRunInput(binding: Record<string, unknown>, field: string, input: string): Record<string, unknown> {
  const others = Object.entries(objectOrEmpty(binding[SECRET_INPUTS_KEY])).filter(([name]) => name !== field);
  return withSecretInputs(binding, input ? [...others, [field, input]] : others);
}

/** The binding for another connection: only the choices that connection has a field for stay. */
export function bindingForConnection(
  binding: Record<string, unknown>,
  connectionId: string,
  connection: unknown,
): Record<string, unknown> {
  const names = new Set(connectionCredentialFields(connection).map((field) => field.name));
  const kept = Object.entries(objectOrEmpty(binding[SECRET_INPUTS_KEY])).filter(([name]) => names.has(name));
  return { ...withSecretInputs(binding, kept), connection_id: connectionId };
}

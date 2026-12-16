import { DsSelect } from "@/components/shared/design-system";
import { useI18n } from "@/lib/i18n/useI18n";
import { listFromUnknown, objectOrEmpty, textOrEmpty } from "@/pages/workflows/detail/detail-helpers";
import type { WorkflowInterfaceFieldDraft } from "@/pages/workflows/detail/detail-interface";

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

/** The binding for another connection: only the choices that connection has a field for stay. */
export function bindingForConnection(
  binding: Record<string, unknown>,
  connectionId: string,
  connection: unknown,
): Record<string, unknown> {
  const { [SECRET_INPUTS_KEY]: mapped, ...rest } = binding;
  const names = new Set(connectionCredentialFields(connection).map((field) => field.name));
  const kept = Object.entries(objectOrEmpty(mapped)).filter(([name]) => names.has(name));
  return {
    ...rest,
    connection_id: connectionId,
    ...(kept.length ? { [SECRET_INPUTS_KEY]: Object.fromEntries(kept) } : {}),
  };
}

type ConnectionRunSecretsProps = Readonly<{
  binding: Record<string, unknown>;
  connection: unknown;
  /** The workflow's input rows on screen, saved and new. */
  inputs: WorkflowInterfaceFieldDraft[];
  onChange: (binding: Record<string, unknown>) => void;
}>;

/**
 * Where each credential of the chosen connection comes from: the connection itself, or
 * a secret input of the workflow, so every run can act in its own account. Shown only
 * when there is something to choose, so an ordinary step keeps its one field.
 */
export function ConnectionRunSecrets({ binding, connection, inputs, onChange }: ConnectionRunSecretsProps) {
  const { t } = useI18n();
  const mapped = objectOrEmpty(binding[SECRET_INPUTS_KEY]);
  // A stored value cannot come from a run, so such an input is not offered.
  const secretInputs = inputs.filter((row) => row.type === "secret" && row.name.trim() && !row.defaultConfigured && !row.catalogSecretId);
  const fields = connectionCredentialFields(connection)
    .filter((field) => secretInputs.length > 0 || field.runSupplied || Boolean(textOrEmpty(mapped[field.name])));
  if (!fields.length) return null;
  const choose = (field: string, input: string) => {
    const { [field]: _previous, ...others } = mapped;
    const next = input ? { ...others, [field]: input } : others;
    const { [SECRET_INPUTS_KEY]: _mapped, ...rest } = binding;
    onChange(Object.keys(next).length ? { ...rest, [SECRET_INPUTS_KEY]: next } : rest);
  };
  return (
    <div className="space-y-2" data-testid="connection-run-secrets">
      {fields.map((field) => {
        const value = textOrEmpty(mapped[field.name]);
        const known = secretInputs.some((row) => row.name === value);
        const missing = Boolean(value) && !known;
        const needsChoice = field.runSupplied && !value;
        const input = secretInputs.find((row) => row.name === value);
        return (
          <div className="block text-xs text-[var(--fs-text-secondary)]" key={field.name}>
            <span>{field.label}</span>
            <DsSelect
              ariaLabel={field.label}
              className="mt-1"
              describedBy={`connection-run-secret-${field.name}`}
              invalid={missing || needsChoice}
              onChange={(next) => choose(field.name, next)}
              value={value}
              options={[
                { value: "", label: field.runSupplied
                  ? t("react.workflows.run_secret_choose_input", "Choose a workflow input")
                  : t("react.workflows.run_secret_saved", "Saved in the connection") },
                ...secretInputs.map((row) => ({
                  value: row.name,
                  label: t("react.workflows.run_secret_from_input", "From the run: {input}", { input: row.label.trim() || row.name }),
                })),
                ...(missing ? [{ value, label: value, disabled: true }] : []),
              ]}
            />
            <p className="fs-field-helper mt-1" id={`connection-run-secret-${field.name}`}>
              {missing
                ? t("react.workflows.run_secret_input_gone", "The input \"{input}\" is not a secret input of this workflow or has a stored value. Choose another one.", { input: value })
                : runSecretHelp(needsChoice, input, field.runSupplied, secretInputs.length > 0, t)}
            </p>
          </div>
        );
      })}
    </div>
  );
}

function runSecretHelp(
  needsChoice: boolean,
  input: WorkflowInterfaceFieldDraft | undefined,
  runSupplied: boolean,
  hasInputs: boolean,
  t: ReturnType<typeof useI18n>["t"],
): string {
  if (needsChoice && !hasInputs) {
    return t("react.workflows.run_secret_add_input", "Each run brings this value. Add a secret input to the workflow first, then choose it here.");
  }
  if (needsChoice) return t("react.workflows.run_secret_needed", "Each run brings this value. Choose the workflow input that carries it.");
  if (!input) return t("react.workflows.run_secret_saved_help", "Every run uses the same account. Choose an input to let each run bring its own.");
  if (input.required || runSupplied) return t("react.workflows.run_secret_required_help", "Every run must bring its own value.");
  return t("react.workflows.run_secret_optional_help", "A run without its own value uses the one saved in the connection. Mark the input as required to prevent that.");
}

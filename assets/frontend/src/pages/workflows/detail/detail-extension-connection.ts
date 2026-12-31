import { objectOrEmpty, textOrEmpty, type SelectOption } from "@/pages/workflows/detail/detail-helpers";
import { fallbackContext, type I18nContextValue } from "@/lib/i18n/context";

export type ExtensionConnectionEligibility = {
  allowed: boolean;
  applicable: boolean;
  guidance: string;
  optionSuffix: string;
};

function stringSet(value: unknown): Set<string> {
  return new Set(
    (Array.isArray(value) ? value : [])
      .map((item) => textOrEmpty(item).trim())
      .filter(Boolean),
  );
}

/**
 * Every connection type an operation declares.
 *
 * Contract V2 has one canonical plural representation for zero, one, or many
 * accepted types.
 */
export function operationConnectionTypeIds(operation: Record<string, unknown>): string[] {
  const plural = operation.connection_type_ids;
  if (Array.isArray(plural)) {
    const values = plural.map((value) => textOrEmpty(value)).filter(Boolean);
    if (values.length) {
      return values;
    }
  }
  return [];
}

export function extensionConnectionEligibility(
  row: Record<string, unknown> | undefined,
  requirements: { connectionTypeIds: string[]; requiredScopes: string[] },
  t: I18nContextValue["t"] = fallbackContext.t,
): ExtensionConnectionEligibility {
  const acceptedTypes = requirements.connectionTypeIds.filter(Boolean);
  if (!acceptedTypes.length) {
    return { allowed: true, applicable: false, guidance: "", optionSuffix: "" };
  }
  if (!row) {
    return { allowed: false, applicable: true, guidance: t("react.workflows.choose_a_project_connection", "Choose a project connection."), optionSuffix: "" };
  }
  const rowType = textOrEmpty(row.connection_type || row.connection_type_id);
  // Membership, not equality: an operation may accept several types, and a
  // project holding a valid connection of the second one showed nothing.
  if (!acceptedTypes.includes(rowType)) {
    return { allowed: false, applicable: true, guidance: t("react.workflows.choose_a_compatible_project_connection", "Choose a compatible project connection."), optionSuffix: t("react.extensions.incompatible", "Incompatible") };
  }
  if (row.enabled === false) {
    return { allowed: false, applicable: true, guidance: t("react.workflows.enable_this_connection_before_using_it", "Enable this connection before using it."), optionSuffix: t("react.registry.disabled", "Disabled") };
  }
  // A connection whose sign-in configuration was removed or is incomplete cannot run.
  if (textOrEmpty(row.credentials_status) === "credentials_unavailable") {
    return { allowed: false, applicable: true, guidance: t("react.extensions.credentials_unavailable_configuration_removed_or_incomplete", "Credentials unavailable: its sign-in configuration was removed or is incomplete."), optionSuffix: t("react.registry.needs_attention", "Needs attention") };
  }
  const oauth = objectOrEmpty(objectOrEmpty(row.connection_config).oauth);
  const lifecycle = textOrEmpty(row.oauth_lifecycle_status || oauth.lifecycle_status).toLowerCase();
  if (lifecycle && !["connected", "verified"].includes(lifecycle)) {
    return { allowed: false, applicable: true, guidance: t("react.workflows.reconnect_this_account_from_the_extension_setup_page", "Reconnect this account from the extension Setup page."), optionSuffix: t("react.workflows.reconnect_required", "Reconnect required") };
  }
  const grantedScopes = stringSet(row.oauth_granted_scopes || oauth.granted_scopes);
  if (requirements.requiredScopes.some((scope) => !grantedScopes.has(scope))) {
    return { allowed: false, applicable: true, guidance: t("react.workflows.reconnect_this_account_and_approve_the_access_required_by_this_action", "Reconnect this account and approve the access required by this action."), optionSuffix: t("react.workflows.additional_access_required", "Additional access required") };
  }
  const health = textOrEmpty(row.health_status).toLowerCase();
  const runtime = textOrEmpty(row.runtime_status).toLowerCase();
  if (
    ["error", "failed", "unavailable"].includes(health) ||
    ["failed", "incompatible", "unavailable"].includes(runtime)
  ) {
    return { allowed: false, applicable: true, guidance: t("react.workflows.resolve_this_connection_in_the_extension_setup_page_before_retrying", "Resolve this connection in the extension Setup page before retrying."), optionSuffix: t("react.registry.needs_attention", "Needs attention") };
  }
  return { allowed: true, applicable: true, guidance: "", optionSuffix: "" };
}

/** The id a connection row is chosen by. */
export function connectionRowId(row: Record<string, unknown>): string {
  return textOrEmpty(row.connection_id || row.connector_install_id || row.extension_install_id);
}

/** One connection as a picker option: its name and account, and why it cannot be chosen now. */
export function connectionSelectOption(
  row: Record<string, unknown>,
  requirements: { connectionTypeIds: string[]; requiredScopes: string[] },
  t: I18nContextValue["t"] = fallbackContext.t,
): SelectOption {
  const eligibility = extensionConnectionEligibility(row, requirements, t);
  const displayName = textOrEmpty(row.display_name || connectionRowId(row))
    || t("react.workflows.display_project_connection", "Project connection");
  const connectedEmail = textOrEmpty(row.connected_email);
  const accountName = connectedEmail && connectedEmail !== displayName
    ? `${displayName} (${connectedEmail})`
    : displayName;
  return {
    value: connectionRowId(row),
    disabled: eligibility.applicable && !eligibility.allowed,
    label: eligibility.optionSuffix ? `${accountName} — ${eligibility.optionSuffix}` : accountName,
  };
}

/** The extension's page where a project connection is added or repaired. */
export function extensionConnectionSetupHref(extensionId: string, projectId: string): string {
  return extensionId && projectId
    ? `/extensions/${encodeURIComponent(extensionId)}?project_id=${encodeURIComponent(projectId)}#installed`
    : "";
}

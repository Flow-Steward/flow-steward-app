import { fallbackContext, type I18nContextValue } from "@/lib/i18n/context";
import { sourceDeclaration } from "@/pages/extensions/extension-locale";
import {
  stringFrom,
  listFromUnknown,
  stringListFromUnknown,
  objectOrEmpty,
  connectionSecretRefs,
  connectionCatalogBindings,
  connectionRunSuppliedFields,
  runSuppliedChoiceKey,
  manifestActionOutcome,
  storedSecretChoiceKey,
} from "@/pages/extensions/extension-manifest-utils";
import { executeExtensionAction } from "@/pages/extensions/api";
import {
  bindConnectionFieldSecret,
  unbindConnectionFieldSecret,
  saveProjectConnectionSecrets,
  updateProjectConnection,
  createProjectConnection,
  startProjectConnectionOAuth,
  deleteProjectConnection,
} from "@/pages/projects/connections/api";
import {
  manifestFieldPath,
  manifestFieldIsSecret,
  manifestFieldValue,
  connectionDataForValues,
  connectionDefaultsForValues,
  manifestFieldVisibleForValues,
  assertPreSaveResultMappingTarget,
  preSaveActionValue,
  buildPreSaveActionPayload,
  validatePreSaveActionResult,
  type PreSaveConfirmationRequest,
  connectionPreSaveActions,
  preSaveActionContext,
  preSaveActionShouldRun,
} from "./connection-form-support";
import { allTrue, choose, anyTrue, catalogLabel } from "./hub-support";
import {
  CREDENTIALS_CONFIGURATION_FIELD,
  borrowedConnectionPaths,
  credentialsConfigurationRequiredMessage,
  type ConnectionCredentialsFrom,
} from "./connection-credentials-from";
import {
  RequiredFieldError,
  PreSaveActionError,
  extensionActionFailureDetail,
  manifestActionSucceeded,
  manifestActionResult,
} from "./manifest-action-support";

type ConnectionSavePreparation = {
  config: Record<string, unknown>;
  configFieldSet: Set<string>;
  data: Record<string, unknown>;
  existing: Record<string, unknown> | undefined;
  existingRefs: Record<string, string>;
  fields: Record<string, unknown>[];
  fieldValues: Record<string, unknown>;
  oauthConnection: boolean;
  secrets: Record<string, string>;
  secretFields: Set<string>;
  selectedId: string;
  /** Credential field → stored secret the person chose; "" stops using one. */
  storedSecretChoices: Record<string, string>;
  /** Credential fields each run brings its own value for; the saved one is not used. */
  runSupplied: string[];
  /** Set when the type takes its credentials from an OAuth configuration. */
  credentialsFrom: ConnectionCredentialsFrom | null;
  /** The OAuth configuration a `credentialsFrom` connection uses. */
  credentialsConfigurationId: string;
};

/** The stored secrets chosen in the form for the visible credential fields. */
function storedSecretChoices(
  fields: Record<string, unknown>[],
  fieldValues: Record<string, unknown>,
  secretFields: Set<string>,
): Record<string, string> {
  const choices: Record<string, string> = {};
  for (const field of fields) {
    const path = manifestFieldPath(field);
    const key = storedSecretChoiceKey(path);
    if (!path || !manifestFieldIsSecret(field, secretFields) || !(key in fieldValues)) continue;
    choices[path] = stringFrom(fieldValues[key]);
  }
  return choices;
}

/** What the form says for the credential fields it shows; a field it does not show keeps its setting. */
function runSuppliedFields(
  fields: Record<string, unknown>[],
  fieldValues: Record<string, unknown>,
  secretFields: Set<string>,
  saved: string[],
): string[] {
  const chosen = new Set(saved);
  for (const field of fields) {
    const path = manifestFieldPath(field);
    const key = runSuppliedChoiceKey(path);
    if (!manifestFieldIsSecret(field, secretFields) || !(key in fieldValues)) continue;
    if (fieldValues[key]) chosen.add(path);
    else chosen.delete(path);
  }
  return [...chosen].sort((left, right) => left.localeCompare(right));
}

function configuredConnectionFields(
  configFields: string[],
  fields: Record<string, unknown>[],
  fieldByPath: Map<string, Record<string, unknown>>,
  secretFields: Set<string>,
): string[] {
  if (configFields.length) return configFields;
  return fields
    .map(manifestFieldPath)
    .filter((path) => {
      const field = fieldByPath.get(path);
      return allTrue([
        Boolean(path),
        !field || !manifestFieldIsSecret(field, secretFields),
        !["display_name", "environment"].includes(path),
      ]);
    });
}

function isEmptyFormValue(value: unknown): boolean {
  return value === undefined || value === null || value === "";
}

/**
 * Write the form's values into the connection config. Only a field the form shows
 * is written: a declared field hidden by `visible_if` keeps its stored value, since
 * its input holds no entry (in edit mode an empty string), and a typed hidden field
 * would then fail the connection schema. A value outside the form's fields is
 * written only when the form supplies one, never as an empty string.
 */
function applyConnectionConfigValues({
  config,
  configuredFields,
  data,
  declaredPaths,
  fields,
  fieldValues,
  secretFields,
}: {
  config: Record<string, unknown>;
  configuredFields: string[];
  data: Record<string, unknown>;
  declaredPaths: Set<string>;
  fields: Record<string, unknown>[];
  fieldValues: Record<string, unknown>;
  secretFields: Set<string>;
}) {
  for (const path of configuredFields) {
    const field = fields.find((item) => manifestFieldPath(item) === path);
    const raw = fieldValues[path] ?? choose(path === "provider", data.provider, undefined);
    if (!field) {
      if (!declaredPaths.has(path) && !isEmptyFormValue(raw)) config[path] = raw;
      continue;
    }
    const value = manifestFieldValue(field, { [path]: raw });
    if (value !== undefined) {
      config[path] = value;
    } else if (raw === "" && !manifestFieldIsSecret(field, secretFields)) {
      delete config[path];
    }
  }
}

function collectConnectionSecrets(
  fields: Record<string, unknown>[],
  fieldValues: Record<string, unknown>,
  secretFields: Set<string>,
  existingRefs: Record<string, string>,
  choices: Record<string, string>,
): Record<string, string> {
  const secrets: Record<string, string> = {};
  for (const field of fields) {
    const path = manifestFieldPath(field);
    if (!manifestFieldIsSecret(field, secretFields)) continue;
    // A chosen stored secret is bound after the save; nothing typed is stored for it.
    if (choices[path]) continue;
    const secretValue = stringFrom(fieldValues[path]);
    if (secretValue) secrets[path] = secretValue;
    if (!existingRefs[path] && secretValue) existingRefs[path] = path;
  }
  return secrets;
}

function validateRequiredConnectionFields({
  config,
  existingRefs,
  fieldByPath,
  fields,
  fieldValues,
  requiredSecretFields,
  secretFields,
  secrets,
  choices,
}: {
  config: Record<string, unknown>;
  existingRefs: Record<string, string>;
  fieldByPath: Map<string, Record<string, unknown>>;
  fields: Record<string, unknown>[];
  fieldValues: Record<string, unknown>;
  requiredSecretFields: Set<string>;
  secretFields: Set<string>;
  secrets: Record<string, string>;
  choices: Record<string, string>;
}, t: I18nContextValue["t"] = fallbackContext.t) {
  for (const field of fields) {
    const path = manifestFieldPath(field);
    if (!field.required && !requiredSecretFields.has(path)) continue;
    const value = fieldValues[path] ?? config[path];
    const configured = Array.isArray(value) ? value.length > 0 : Boolean(stringFrom(value));
    const secretField = manifestFieldIsSecret(field, secretFields);
    // "" in the choices stops using the stored secret: the field then needs a typed value.
    const keepsExisting = Boolean(existingRefs[path]) && choices[path] !== "";
    const hasExistingSecret = allTrue([secretField, anyTrue([keepsExisting, Boolean(choices[path])])]);
    if (!configured && !hasExistingSecret) {
      throw new RequiredFieldError(
        t("react.extensions.display_field_required", "{field} is required.", { field: stringFrom(field.label || path, t("react.extensions.required_field", "Required field")) }),
        path,
      );
    }
  }
  for (const path of requiredSecretFields) {
    if (anyTrue([fieldByPath.has(path), Boolean(existingRefs[path]), Boolean(secrets[path]), Boolean(choices[path])])) continue;
    throw new RequiredFieldError(t("react.extensions.display_field_required", "{field} is required.", { field: path }), path);
  }
}

export function prepareConnectionSave({
  component,
  connectionMatchesCurrentInstall,
  credentialsFromByType = {},
  oauthConnectionTypes,
  projectConnections,
  values,
}: {
  component: Record<string, unknown>;
  connectionMatchesCurrentInstall: (row: Record<string, unknown>) => boolean;
  /** Connection types that take their credentials from an OAuth configuration. */
  credentialsFromByType?: Record<string, ConnectionCredentialsFrom>;
  oauthConnectionTypes: string[];
  projectConnections: unknown;
  values: Record<string, unknown>;
}, t: I18nContextValue["t"] = fallbackContext.t): ConnectionSavePreparation {
  const data = connectionDataForValues(component, values);
  const fieldValues = { ...connectionDefaultsForValues(component, values), ...values };
  const credentialsFrom = credentialsFromByType[stringFrom(data.connection_type)] ?? null;
  // Borrowed values come from the configuration: the form neither shows nor requires them.
  const borrowed = borrowedConnectionPaths(credentialsFrom);
  const declaredFields = listFromUnknown(component.fields);
  const declaredPaths = new Set(declaredFields.map(manifestFieldPath).filter(Boolean));
  const fields = declaredFields.filter((field) =>
    manifestFieldVisibleForValues(field, fieldValues) && !borrowed.has(manifestFieldPath(field)));
  const selectedId = stringFrom(fieldValues.connection_id);
  const rows = Array.isArray(projectConnections) ? projectConnections : [];
  const existing = rows.find((row) => allTrue([
    stringFrom(row.connection_id) === selectedId,
    connectionMatchesCurrentInstall(row),
  ]));
  if (selectedId && !existing) {
    throw new Error(t("react.extensions.this_connection_is_not_available_in_the_current_installed_release", "This connection is not available in the current installed release."));
  }
  const configFields = stringListFromUnknown(data.config_fields).filter((path) => !borrowed.has(path));
  const requiredSecretFields = new Set(
    stringListFromUnknown(data.required_secret_fields).filter((path) => !borrowed.has(path)),
  );
  const secretFields = new Set([...stringListFromUnknown(data.secret_fields), ...requiredSecretFields]);
  const credentialsConfigurationId = credentialsFrom
    ? stringFrom(fieldValues[CREDENTIALS_CONFIGURATION_FIELD])
    : "";
  if (credentialsFrom && !credentialsConfigurationId) {
    throw new RequiredFieldError(credentialsConfigurationRequiredMessage(t), CREDENTIALS_CONFIGURATION_FIELD);
  }
  const config = choose(
    Boolean(existing),
    { ...objectOrEmpty(existing?.connection_config) },
    {},
  );
  const existingRefs = connectionSecretRefs(existing?.secret_refs);
  const fieldByPath = new Map(fields.map((field) => [manifestFieldPath(field), field]));
  const configuredFields = configuredConnectionFields(configFields, fields, fieldByPath, secretFields);
  applyConnectionConfigValues({ config, configuredFields, data, declaredPaths, fields, fieldValues, secretFields });
  const runSupplied = runSuppliedFields(
    fields,
    fieldValues,
    secretFields,
    connectionRunSuppliedFields(existing?.secret_refs),
  );
  // A field each run supplies needs no value here, and none typed earlier is stored.
  const savedFields = fields.filter((field) => !runSupplied.includes(manifestFieldPath(field)));
  for (const path of runSupplied) requiredSecretFields.delete(path);
  const choices = storedSecretChoices(savedFields, fieldValues, secretFields);
  const secrets = collectConnectionSecrets(savedFields, fieldValues, secretFields, existingRefs, choices);
  validateRequiredConnectionFields({
    choices,
    config,
    existingRefs,
    fieldByPath,
    fields: savedFields,
    fieldValues,
    requiredSecretFields,
    secretFields,
    secrets,
  }, t);
  return {
    config,
    configFieldSet: new Set(configFields),
    data,
    existing,
    existingRefs,
    fields,
    fieldValues,
    oauthConnection: oauthConnectionTypes.includes(stringFrom(data.connection_type)),
    secrets,
    secretFields,
    selectedId,
    storedSecretChoices: choices,
    runSupplied,
    credentialsFrom,
    credentialsConfigurationId,
  };
}

function applyPreSaveResultMapping({
  action,
  config,
  configFieldSet,
  fields,
  fieldValues,
  resultContext,
  secretFields,
}: {
  action: Record<string, unknown>;
  config: Record<string, unknown>;
  configFieldSet: Set<string>;
  fields: Record<string, unknown>[];
  fieldValues: Record<string, unknown>;
  resultContext: Record<string, unknown>;
  secretFields: Set<string>;
}, t: I18nContextValue["t"] = fallbackContext.t): Record<string, unknown> | null {
  const resultMapping = objectOrEmpty(action.result_mapping || action.resultMapping);
  let mappedFieldValues: Record<string, unknown> | null = null;
  for (const [targetField, rawSourcePath] of Object.entries(resultMapping)) {
    const sourcePath = stringFrom(rawSourcePath);
    if (!targetField || !sourcePath) continue;
    assertPreSaveResultMappingTarget({ configFields: configFieldSet, fields, secretFields, targetField }, t);
    const directValue = preSaveActionValue(resultContext, sourcePath);
    const value = choose(
      directValue === undefined && !sourcePath.includes("."),
      preSaveActionValue(resultContext, `result.${sourcePath}`),
      directValue,
    );
    if (value === undefined) continue;
    config[targetField] = value;
    mappedFieldValues = { ...(mappedFieldValues || fieldValues), [targetField]: value };
  }
  return mappedFieldValues;
}

async function executeConnectionPreSaveAction({
  action,
  componentId,
  confirmPreSave,
  config,
  configFieldSet,
  context,
  extensionKey,
  fields,
  fieldValues,
  pageId,
  projectId,
  secretFields,
}: {
  action: Record<string, unknown>;
  componentId: string;
  confirmPreSave: (request: PreSaveConfirmationRequest) => Promise<boolean>;
  config: Record<string, unknown>;
  configFieldSet: Set<string>;
  context: Record<string, unknown>;
  extensionKey: string;
  fields: Record<string, unknown>[];
  fieldValues: Record<string, unknown>;
  pageId: string;
  projectId: string;
  secretFields: Set<string>;
}, t: I18nContextValue["t"] = fallbackContext.t): Promise<Record<string, unknown> | null> {
  const actionId = stringFrom(action.action_id || action.actionId);
  const configuredFailure = stringFrom(
    action.failure_message || action.failureMessage,
    t("react.extensions.action_value0_failed", "Action {value0} failed.", { value0: catalogLabel(actionId) }),
  );
  let actionPayload: unknown;
  try {
    actionPayload = await executeExtensionAction(
      extensionKey,
      actionId,
      buildPreSaveActionPayload({ action, componentId, context, pageId, projectId }),
    );
  } catch (error) {
    throw new PreSaveActionError(
      extensionActionFailureDetail(error, t) || configuredFailure,
      action,
    );
  }
  if (!manifestActionSucceeded(actionPayload, t)) {
    const outcome = manifestActionOutcome(actionPayload, t);
    throw new PreSaveActionError(outcome.message || configuredFailure, action);
  }
  const resultContext = {
    ...context,
    response: actionPayload,
    result: manifestActionResult(actionPayload),
  };
  await validatePreSaveActionResult(action, resultContext, confirmPreSave, t);
  return applyPreSaveResultMapping({
    action,
    config,
    configFieldSet,
    fields,
    fieldValues,
    resultContext,
    secretFields,
  }, t);
}

export async function runConnectionPreSaveActions({
  componentId,
  confirmPreSave,
  data,
  extensionKey,
  initialFieldValues,
  pageId,
  preparation,
  projectId,
  reportStatus,
  saveMappedValues,
}: {
  componentId: string;
  confirmPreSave: (request: PreSaveConfirmationRequest) => Promise<boolean>;
  data: Record<string, unknown>;
  extensionKey: string;
  initialFieldValues: Record<string, unknown>;
  pageId: string;
  preparation: ConnectionSavePreparation;
  projectId: string;
  reportStatus: (message: string) => void;
  saveMappedValues: (values: Record<string, unknown>) => void;
}, t: I18nContextValue["t"] = fallbackContext.t): Promise<Record<string, unknown>> {
  let fieldValues = initialFieldValues;
  for (const action of connectionPreSaveActions(data)) {
    const context = preSaveActionContext(data, fieldValues, preparation.config);
    const actionId = stringFrom(action.action_id || action.actionId);
    if (!preSaveActionShouldRun(action, context) || !actionId) continue;
    reportStatus(stringFrom(
      action.status || action.loading_message || action.loadingMessage,
      t("react.extensions.running_value0", "Running {value0}...", { value0: catalogLabel(actionId) }),
    ));
    const mappedFieldValues = await executeConnectionPreSaveAction({
      action,
      componentId,
      confirmPreSave,
      config: preparation.config,
      configFieldSet: preparation.configFieldSet,
      context,
      extensionKey,
      fields: preparation.fields,
      fieldValues,
      pageId,
      projectId,
      secretFields: preparation.secretFields,
    }, t);
    if (!mappedFieldValues) continue;
    fieldValues = mappedFieldValues;
    saveMappedValues(fieldValues);
  }
  return fieldValues;
}

export function connectionPayloadForSave({
  component,
  extensionInstallId,
  extensionKey,
  fieldValues,
  preparation,
}: {
  component: Record<string, unknown>;
  extensionInstallId: string;
  extensionKey: string;
  fieldValues: Record<string, unknown>;
  preparation: ConnectionSavePreparation;
}): Record<string, unknown> {
  return {
    connection_kind: stringFrom(preparation.data.connection_kind, "extension"),
    // The stored name is the declaration's own title, never a translation of it.
    display_name: stringFrom(
      fieldValues.display_name || sourceDeclaration(component).title || extensionKey,
    ),
    enabled: choose(Boolean(preparation.existing), preparation.existing?.enabled !== false, false),
    connection_type: stringFrom(preparation.data.connection_type),
    environment: stringFrom(fieldValues.environment),
    extension_id: extensionKey,
    ...choose(Boolean(extensionInstallId), { extension_install_id: extensionInstallId }, {}),
    connection_config: preparation.config,
    secret_refs: connectionSecretRefsForSave(preparation),
    tags: stringListFromUnknown(preparation.data.tags),
    ...credentialsConfigurationForSave(preparation),
  };
}

/**
 * A new connection names the OAuth configuration it borrows its credentials
 * from; an existing one only when the form switched to another.
 */
function credentialsConfigurationForSave(preparation: ConnectionSavePreparation): Record<string, string> {
  const configurationId = preparation.credentialsConfigurationId;
  if (!preparation.credentialsFrom || !configurationId) return {};
  const linked = stringFrom(preparation.existing?.credentials_configuration_id);
  return preparation.existing && linked === configurationId
    ? {}
    : { [CREDENTIALS_CONFIGURATION_FIELD]: configurationId };
}

/**
 * A new connection carries the stored secrets chosen for it, so the platform checks
 * its required secrets with them and binds them as it creates the connection. An
 * existing connection changes its bindings through the secret catalog instead.
 */
function connectionSecretRefsForSave(preparation: ConnectionSavePreparation): Record<string, unknown> {
  const catalog = Object.fromEntries(
    Object.entries(preparation.storedSecretChoices).filter(([, secretId]) => Boolean(secretId)),
  );
  const expected = connectionRunSuppliedFields(preparation.existing?.secret_refs);
  return {
    refs: preparation.existingRefs,
    ...choose(!preparation.existing && Object.keys(catalog).length > 0, { catalog }, {}),
    // Sent only when it says something: an empty list clears an earlier choice.
    ...choose(
      preparation.runSupplied.length > 0 || expected.length > 0,
      { run_supplied: preparation.runSupplied },
      {},
    ),
  };
}

async function saveConnectionSecretsWhenPresent(
  projectId: string,
  connectionId: string,
  secrets: Record<string, string>,
) {
  if (!Object.keys(secrets).length) return;
  await saveProjectConnectionSecrets(projectId, connectionId, secrets);
}

/**
 * Stop using the stored secrets the person replaced with "type a value instead". Runs
 * before the typed values are saved: a value typed into a field that still uses a
 * stored secret would replace that secret's value everywhere it is used.
 */
async function releaseStoredSecretChoices(projectId: string, preparation: ConnectionSavePreparation) {
  const bound = connectionCatalogBindings(preparation.existing?.secret_refs);
  for (const [field, secretId] of Object.entries(preparation.storedSecretChoices)) {
    if (!secretId && bound[field]) await unbindConnectionFieldSecret(projectId, preparation.selectedId, field);
  }
}

/** Bind the stored secrets chosen in the form, one request per changed field. */
async function applyStoredSecretChoices(
  projectId: string,
  connectionId: string,
  preparation: ConnectionSavePreparation,
) {
  const bound = connectionCatalogBindings(preparation.existing?.secret_refs);
  for (const [field, secretId] of Object.entries(preparation.storedSecretChoices)) {
    if (secretId && secretId !== bound[field]) {
      await bindConnectionFieldSecret(projectId, connectionId, field, secretId);
    }
  }
}

export async function persistPreparedConnection({
  onAuthorization,
  onConnectionCreated,
  onOAuthStart,
  payload,
  preparation,
  projectId,
  returnPath,
}: {
  onAuthorization: (payload: Record<string, unknown>) => void;
  onConnectionCreated: (connectionId: string) => void;
  onOAuthStart: () => void;
  payload: Record<string, unknown>;
  preparation: ConnectionSavePreparation;
  projectId: string;
  returnPath: string;
}, t: I18nContextValue["t"] = fallbackContext.t): Promise<string> {
  if (preparation.existing) {
    await updateProjectConnection(projectId, preparation.selectedId, payload);
    await releaseStoredSecretChoices(projectId, preparation);
    await saveConnectionSecretsWhenPresent(projectId, preparation.selectedId, preparation.secrets);
    await applyStoredSecretChoices(projectId, preparation.selectedId, preparation);
    return preparation.selectedId;
  }
  const created = await createProjectConnection(projectId, payload);
  const connectionId = stringFrom(created.connection_id);
  if (!connectionId) throw new Error(t("react.extensions.connection_was_created_without_a_connection_id", "Connection was created without a connection id."));
  onConnectionCreated(connectionId);
  // The stored secrets chosen in the form were bound by the create itself.
  await saveConnectionSecretsWhenPresent(projectId, connectionId, preparation.secrets);
  await updateProjectConnection(projectId, connectionId, { enabled: true });
  const oauthIntent = stringFrom(preparation.data.oauth_intent);
  if (preparation.oauthConnection && oauthIntent) {
    onOAuthStart();
    const oauthPayload = await startProjectConnectionOAuth(
      projectId,
      connectionId,
      { intent: oauthIntent, return_path: returnPath },
    );
    onAuthorization(oauthPayload);
  }
  return connectionId;
}

export async function recoverFailedConnectionSave({
  connectionId,
  oauthStartAttempted,
  projectId,
  refetch,
}: {
  connectionId: string;
  oauthStartAttempted: boolean;
  projectId: string;
  refetch: () => Promise<unknown>;
}) {
  if (!connectionId) return;
  if (oauthStartAttempted) {
    await refetch();
    return;
  }
  await deleteProjectConnection(projectId, connectionId).catch(() => undefined);
}

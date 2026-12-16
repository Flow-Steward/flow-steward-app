import {
  ExternalResourcePicker,
  type ExternalResourcePickerHostDeclaration,
} from "@/components/extensions/external-resource-picker";
import { createExternalResourcePickerBridge } from "@/components/extensions/external-resource-picker-bridge";
import { fallbackContext, type I18nContextValue } from "@/lib/i18n/context";
import { columnIdentity, sourceDeclaration } from "@/pages/extensions/extension-locale";
import {
  actionVisibleForRow,
  badgeTone,
  componentQueryParamsForComponent,
  connectionCatalogBindings,
  connectionSecretRefs,
  deriveHealthStatusFromChecks,
  formatGridValue,
  listFromUnknown,
  manifestQueryValues,
  stringListFromUnknown,
  objectOrEmpty,
  storedSecretChoiceKey,
  connectionRunSuppliedFields,
  runSuppliedChoiceKey,
  stringFrom,
  valueAtPath,
  visibleIfRows,
  type ManifestAction,
} from "@/pages/extensions/extension-manifest-utils";
import { renderMarkdownBlocks } from "@/pages/extensions/extension-markdown";
import { GridCellLink, GridFilters, GridRow } from "@/pages/extensions/extension-grid-controls";
import { gridColumnLink } from "@/pages/extensions/extension-grid-links";
import { ChevronRight } from "lucide-react";
import type { ReactNode } from "react";

import { DsAlert, DsBadge, DsFormSelect } from "@/components/shared/design-system";
import { Button } from "@/components/ui/button";
import "@/pages/extensions/extension-manifest.css";

import { ExtensionCallbackSetup } from "./extension-callback-setup";
import { renderConnectionRow } from "./extension-manifest-connections";
import { isSystemEmailSenderLocked } from "./system-email-sender";
import { SystemEmailSenderNotice } from "./system-email-sender-notice";
import { ConnectionStoredSecretField } from "./extension-connection-secret-catalog";
import { connectionDataForValues, manifestFieldIsSecret, manifestFieldPath } from "./connection-form-support";
import { manifestFieldControlId, manifestFieldName, renderManifestField } from "./extension-manifest-fields";
import {
  CREDENTIALS_CONFIGURATION_FIELD,
  borrowedConnectionPaths,
  chosenCredentialsConfigurationId,
  type CredentialsConfigurationOptions,
} from "./connection-credentials-from";
import {
  connectionSaveLabel,
  connectionSelectedType,
  connectionTypeField,
  connectionTypeVariants,
  connectionVariantData,
  extensionBrowserAssetUrl,
  fieldVisibleForValues,
  firstPopulatedItems,
  manifestActionBusy,
  manifestActionKey,
  manifestFormActions,
  manifestSummaryEntries,
  platformText,
  pressManifestAction,
  type ManifestRenderContext,
} from "./extension-manifest-render-model";

/**
 * The select for the OAuth configuration a `credentials_from` connection signs in
 * with. Without a configuration yet, it says so and points to the provider setup.
 */
function renderCredentialsConfigurationField({
  componentId,
  invalidFieldPath,
  invalidMessage,
  onChange,
  onOpenSetup,
  options,
  t,
  value,
}: Readonly<{
  componentId: string;
  invalidFieldPath: string;
  invalidMessage: string;
  onChange: (configurationId: string) => void;
  onOpenSetup?: (setupPageId: string) => void;
  options: CredentialsConfigurationOptions | undefined;
  t: I18nContextValue["t"];
  value: string;
}>) {
  const label = t("react.extensions.sign_in_configuration", "Sign-in configuration");
  const controlId = manifestFieldControlId(componentId, CREDENTIALS_CONFIGURATION_FIELD);
  const helpId = `${controlId}-help`;
  const errorId = `${controlId}-error`;
  const isInvalid = invalidFieldPath === CREDENTIALS_CONFIGURATION_FIELD;
  const configurations = options?.configurations ?? [];
  const setupPageId = options?.setupPageId ?? "";
  if (options?.status === "error") {
    return (
      <div className="fs-field" key={CREDENTIALS_CONFIGURATION_FIELD}>
        <p className="fs-field-helper error" role="alert">{t("react.extensions.configurations_could_not_be_loaded_try_again", "Configurations could not be loaded. Try again.")}</p>
        {options.retry ? (
          <button className="fs-button sm" onClick={options.retry} type="button">{t("react.extensions.retry_loading_configurations", "Retry loading configurations")}</button>
        ) : null}
      </div>
    );
  }
  if (options?.status === "ready" && !configurations.length) {
    return (
      <div className="fs-field" key={CREDENTIALS_CONFIGURATION_FIELD}>
        <DsAlert title={t("react.extensions.no_sign_in_configuration_yet", "No sign-in configuration yet")} tone="warning">
          <p>{t("react.extensions.this_connection_takes_its_credentials_from_a_sign_in_configuration_set_one_up_first", "This connection takes its credentials from a sign-in configuration. Set one up in the provider setup first, then come back to create the connection.")}</p>
          {setupPageId && onOpenSetup ? (
            <button className="fs-button sm" onClick={() => onOpenSetup(setupPageId)} type="button">{t("react.extensions.open_provider_setup", "Open provider setup")}</button>
          ) : null}
        </DsAlert>
        {isInvalid && invalidMessage ? <span className="fs-field-helper error" id={errorId}>{invalidMessage}</span> : null}
      </div>
    );
  }
  const describedBy = [isInvalid ? errorId : "", helpId].filter(Boolean).join(" ");
  return (
    <div className="fs-field" key={CREDENTIALS_CONFIGURATION_FIELD}>
      <span className="fs-required-label">
        <label className="fs-field-label" htmlFor={controlId}>{label}</label>
        <span aria-hidden="true" className="fs-required">*</span>
      </span>
      <DsFormSelect
        ariaLabel={label}
        describedBy={describedBy}
        disabled={options?.status !== "ready"}
        id={controlId}
        invalid={isInvalid}
        name={CREDENTIALS_CONFIGURATION_FIELD}
        onChange={onChange}
        options={configurations.map((configuration) => ({
          value: configuration.configuration_id,
          label: configuration.status === "incomplete"
            ? t("react.extensions.value0_incomplete", "{value0} (incomplete)", { value0: configuration.display_name || configuration.configuration_id })
            : configuration.display_name || configuration.configuration_id,
        }))}
        placeholder={options?.status === "ready"
          ? t("react.extensions.choose_a_sign_in_configuration", "Choose a sign-in configuration")
          : t("react.extensions.loading_configurations", "Loading configurations…")}
        required
        value={value}
      />
      {isInvalid && invalidMessage ? <span className="fs-field-helper error" id={errorId}>{invalidMessage}</span> : null}
      <span className="fs-field-helper" id={helpId}>
        {t("react.extensions.the_connection_signs_in_as_the_application_with_this_configuration_s_values", "The connection signs in as the application with this configuration's values; they are not entered here.")}
      </span>
    </div>
  );
}

export function renderManifestComponent(
  component: Record<string, unknown>,
  context: ManifestRenderContext, t: I18nContextValue["t"] = fallbackContext.t
) {
  const type = stringFrom(component.type || "section");
  const componentId = stringFrom(component.component_id || component.id || component.key || type);
  const title = stringFrom(component.title || component.label || componentId || type);
  const sourceComponent = sourceDeclaration(component);
  // React keys follow the declaration, so a language switch never remounts a block.
  const blockKey = stringFrom(
    sourceComponent.component_id || sourceComponent.title || sourceComponent.label || componentId || type,
  );
  const uiSchema = objectOrEmpty(component.ui_schema);
  const queryPayload = objectOrEmpty(context.componentQueryData[componentId]);
  const queryValues = manifestQueryValues(queryPayload);
  const values = objectOrEmpty(
    context.formValuesByComponent[componentId] || queryValues || component.values,
  );
  const queryResult = objectOrEmpty(queryPayload.result || queryPayload);
  const componentErrorEntry = context.componentErrors[componentId];
  const componentError = stringFrom(componentErrorEntry?.message);
  const invalidFieldPath = stringFrom(componentErrorEntry?.fieldPath);
  // A message shown beside the offending control does not also belong at the top
  // of the form: the same sentence twice reads as two separate problems.
  const componentAlert = (rendered: Array<Record<string, unknown>>) =>
    invalidFieldPath && rendered.some((field) => manifestFieldName(field) === invalidFieldPath)
      ? ""
      : componentError;
  const summaryEntries = manifestSummaryEntries(queryResult.summary || queryPayload.summary);

  function renderExternalResourcePicker() {
    const data = objectOrEmpty(component.data);
    const targetComponentId = stringFrom(data.target_component_id);
    try {
      const declaration = data as unknown as ExternalResourcePickerHostDeclaration;
      const executeBootstrap = (actionId: string) =>
        context.onExternalResourcePickerBootstrap(actionId, component);
      const bridge = context.externalResourcePickerBridgeFactory
        ? context.externalResourcePickerBridgeFactory(declaration, executeBootstrap)
        : createExternalResourcePickerBridge(declaration, {
            executeBootstrap,
            resolveAssetScript: (assetRef) => extensionBrowserAssetUrl({
              extensionId: context.extensionId,
              extensionInstallId: context.extensionInstallId,
              extensionReleaseId: context.extensionReleaseId,
              extensionDescriptorSha256: context.extensionDescriptorSha256,
              projectId: context.projectId,
              assetRef,
            }),
          });
      return (
        <ExternalResourcePicker
          bridge={bridge}
          declaration={declaration}
          disabled={context.busy || !targetComponentId}
          onSelection={(rows) => {
            const selection = rows[0] || {};
            for (const [fieldName, value] of Object.entries(selection)) {
              context.onFieldChange(targetComponentId, fieldName, value);
            }
          }}
        />
      );
    } catch {
      return (
        <DsAlert title={stringFrom(data.error_message, t("react.extensions.selection_could_not_be_applied_try_again", "Selection could not be applied. Try again."))} tone="danger" />
      );
    }
  }

  function sectionFieldIds(section: Record<string, unknown>) {
    return stringListFromUnknown(section.field_ids);
  }

  function sectionFieldId(field: Record<string, unknown>) {
    return stringFrom(field.field_id || field.id || field.path);
  }

  function renderFieldSections(
    sections: Array<Record<string, unknown>>,
    fields: Array<Record<string, unknown>>,
    renderField: (field: Record<string, unknown>) => ReactNode,
  ) {
    return sections.map((section) => {
      const fieldIds = sectionFieldIds(section);
      const sectionFields = fields.filter((field) => fieldIds.includes(sectionFieldId(field)));
      const declaration = sourceDeclaration(section);
      const title = stringFrom(section.title || t("react.registry.section", "Section"));
      return (
        <div className="fs-manifest-inset" key={stringFrom(declaration.section_id || declaration.title)} role="group" aria-label={title}>
          <div>
            <p className="fs-manifest-section-title">{title}</p>
            {stringFrom(section.description) ? <p className="fs-manifest-description">{stringFrom(section.description)}</p> : null}
          </div>
          <div className="fs-manifest-fields">{sectionFields.map(renderField)}</div>
        </div>
      );
    });
  }

  function renderForm() {
    const fields = listFromUnknown(uiSchema.fields);
    const sections = listFromUnknown(uiSchema.sections);
    const formAlert = componentAlert([
      ...fields,
      ...sections.flatMap((section) => listFromUnknown(objectOrEmpty(section).fields)),
    ]);
    const renderField = (field: Record<string, unknown>) => renderManifestField({
      componentId,
      field,
      values,
      onFieldChange: (fieldName, nextValue) => context.onFieldChange(componentId, fieldName, nextValue),
      invalidFieldPath,
      invalidMessage: componentError,
      t,
    });
    return (
      <form
        className="fs-manifest-block"
        key={blockKey}
        onSubmit={(event) => event.preventDefault()}
      >
        <div>
          <p className="fs-manifest-title">{title}</p>
          {stringFrom(uiSchema.description || component.description) ? (
            <p className="fs-manifest-description">{stringFrom(uiSchema.description || component.description)}</p>
          ) : null}
        </div>
        {formAlert ? <DsAlert title={formAlert} tone="danger" /> : null}
        {summaryEntries.length ? (
          <dl className="fs-manifest-summary">
            {summaryEntries.map((entry) => (
              <div key={`${entry.label}:${entry.value}`}>
                <dt>{entry.label}:</dt>
                <dd>{entry.value}</dd>
              </div>
            ))}
          </dl>
        ) : null}
        {sections.length
          ? renderFieldSections(sections, fields, renderField)
          : <div className="fs-manifest-fields">{fields.map(renderField)}</div>}
        <div className="fs-manifest-actions">
          {manifestFormActions(component, t).map((action, index) => {
            const actionKey = manifestActionKey("action", componentId, action.kind, action.actionId || action.queryId);
            return (
              <Button
                busy={manifestActionBusy(context, actionKey)}
                busyLabel={t("react.workflows.running", "Running…")}
                key={`${action.kind}:${action.actionId || action.queryId}`}
                onClick={(event) => {
                  const form = event.currentTarget.form;
                  pressManifestAction(context, actionKey, () => context.onManifestAction(action, form, component));
                }}
                size="sm"
                type="button"
                variant={index === 0 ? "primary" : "secondary"}
              >
                {action.label}
              </Button>
            );
          })}
        </div>
      </form>
    );
  }

  function renderConnectionForm() {
    const feedback = context.connectionSaveFeedback?.[componentId];
    const data = objectOrEmpty(component.data);
    if ((context.oauthConnectionProviderIds || []).includes(stringFrom(data.oauth_provider_id))) {
      return null;
    }
    const fields = listFromUnknown(component.fields);
    const defaults = objectOrEmpty(component.defaults);
    const selectedConnectionType = connectionSelectedType(data, defaults, values);
    const selectedVariant = connectionVariantData(data, selectedConnectionType);
    const variantDefaults = objectOrEmpty(selectedVariant.defaults);
    const effectiveValues = {
      ...defaults,
      ...variantDefaults,
      ...values,
      ...(connectionTypeField(data) ? { [connectionTypeField(data)]: selectedConnectionType } : {}),
    };
    const connectionType = stringFrom(
      selectedVariant.connection_type || selectedConnectionType || data.connection_type || component.connection_type,
    );
    // A type that borrows its credentials shows only its own fields, plus the
    // choice of the configuration it borrows them from.
    const credentialsFrom = context.connectionCredentialsFrom?.[connectionType] ?? null;
    const borrowedPaths = borrowedConnectionPaths(credentialsFrom);
    const credentialsOptions = credentialsFrom
      ? context.credentialsConfigurations?.[credentialsFrom.oauthProviderId]
      : undefined;
    if (credentialsFrom) {
      effectiveValues[CREDENTIALS_CONFIGURATION_FIELD] = chosenCredentialsConfigurationId(
        values,
        credentialsOptions?.configurations ?? [],
      );
    }
    const activeFields = fields.filter((field) =>
      fieldVisibleForValues(field, effectiveValues) && !borrowedPaths.has(manifestFieldPath(field)));
    const alertFields = credentialsFrom
      ? [...activeFields, { path: CREDENTIALS_CONFIGURATION_FIELD }]
      : activeFields;
    const effectiveData = {
      ...data,
      ...selectedVariant,
      connection_type: connectionType,
    };
    const oauthConnection = context.oauthConnectionTypes.includes(connectionType);
    const connectIntent = stringFrom(data.oauth_intent);
    const reconnectIntent = stringFrom(data.reconnect_intent, connectIntent);
    const accountLabelText = stringFrom(data.account_label, t("react.extensions.account", "account"));
    const variantKeys = Object.keys(connectionTypeVariants(data));
    const rows = context.projectConnections.filter((row) => {
      const extensionId = stringFrom(row.extension_id);
      const extensionInstallId = stringFrom(row.extension_install_id);
      const rowType = stringFrom(row.connection_type);
      return (
        extensionId === context.extensionId
        && (!context.extensionInstallId || extensionInstallId === context.extensionInstallId)
        && (
          variantKeys.length
            ? variantKeys.includes(rowType) || rowType === connectionType
            : !connectionType || rowType === connectionType
        )
      );
    });
    const selectedId = stringFrom(values.connection_id);
    const selectedRow = rows.find((row) => stringFrom(row.connection_id) === selectedId);
    // The system email sender is read-only to anyone but a platform administrator.
    const selectedLocked = isSystemEmailSenderLocked(selectedRow);
    const savedSecretPaths = new Set(
      Object.keys(connectionSecretRefs(objectOrEmpty(selectedRow).secret_refs)),
    );
    // The same secret field list the save path uses, so a field offers a stored
    // secret exactly when its typed value would be saved as one.
    const saveData = connectionDataForValues(component, effectiveValues);
    const secretFieldPaths = new Set([
      ...stringListFromUnknown(saveData.secret_fields),
      ...stringListFromUnknown(saveData.required_secret_fields),
    ]);
    const sections = listFromUnknown(uiSchema.sections);
    const groupedFieldIds = new Set(sections.flatMap(sectionFieldIds));
    const ungroupedFields = activeFields.filter((field) => !groupedFieldIds.has(sectionFieldId(field)));
    const renderField = (field: Record<string, unknown>) => {
      const rendered = renderManifestField({
        componentId,
        field,
        values: effectiveValues,
        onFieldChange: (fieldName, nextValue) => context.onFieldChange(componentId, fieldName, nextValue),
        invalidFieldPath,
        invalidMessage: componentError,
        savedSecretPaths,
        t,
      });
      const fieldPath = manifestFieldPath(field);
      // OAuth grant values belong to the platform, never to the catalog.
      if (oauthConnection || !fieldPath || !manifestFieldIsSecret(field, secretFieldPaths)) return rendered;
      const choiceKey = storedSecretChoiceKey(fieldPath);
      const runSuppliedKey = runSuppliedChoiceKey(fieldPath);
      return (
        <ConnectionStoredSecretField
          boundSecretId={connectionCatalogBindings(objectOrEmpty(selectedRow).secret_refs)[fieldPath] ?? ""}
          choice={choiceKey in effectiveValues ? stringFrom(effectiveValues[choiceKey]) : undefined}
          field={fieldPath}
          fieldLabel={stringFrom(field.label || fieldPath)}
          key={`${fieldPath}-with-catalog`}
          onChoose={(secretId) => context.onFieldChange(componentId, choiceKey, secretId)}
          onRunSuppliedChange={(next) => context.onFieldChange(componentId, runSuppliedKey, next)}
          runSupplied={runSuppliedKey in effectiveValues
            ? Boolean(effectiveValues[runSuppliedKey])
            : connectionRunSuppliedFields(objectOrEmpty(selectedRow).secret_refs).includes(fieldPath)}
        >
          {rendered}
        </ConnectionStoredSecretField>
      );
    };
    return (
      <div className="fs-manifest-block" key={componentId}>
        <div className="fs-manifest-head">
          <div>
            <p className="fs-manifest-title">{title}</p>
            {stringFrom(component.description) ? <p className="fs-manifest-description">{stringFrom(component.description)}</p> : null}
          </div>
          <span className="fs-manifest-meta">{rows.length}{" "}{t("react.workflows.configured", "configured")}</span>
        </div>
        {!feedback && componentAlert(alertFields) ? <DsAlert title={componentAlert(alertFields)} tone="danger" /> : null}
        {rows.length ? (
          <div className="fs-manifest-list">
            {rows.map((row) =>
              renderConnectionRow({
                component,
                connectIntent,
                context,
                oauthConnection,
                reconnectIntent,
                row,
                selectedId,
              }, t),
            )}
          </div>
        ) : null}
        <form aria-label={title} className="fs-manifest-inset" onSubmit={(event) => event.preventDefault()}>
          {selectedLocked ? <SystemEmailSenderNotice row={selectedRow} /> : null}
          <fieldset className="contents" disabled={selectedLocked}>
            {credentialsFrom || ungroupedFields.length || !sections.length ? (
              <div className="fs-manifest-fields">
                {credentialsFrom ? renderCredentialsConfigurationField({
                  componentId,
                  invalidFieldPath,
                  invalidMessage: componentError,
                  onChange: (configurationId) => context.onFieldChange(componentId, CREDENTIALS_CONFIGURATION_FIELD, configurationId),
                  onOpenSetup: context.onNavigateToAnchor
                    ? (setupPageId) => context.onNavigateToAnchor?.(setupPageId, "")
                    : undefined,
                  options: credentialsOptions,
                  t,
                  value: stringFrom(effectiveValues[CREDENTIALS_CONFIGURATION_FIELD]),
                }) : null}
                {ungroupedFields.map(renderField)}
              </div>
            ) : null}
            {renderFieldSections(sections, activeFields, renderField)}
          </fieldset>
          <div className="min-h-8" role={feedback?.status === "error" ? "alert" : "status"}>
            {feedback ? <p className={feedback.status === "error" ? "m-0 text-xs text-[var(--fs-status-danger)]" : feedback.status === "success" ? "fs-manifest-success" : "fs-manifest-description"}>{feedback.message}</p> : null}
          </div>
          <div className="fs-manifest-actions">
            <Button busy={feedback?.status === "saving" || manifestActionBusy(context, manifestActionKey("connection-save", componentId))} busyLabel={t("react.extensions.saving", "Saving…")} disabled={selectedLocked || (oauthConnection && !selectedRow && Boolean(context.connectionCreationBlockedReason))} onClick={() => pressManifestAction(context, manifestActionKey("connection-save", componentId), () => context.onConnectionSave(component, effectiveValues))} size="sm" title={oauthConnection && !selectedRow ? context.connectionCreationBlockedReason : undefined} type="button" variant="primary">
              {connectionSaveLabel(selectedRow, oauthConnection, accountLabelText, t)}
            </Button>
            {manifestFormActions(component, t).map((action) => {
              const actionKey = manifestActionKey("action", componentId, action.kind, action.actionId || action.queryId);
              return (
                <Button
                  busy={manifestActionBusy(context, actionKey)}
                  busyLabel={t("react.workflows.running", "Running…")}
                  key={`${action.kind}:${action.actionId || action.queryId}`}
                  onClick={(event) => {
                    const form = event.currentTarget.form;
                    pressManifestAction(context, actionKey, () => context.onManifestAction(action, form, component, {
                      values: effectiveValues,
                      data: effectiveData,
                    }));
                  }}
                  size="sm"
                  type="button"
                  variant="secondary"
                >
                  {action.label}
                </Button>
              );
            })}
            {selectedRow ? (
              <button className="fs-button sm ghost" onClick={() => context.onConnectionSelect(component, null)} type="button">{t("react.extensions.new_connection", "New connection")}</button>
            ) : null}
          </div>
        </form>
      </div>
    );
  }

  function renderStateEditor( ) {
    const data = objectOrEmpty(component.data);
    const namespace = stringFrom(data.namespace || component.namespace);
    const keyPrefix = stringFrom(data.state_key_prefix || component.state_key_prefix);
    const keyField = stringFrom(data.key_field || "state_key");
    const fields = listFromUnknown(component.fields);
    const rows = context.projectState.filter((row) => {
      const stateKey = stringFrom(row.state_key);
      return stringFrom(row.namespace) === namespace && (!keyPrefix || stateKey.startsWith(keyPrefix));
    });
    const selectedKey = stringFrom(values.state_key);
    const hasSelectedRow = rows.some((row) => stringFrom(row.state_key) === selectedKey);
    const defaults = objectOrEmpty(component.defaults);
    const effectiveValues = Object.keys(values).length ? values : defaults;
    const activeFields = fields.filter((field) => fieldVisibleForValues(field, effectiveValues));
    return (
      <div className="fs-manifest-block" key={componentId}>
        <div className="fs-manifest-head">
          <div>
            <p className="fs-manifest-title">{title}</p>
            {stringFrom(component.description) ? <p className="fs-manifest-description">{stringFrom(component.description)}</p> : null}
          </div>
          <span className="fs-manifest-meta">{rows.length}{" "}{t("react.extensions.saved", "saved")}</span>
        </div>
        {componentAlert(activeFields) ? <DsAlert title={componentAlert(activeFields)} tone="danger" /> : null}
        {rows.map((row) => {
          const rowKey = stringFrom(row.state_key);
          return (
            <div className="fs-manifest-row" key={rowKey}>
              <div className="fs-manifest-row-copy">
                <p className="fs-manifest-row-name">{rowKey.startsWith(keyPrefix) ? rowKey.slice(keyPrefix.length) : rowKey}</p>
                <p className="fs-manifest-row-detail">{t("react.extensions.revision", "Revision")}{" "}{stringFrom(row.revision, "1")}</p>
              </div>
              <div className="fs-manifest-actions">
                <button className="fs-button sm" onClick={() => context.onProjectStateSelect(component, row)} type="button">{t("extensions.repeater.edit", "Edit")}</button>
                <button className="fs-button sm ghost-danger" onClick={() => context.onProjectStateDelete(component, row)} type="button">{t("settings.model_providers.delete", "Delete")}</button>
              </div>
            </div>
          );
        })}
        <form className="fs-manifest-inset" onSubmit={(event) => event.preventDefault()}>
          <input name={keyField} type="hidden" value={stringFrom(effectiveValues[keyField])} />
          <div className="fs-manifest-fields">
            {activeFields.map((field) =>
              renderManifestField({
                componentId,
                field,
                values: effectiveValues,
                onFieldChange: (fieldName, nextValue) => context.onFieldChange(componentId, fieldName, nextValue),
                invalidFieldPath,
                invalidMessage: componentError,
                t,
              }),
            )}
          </div>
          <div className="fs-manifest-actions">
            <Button busy={manifestActionBusy(context, manifestActionKey("state-save", componentId))} busyLabel={hasSelectedRow ? t("react.extensions.saving", "Saving…") : t("react.settings.creating", "Creating…")} onClick={() => pressManifestAction(context, manifestActionKey("state-save", componentId), () => context.onProjectStateSave(component, effectiveValues))} size="sm" type="button" variant="primary">{hasSelectedRow ? t("users.modal.save", "Save") : t("projects.modal.create", "Create")}</Button>
            {hasSelectedRow ? <button className="fs-button sm ghost" onClick={() => context.onProjectStateSelect(component, null)} type="button">{t("react.extensions.new", "New")}</button> : null}
          </div>
        </form>
      </div>
    );
  }

  function renderStatsRow() {
    const responseItems = listFromUnknown(queryPayload.items);
    const resultItems = listFromUnknown(queryResult.items);
    const statItems = firstPopulatedItems(
      responseItems,
      resultItems,
      listFromUnknown(component.items),
    );
    return (
      <div className="fs-manifest-stats" key={blockKey}>
        {statItems.map((item, index) => (
          <div className="fs-manifest-stat" key={`${stringFrom(item.label)}:${index}`}>
            <p className="fs-manifest-stat-label">{stringFrom(item.label)}</p>
            <p className="fs-manifest-stat-value">{stringFrom(item.value, "—")}</p>
            {stringFrom(item.trend) ? <p className="fs-manifest-stat-trend">{stringFrom(item.trend)}</p> : null}
          </div>
        ))}
      </div>
    );
  }

  function renderHealthPanel( ) {
    const checks = listFromUnknown(queryResult.checks).length
      ? listFromUnknown(queryResult.checks)
      : listFromUnknown(component.checks);
    const status = deriveHealthStatusFromChecks(
      stringFrom(
        queryResult.status || queryPayload.status || objectOrEmpty(queryPayload.summary).status || "unknown",
      ),
      checks,
    );
    const provider = stringFrom(queryResult.extension_id || queryResult.provider || context.extensionId);
    const runtime = stringFrom(queryResult.runtime || "");
    return (
      <div className="fs-manifest-block" key={componentId}>
        <p className="fs-manifest-title">{title}</p>
        <dl className="fs-kv">
          <div className="fs-kv-row"><dt>{platformText(context, "extensions.runtime.status", t("extensions.runtime.status", "Status"))}</dt><dd>{status}</dd></div>
          {runtime ? <div className="fs-kv-row"><dt>{platformText(context, "extensions.runtime.runtime", "Runtime")}</dt><dd>{runtime}</dd></div> : null}
          <div className="fs-kv-row"><dt>{platformText(context, "extensions.runtime.provider", t("extensions.runtime.provider", "Provider"))}</dt><dd>{provider || t("project_detail.connections.status.unknown", "unknown")}</dd></div>
        </dl>
        {checks.map((check, index) => {
          // A check may carry one contextual action: where to go to fix it.
          const action = objectOrEmpty(check.action);
          const actionLabel = stringFrom(action.label);
          const actionPageId = stringFrom(action.page_id || action.pageId);
          const actionAnchorId = stringFrom(
            action.anchor_id || action.anchorId || action.component_id || action.componentId,
          );
          const navigate = context.onNavigateToAnchor;
          const readinessLabel = stringFrom(check.label);
          return (
            <div className="fs-manifest-row is-top" key={`${stringFrom(check.name)}:${index}`}>
              <div className="fs-manifest-row-copy">
                <p className="fs-manifest-row-name">
                  <span>{stringFrom(check.name || `Check ${index + 1}`)}</span>
                  {readinessLabel ? <DsBadge>{readinessLabel}</DsBadge> : null}
                </p>
                <p className="fs-manifest-row-detail">{stringFrom(check.detail || check.status)}</p>
              </div>
              {navigate && actionLabel && actionPageId ? (
                <button
                  className="fs-button sm"
                  onClick={() => navigate(actionPageId, actionAnchorId)}
                  type="button"
                >
                  {actionLabel}
                </button>
              ) : null}
            </div>
          );
        })}
      </div>
    );
  }

  function renderCallbackSetup() {
    return <ExtensionCallbackSetup component={component} componentId={componentId} context={context} key={blockKey} t={t} title={title} />;
  }

  function renderLogList() {
    return (
      <div className="fs-manifest-block" key={blockKey}>
        <p className="fs-manifest-title">{title}</p>
        <div className="fs-manifest-list">
          {listFromUnknown(component.items).map((item, index) => (
            <div className="fs-manifest-row" key={`${stringFrom(item.message)}:${index}`}>
              <div className="fs-manifest-row-copy">
                <p className="fs-manifest-row-name">{stringFrom(item.message)}</p>
                <p className="fs-manifest-row-detail">{stringFrom(item.severity)}</p>
              </div>
            </div>
          ))}
        </div>
      </div>
    );
  }

  function renderMarkdown() {
    const content = stringFrom(
      component.content ||
        component.body ||
        queryResult.content ||
        queryResult.body ||
        queryPayload.content ||
        queryPayload.body,
    );
    if (component.collapsible === true) {
      // Documentation that must not compete with the controls: closed until asked for.
      return (
        <details className="fs-settings-section" key={componentId} open={component.open === true}>
          <summary>
            <ChevronRight aria-hidden="true" className="fs-disclosure-chevron" />
            {title}
          </summary>
          {content ? <div className="fs-settings-section-body">{renderMarkdownBlocks(content)}</div> : null}
        </details>
      );
    }
    return (
      <div className="fs-manifest-block" key={componentId}>
        <p className="fs-manifest-title">{title}</p>
        {content ? renderMarkdownBlocks(content) : null}
      </div>
    );
  }

  function renderGrid( ) {
    const columns = listFromUnknown(component.columns);
    const queryMeta = objectOrEmpty(context.componentQueryParams[componentId]);
    const rows = listFromUnknown(queryResult.items).length
      ? listFromUnknown(queryResult.items)
      : listFromUnknown(queryResult.connectors);
    const currentPage = Math.max(1, Number(queryResult.page || queryMeta.page || 1));
    const pageSize = Math.max(
      1,
      Number(
        queryResult.page_size ||
          queryMeta.page_size ||
          componentQueryParamsForComponent(component).page_size ||
          20,
      ),
    );
    const responseIsPaginated =
      Object.hasOwn(queryResult, "page") || Object.hasOwn(queryResult, "page_size");
    const visibleRows = responseIsPaginated
      ? rows
      : rows.slice((currentPage - 1) * pageSize, currentPage * pageSize);
    const totalRows = Math.max(0, Number(queryResult.total || rows.length || 0));
    const totalPages = Math.max(1, Math.ceil(totalRows / pageSize));
    const hasMore = Boolean(queryResult.has_more) || currentPage < totalPages;
    const emptyState = objectOrEmpty(component.empty_state);
    const parsedRowActions: Array<ManifestAction | null> = listFromUnknown(component.row_actions)
      .map((item) => {
        if (!item || typeof item !== "object" || Array.isArray(item)) {
          return null;
        }
        const action = item;
        return {
          actionId: stringFrom(action.action_id || action.id),
          queryId: stringFrom(action.query_id),
          label: stringFrom(action.label || action.title || action.action_id, t("react.extensions.run", "Run")),
          kind:
            stringFrom(action.kind || action.type).toLowerCase() === "query" || action.query_id
              ? ("query" as const)
              : ("action" as const),
          scope: stringFrom(action.scope || "row"),
          visibleIf: visibleIfRows(action.visible_if),
        } satisfies ManifestAction;
      });
    const rowActions = parsedRowActions.filter(
      (item): item is ManifestAction => Boolean(item && (item.actionId || item.queryId)),
    );
    return (
      <div className="fs-manifest-block" key={componentId}>
        <p className="fs-manifest-title">{title}</p>
        <GridFilters
          extensionId={context.extensionId}
          filters={listFromUnknown(component.filters)}
          onFiltered={() => context.onComponentQueryParamsChange(componentId, { ...queryMeta, page: 1, page_size: pageSize })}
          projectId={context.projectId}
          t={t}
        />
        {componentError ? <DsAlert title={componentError} tone="danger" /> : null}
        {visibleRows.length ? (
          <>
            <div className="fs-manifest-table-scroll">
              <table className="fs-table embedded">
                <thead>
                  <tr>
                    {columns.map((column) => (
                      <th key={columnIdentity(column)} scope="col">
                        {stringFrom(column.label || column.key)}
                      </th>
                    ))}
                    {rowActions.length ? <th scope="col">{platformText(context, "extensions.table.actions", t("extensions.table.actions", "Actions"))}</th> : null}
                  </tr>
                </thead>
                <tbody>
                  {visibleRows.map((row, index) => (
                    <GridRow extensionId={context.extensionId} key={`${componentId}:${index}`} link={component.row_link} row={objectOrEmpty(row)}>
                      {columns.map((column) => {
                        const columnKey = columnIdentity(column);
                        const rawValue = valueAtPath(objectOrEmpty(row), columnKey);
                        const columnType = stringFrom(column.type || "text").toLowerCase();
                        const monospace = Boolean(column.monospace || columnType === "id");
                        const cellLink = gridColumnLink(column);
                        if (cellLink) {
                          return (
                            <td key={`${componentId}:${index}:${columnKey}`}>
                              <GridCellLink extensionId={context.extensionId} link={cellLink} row={objectOrEmpty(row)}>
                                {formatGridValue(rawValue, column, t)}
                              </GridCellLink>
                            </td>
                          );
                        }
                        return (
                          <td key={`${componentId}:${index}:${columnKey}`}>
                            {columnType === "badge" ? (
                              <DsBadge
                                tone={badgeTone(
                                  stringFrom(rawValue).toLowerCase(),
                                  objectOrEmpty(column.badge_map),
                                )}
                              >
                                {formatGridValue(rawValue, column, t)}
                              </DsBadge>
                            ) : (
                              <span className={monospace ? "fs-manifest-code" : undefined}>
                                {formatGridValue(rawValue, column, t)}
                              </span>
                            )}
                          </td>
                        );
                      })}
                      {rowActions.length ? (
                        <td>
                          <div className="fs-manifest-actions">
                            {rowActions
                              .filter((action) => actionVisibleForRow(action, objectOrEmpty(row)))
                              .map((action) => {
                                const rowEntity = objectOrEmpty(row);
                                const rowItemId = stringFrom(
                                  rowEntity.delivery_id ||
                                    rowEntity.id ||
                                    rowEntity.item_id ||
                                    rowEntity.route_id,
                                );
                                const actionKey = manifestActionKey("row-action", componentId, index, action.kind, action.actionId || action.queryId);
                                return (
                                  <Button
                                    busy={manifestActionBusy(context, actionKey)}
                                    busyLabel={t("react.workflows.running", "Running…")}
                                    key={`${componentId}:${index}:${action.kind}:${action.actionId || action.queryId}`}
                                    onClick={() =>
                                      pressManifestAction(context, actionKey, () => context.onManifestAction(action, null, component, {
                                        target: {
                                          ...rowEntity,
                                          scope: action.scope || "row",
                                          item_ids: rowItemId ? [rowItemId] : [],
                                        },
                                        data: rowEntity,
                                      }))
                                    }
                                    size="sm"
                                    type="button"
                                    variant="secondary"
                                  >
                                    {action.label}
                                  </Button>
                                );
                              })}
                          </div>
                        </td>
                      ) : null}
                    </GridRow>
                  ))}
                </tbody>
              </table>
            </div>
            {totalRows > pageSize ? (
              <div className="fs-manifest-pager">
                <span>{t("react.extensions.page", "Page")}{" "}{currentPage}{" "}{t("react.registry.of", "of")}{" "}{totalPages} · {totalRows}{" "}{t("react.workflows.total", "total")}</span>
                <div className="fs-manifest-actions">
                  <button
                    className="fs-button sm"
                    disabled={context.busy || currentPage <= 1}
                    onClick={() =>
                      context.onComponentQueryParamsChange(componentId, {
                        ...queryMeta,
                        page: Math.max(1, currentPage - 1),
                        page_size: pageSize,
                      })
                    }
                    type="button"
                  >{t("react.extensions.previous", "Previous")}</button>
                  <button
                    className="fs-button sm"
                    disabled={context.busy || !hasMore}
                    onClick={() =>
                      context.onComponentQueryParamsChange(componentId, {
                        ...queryMeta,
                        page: currentPage + 1,
                        page_size: pageSize,
                      })
                    }
                    type="button"
                  >{t("react.extensions.next", "Next")}</button>
                </div>
              </div>
            ) : null}
          </>
        ) : (
          <div className="fs-manifest-empty">
            <p className="fs-manifest-empty-title">{stringFrom(emptyState.title, t("react.extensions.no_rows_yet", "No rows yet"))}</p>
            {stringFrom(emptyState.description) ? (
              <p className="fs-empty-copy">{stringFrom(emptyState.description)}</p>
            ) : null}
          </div>
        )}
      </div>
    );
  }

  const renderers: Record<string, () => ReactNode> = {
    callback_setup: renderCallbackSetup,
    connection_form: renderConnectionForm,
    external_resource_picker: renderExternalResourcePicker,
    form: renderForm,
    grid: renderGrid,
    health_panel: renderHealthPanel,
    log_list: renderLogList,
    markdown: renderMarkdown,
    state_editor: renderStateEditor,
    stats_row: renderStatsRow,
  };
  const renderer = renderers[type];
  if (renderer) {
    return renderer();
  }

  return (
    <div className="fs-manifest-block" key={blockKey}>
      <p className="fs-manifest-title">{title}</p>
    </div>
  );
}

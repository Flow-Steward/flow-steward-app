import { useI18n } from "@/lib/i18n/useI18n";
import { fallbackContext, type I18nContextValue } from "@/lib/i18n/context";
import {
  type ReactNode,
  type SyntheticEvent,
  useCallback,
  useEffect,
  useMemo,
  useState,
} from "react";

import { Link, useLocation } from "react-router";

import type { RegisteredPageRecord, SettingsPageRecord } from "@/lib/auth/AuthProvider";
import { hasCapability } from "@/lib/auth/capabilities";
import { sessionPermissions } from "@/lib/auth/permissions";
import { pageOpensWithoutAdministration } from "@/lib/auth/settings-page-access";
import { useAuth } from "@/lib/auth/useAuth";
import { useUserTimezone } from "@/lib/time/user-timezone";
import { fetchJson } from "@/lib/http/client";
import {
  DsAlert,
  DsCard,
  DsDialog,
  DsPageHeader,
  DsTable,
  PageContainer,
  type DsTableColumn,
} from "@/components/shared/design-system";
import { DsLoader } from "@/components/shared/ds-loader";
import { useLoaderDelay } from "@/components/shared/use-loader-delay";
import { Button } from "@/components/ui/button";
import { SettingsEmailPage } from "@/pages/settings/email";
import { SettingsGeneralPage } from "@/pages/settings/general";
import { SettingsNotificationsPage } from "@/pages/settings/notifications";
import { SettingsProvidersPage } from "@/pages/settings/providers";
import { SettingsRetentionPage } from "@/pages/settings/retention";
import { SettingsSecurityPage } from "@/pages/settings/security";
import { SettingsServiceAccountsPage } from "@/pages/settings/service-accounts";
import { SettingsUsersPage } from "@/pages/settings/users";
import { firstStringFromUnknownValue, isTruthy } from "@/lib/utils/unknown-values";
import { ignoreAsyncResult } from "@/lib/utils/async";
import {
  isFeatureNotEntitled,
  normalizeResourceReportSurface,
  type ResourceReportSurface,
} from "@/pages/settings/hub/resource-report";
import { RegisteredPageUnavailable, ResourceReportPanel } from "@/pages/settings/hub/resource-report-panel";
import { choiceOptionsFromPayload } from "@/pages/settings/hub/choice-options";
import { normalizeStatusDocumentSurface, type StatusDocumentSurface } from "@/pages/settings/hub/status-document";
import { StatusDocumentPanel } from "@/pages/settings/hub/status-document-panel";
import { normalizeChoiceGridSurface, type ChoiceGridSurface } from "@/pages/settings/hub/choice-grid";
import { ChoiceGridPanel } from "@/pages/settings/hub/choice-grid-panel";
import {
  type FormValues,
  type OptionsByPath,
  defaultFormValues,
  fieldConditionHolds,
  isChoiceField,
  payloadFromValues,
  valuesFromRecord,
} from "@/pages/settings/hub/resource-admin-fields";
import { ResourceForm } from "@/pages/settings/hub/resource-admin-form";
import {
  type AdminRecord,
  type ControlSurfaceResource,
  type ResourceCollectionResponse,
  type RowAction,
  type SettingsControlSurface,
  isUsableRecordId,
  missingReference,
  normalizeControlSurface,
  recordLabel,
  recordSummary,
  recordsFromPayload,
  resolveItemPath,
  resolveRowActionPath,
  rowActionsFor,
} from "@/pages/settings/hub/resource-admin-surface";
import { RowActionDialog } from "@/pages/settings/hub/row-action-dialog";
import { SettingsSecretStoragePage } from "@/pages/settings/secret-storage";
import { groupSettingsTabs } from "@/pages/settings/hub/settings-nav";
import { SettingsNavigation } from "@/pages/settings/hub/settings-nav-view";

type SettingsTab = {
  controlSurface?: SettingsControlSurface;
  /** A read-only `resource_report` surface; drawn by ResourceReportPanel. */
  reportSurface?: ResourceReportSurface;
  /** A `status_document` surface; drawn by StatusDocumentPanel. */
  statusSurface?: StatusDocumentSurface;
  /** A `choice_grid` surface; drawn by ChoiceGridPanel. */
  gridSurface?: ChoiceGridSurface;
  /** The Settings hub group a module page declares (`settings_group`). */
  group?: string;
  pageKey: string;
  path: string;
  title: string;
};

type SaveResponse = Record<string, unknown>;

function getFallbackSettingsTabs(t: I18nContextValue["t"] = fallbackContext.t): SettingsTab[] {
  return [
  { pageKey: "general", path: "/settings/general", title: t("registry.workflow_detail.settings.general", "General") },
  { pageKey: "security", path: "/settings/security", title: t("account.security.title", "Security") },
  { pageKey: "email", path: "/settings/email", title: t("settings.tab.email", "Email") },
  { pageKey: "service_accounts", path: "/settings/service-accounts", title: t("react.settings.service_accounts", "Service Accounts") },
  { pageKey: "retention", path: "/settings/retention", title: t("settings.retention.title", "Retention") },
  { pageKey: "notifications", path: "/settings/notifications", title: t("settings.tab.notifications", "Notifications") },
  { pageKey: "model_providers", path: "/settings/providers", title: t("settings.tab.model_providers", "Chat Models") },
];
}

const SETTINGS_PAGE_KEY_TO_PATH: Record<string, string> = {
  email: "/settings/email",
  general: "/settings/general",
  model_providers: "/settings/providers",
  notifications: "/settings/notifications",
  providers: "/settings/providers",
  retention: "/settings/retention",
  secret_storage: "/settings/secret-storage",
  security: "/settings/security",
  service_accounts: "/settings/service-accounts",
  users: "/settings/users",
};

function normalizePageKey(value: string): string {
  return firstStringFromUnknownValue([value, ""])
    .trim()
    .toLowerCase()
    .replaceAll("-", "_");
}

/**
 * The hub's tabs from the bootstrap. Someone who does not administer the platform
 * sees only the module pages they may open, and never the built-in fallback tabs.
 */
function normalizeTabs(
  records: SettingsPageRecord[],
  t: I18nContextValue["t"] = fallbackContext.t,
  administers = true,
): SettingsTab[] {
  const tabs = records
    .filter((record) => {
      const pageKey = normalizePageKey(firstStringFromUnknownValue([record.page_key, ""]));
      if (!administers && (SETTINGS_PAGE_KEY_TO_PATH[pageKey] || !pageOpensWithoutAdministration(record))) {
        return false;
      }
      return record.settings_tab && pageKey !== "extensions";
    })
    .map((record) => ({
      controlSurface: normalizeControlSurface(record.control_surface),
      reportSurface: normalizeResourceReportSurface(record.control_surface),
      statusSurface: normalizeStatusDocumentSurface(record.control_surface),
      gridSurface: normalizeChoiceGridSurface(record.control_surface),
      group: firstStringFromUnknownValue([record.settings_group, ""]).trim(),
      pageKey: normalizePageKey(firstStringFromUnknownValue([record.page_key, ""])),
      path: firstStringFromUnknownValue([record.path, ""]).trim() || "/settings",
      title: firstStringFromUnknownValue([record.title, record.page_key, ""]).trim(),
      sortOrder: Number(record.sort_order || 100),
    }))
    .filter((record) => Boolean(record.pageKey) && Boolean(record.title))
    .sort((left, right) => left.sortOrder - right.sortOrder || left.pageKey.localeCompare(right.pageKey))
    .map(({ controlSurface, reportSurface, statusSurface, gridSurface, group, pageKey, path, title }) => ({ controlSurface, reportSurface, statusSurface, gridSurface, group, pageKey, path, title }));
  return tabs.length || !administers ? tabs : getFallbackSettingsTabs(t);
}

function tabPath(tab: SettingsTab): string {
  const normalizedKey = normalizePageKey(tab.pageKey);
  const mappedPath = SETTINGS_PAGE_KEY_TO_PATH[normalizedKey];
  if (mappedPath) {
    return mappedPath;
  }
  if (tab.path.startsWith("/settings")) {
    return tab.path;
  }
  return "/settings";
}

function RegisteredTabFallback({ tab }: Readonly<{ tab: SettingsTab }>) {
  const { t } = useI18n();
  const openPath = tabPath(tab);
  return (
    <DsCard
      description={t("react.settings.this_settings_area_is_available_as_a_dedicated_react_screen", "This settings area is available as a dedicated React screen.")}
      footer={
        <Link className="fs-button" to={openPath}>
          {t("settings.common.open", "Open")} {tab.title}
        </Link>
      }
      title={tab.title}
    />
  );
}

function resourceRecordColumns({
  onDelete, onEdit, onRowAction, optionsByPath, resource, saving, t, timezone,
}: Readonly<{
  onDelete: (record: AdminRecord) => void;
  onEdit: (record: AdminRecord) => void;
  onRowAction: (record: AdminRecord, action: RowAction) => void;
  optionsByPath: OptionsByPath;
  resource: ControlSurfaceResource;
  saving: boolean;
  t: I18nContextValue["t"];
  timezone: string;
}>): Array<DsTableColumn<AdminRecord>> {
  const summary = (record: AdminRecord) => recordSummary(record, resource, optionsByPath, timezone, t);
  return [
    {
      key: "record",
      header: t("react.settings.record", "Record"),
      cell: (record) => (
        <span className="fs-user-copy">
          <strong>{recordLabel(record, resource)}</strong>
          {resource.showId ? <span>{firstStringFromUnknownValue([record[resource.idField], ""]).trim()}</span> : null}
        </span>
      ),
    },
    {
      key: "summary",
      header: t("jobs.columns.summary", "Summary"),
      truncate: "28rem",
      tooltip: (record) => summary(record) || undefined,
      cell: (record) => summary(record) || null,
    },
    {
      key: "actions",
      header: "",
      ariaLabel: t("monitoring.table.actions", "Actions"),
      cell: (record) => (
        <span className="fs-footer-actions">
          {rowActionsFor(resource.rowActions, "row", record).map((action) => (
            <button className="fs-button ghost" disabled={saving} key={action.key} onClick={() => onRowAction(record, action)} type="button">
              {action.label}
            </button>
          ))}
          {resource.allowEdit ? (
            <button className="fs-button ghost" disabled={saving} onClick={() => onEdit(record)} type="button">
              {t("projects.grid.action.edit", "Edit")} </button>
          ) : null}
          {resource.allowDelete ? (
            <button className="fs-button ghost-danger" disabled={saving} onClick={() => onDelete(record)} type="button">
              {t("projects.grid.action.delete", "Delete")} </button>
          ) : null}
        </span>
      ),
    },
  ];
}

function ResourceRecords({
  loading,
  onDelete,
  onEdit,
  onRowAction,
  optionsByPath,
  records,
  resource,
  saving,
}: Readonly<{
  loading: boolean;
  onDelete: (record: AdminRecord) => void;
  onEdit: (record: AdminRecord) => void;
  onRowAction: (record: AdminRecord, action: RowAction) => void;
  optionsByPath: OptionsByPath;
  records: AdminRecord[];
  resource: ControlSurfaceResource;
  saving: boolean;
}>) {
  const { t } = useI18n();
  const timezone = useUserTimezone();
  const columns = resourceRecordColumns({ onDelete, onEdit, onRowAction, optionsByPath, resource, saving, t, timezone });
  const loaderShown = useLoaderDelay(loading && !records.length);
  let tableState: ReactNode = null;
  if (loaderShown) {
    tableState = <div className="fs-table-state"><DsLoader variant="wide-block" /></div>;
  } else if (!loading && !records.length) {
    tableState = (
      <div className="fs-table-state">
        <strong>{resource.emptyLabel ?? t("react.settings.no_records_configured", "No records are configured.")}</strong>
      </div>
    );
  }
  return (
    <article className="fs-card fs-table-card">
      <DsTable
        ariaLabel={resource.title}
        busy={loading}
        columns={columns}
        rowKey={(record) => firstStringFromUnknownValue([record[resource.idField], ""]).trim()}
        rows={records}
        state={tableState}
      />
    </article>
  );
}

function ResourceAdminPanel({
  loading,
  onReload,
  optionsByPath = {},
  records,
  resource,
}: Readonly<{
  loading: boolean;
  onReload: () => Promise<void>;
  optionsByPath?: OptionsByPath;
  records: AdminRecord[];
  resource: ControlSurfaceResource;
}>) {
  const { t } = useI18n();
  const [editingId, setEditingId] = useState("");
  // The saved record being edited: its edit_form actions act on what is stored,
  // not on the form's unsaved values.
  const [editingRecord, setEditingRecord] = useState<AdminRecord | null>(null);
  const [formOpen, setFormOpen] = useState(false);
  const [formValues, setFormValues] = useState<FormValues>(() => defaultFormValues(resource));
  const [message, setMessage] = useState<{ text: string; tone: "success" | "danger" } | null>(null);
  const [saving, setSaving] = useState(false);
  const [pendingDelete, setPendingDelete] = useState<AdminRecord | null>(null);
  const [pendingAction, setPendingAction] = useState<{ action: RowAction; record: AdminRecord } | null>(null);
  const [inputAction, setInputAction] = useState<{ action: RowAction; record: AdminRecord; target: string } | null>(null);
  const choicesUnavailable = resource.fields.some((field) =>
    isChoiceField(field) && field.optionsPath && !field.searchOptions &&
    !(editingId && field.createOnly) &&
    fieldConditionHolds(field, formValues, resource.fields, optionsByPath) &&
    (loading || !Object.hasOwn(optionsByPath, field.optionsPath)),
  );

  function beginCreate() {
    setEditingId("");
    setEditingRecord(null);
    setFormValues(defaultFormValues(resource));
    setMessage(null);
    setFormOpen(true);
  }

  function recordIdUnusable() {
    setMessage({ text: t("react.settings.record_id_is_missing", "Record ID is missing."), tone: "danger" });
  }

  function beginEdit(record: AdminRecord) {
    const id = firstStringFromUnknownValue([record[resource.idField], ""]).trim();
    if (!isUsableRecordId(id)) {
      recordIdUnusable();
      return;
    }
    setEditingId(id);
    setEditingRecord(record);
    setFormValues(valuesFromRecord(resource, record));
    setMessage(null);
    setFormOpen(true);
  }

  async function saveResource(event: SyntheticEvent<HTMLFormElement>) {
    event.preventDefault();
    if (choicesUnavailable || saving) return;
    setMessage(null);
    const editing = Boolean(editingId);
    const target = editing ? resolveItemPath(resource, editingId) : resource.listPath;
    if (target === null) {
      recordIdUnusable();
      return;
    }
    setSaving(true);
    try {
      const payload = payloadFromValues(resource, formValues, { editing, optionsByPath }, t);
      await fetchJson<SaveResponse>(target, {
        method: editing ? "PUT" : "POST",
        body: JSON.stringify(payload),
      });
      setMessage({ text: editing ? t("react.settings.record_updated", "Record updated.") : t("react.settings.record_created", "Record created."), tone: "success" });
      setEditingId("");
      setEditingRecord(null);
      setFormValues(defaultFormValues(resource));
      setFormOpen(false);
      await onReload();
    } catch (error) {
      setMessage({ text: error instanceof Error ? error.message : t("react.settings.failed_to_save_record", "Failed to save record."), tone: "danger" });
    } finally {
      setSaving(false);
    }
  }

  function requestDelete(record: AdminRecord) {
    const id = firstStringFromUnknownValue([record[resource.idField], ""]).trim();
    if (!isUsableRecordId(id)) {
      recordIdUnusable();
      return;
    }
    setPendingDelete(record);
  }

  async function deleteResource() {
    const record = pendingDelete;
    if (!record) return;
    const id = firstStringFromUnknownValue([record[resource.idField], ""]).trim();
    const target = resolveItemPath(resource, id);
    if (target === null) {
      setPendingDelete(null);
      recordIdUnusable();
      return;
    }
    setMessage(null);
    setSaving(true);
    try {
      await fetchJson<SaveResponse>(target, { method: "DELETE" });
      setMessage({ text: t("react.settings.record_deleted", "Record deleted."), tone: "success" });
      await onReload();
    } catch (error) {
      setMessage({ text: error instanceof Error ? error.message : t("react.settings.failed_to_delete_record", "Failed to delete record."), tone: "danger" });
    } finally {
      setSaving(false);
      setPendingDelete(null);
    }
  }

  function requestRowAction(record: AdminRecord, action: RowAction) {
    const id = firstStringFromUnknownValue([record[resource.idField], ""]).trim();
    if (!isUsableRecordId(id)) {
      recordIdUnusable();
      return;
    }
    if (action.fields.length) {
      const target = resolveRowActionPath(action, id);
      if (target === null) {
        recordIdUnusable();
        return;
      }
      setMessage(null);
      setInputAction({ action, record, target });
      return;
    }
    if (action.confirm) {
      setPendingAction({ action, record });
      return;
    }
    ignoreAsyncResult(runRowAction(record, action));
  }

  function finishInputAction(text: string) {
    if (text) {
      setInputAction(null);
      setMessage({ text, tone: "success" });
    }
    ignoreAsyncResult(onReload());
  }

  async function runRowAction(record: AdminRecord, action: RowAction) {
    const id = firstStringFromUnknownValue([record[resource.idField], ""]).trim();
    const target = resolveRowActionPath(action, id);
    if (target === null) {
      setPendingAction(null);
      recordIdUnusable();
      return;
    }
    setMessage(null);
    setSaving(true);
    try {
      await fetchJson<SaveResponse>(target, { method: "POST", body: JSON.stringify({}) });
      setMessage({ text: action.successText || t("react.settings.row_action_done", "Done."), tone: "success" });
      await onReload();
    } catch (error) {
      setMessage({ text: error instanceof Error ? error.message : t("react.settings.row_action_failed", "The action failed."), tone: "danger" });
    } finally {
      setSaving(false);
      setPendingAction(null);
    }
  }

  function cancelForm() {
    setFormOpen(false);
    setEditingId("");
    setEditingRecord(null);
    setFormValues(defaultFormValues(resource));
  }

  // A required reference with nothing to choose blocks creating a record: the
  // records it points to must exist first.
  const blockedBy = resource.allowCreate ? missingReference(resource, optionsByPath) : null;
  // Actions of an existing record shown in its edit form, never in the Add form.
  const formActions = editingId && editingRecord ? rowActionsFor(resource.rowActions, "edit_form", editingRecord) : [];
  return (
    <div className="fs-panel-group">
      <div className="fs-panel-heading">
        <div>
          <h2 className="fs-panel-title">{resource.title}</h2>
          {resource.description ? <p>{resource.description}</p> : null}
        </div>
        {resource.allowCreate ? (
          <button className="fs-button primary" disabled={saving || Boolean(blockedBy)} onClick={beginCreate} type="button">
            {t("registry.agent_detail.common.add", "Add")}
          </button>
        ) : null}
      </div>
      {blockedBy ? (
        <DsAlert
          title={
            blockedBy.emptyOptionsLabel ||
            t("react.settings.reference_options_missing", "Nothing to choose for {field} yet.", { field: blockedBy.label })
          }
          tone="neutral"
        />
      ) : null}
      {message ? <DsAlert title={message.text} tone={message.tone} /> : null}
      {formOpen && !(blockedBy && !editingId) ? (
        <ResourceForm
          blockedMessage={choicesUnavailable ? (loading
            ? t("react.settings.loading_record_choices", "Loading field choices…")
            : t("react.settings.record_choices_failed", "Field choices could not be loaded. Select Refresh and try again.")) : undefined}
          actions={formActions}
          editingId={editingId}
          formValues={formValues}
          onAction={(action) => {
            if (editingRecord) requestRowAction(editingRecord, action);
          }}
          onCancel={cancelForm}
          onSubmit={(event) => ignoreAsyncResult(saveResource(event))}
          optionsByPath={optionsByPath}
          resource={resource}
          saving={saving}
          setFormValues={setFormValues}
        />
      ) : null}
      <ResourceRecords
        loading={loading}
        onDelete={requestDelete}
        onEdit={beginEdit}
        onRowAction={requestRowAction}
        optionsByPath={optionsByPath}
        records={records}
        resource={resource}
        saving={saving}
      />
      <DsDialog
        busy={saving}
        closeLabel={t("react.settings.close_delete_confirmation", "Close delete confirmation")}
        description={t("react.settings.delete_value1_this_cannot_be_undone", "Delete {value1}? This cannot be undone.", { value1: String(pendingDelete ? recordLabel(pendingDelete, resource) : "this record") })}
        eyebrow={t("shell.nav.settings", "Settings")}
        footer={
          <>
            <button className="fs-button" disabled={saving} onClick={() => setPendingDelete(null)} type="button">
              {t("common.cancel", "Cancel")} </button>
            <Button
              busy={saving}
              busyLabel={t("react.settings.deleting", "Deleting…")}
              onClick={() => ignoreAsyncResult(deleteResource())}
              type="button"
              variant="danger"
            >
              {t("react.settings.delete_record", "Delete record")}
            </Button>
          </>
        }
        onClose={() => setPendingDelete(null)}
        open={Boolean(pendingDelete)}
        title={t("react.settings.delete_value1_record", "Delete {value1} record", { value1: String(resource.title.toLowerCase()) })}
        variant="confirm"
      />
      <DsDialog
        busy={saving}
        closeLabel={t("react.settings.close_action_confirmation", "Close confirmation")}
        description={pendingAction?.action.confirm ?? ""}
        eyebrow={t("shell.nav.settings", "Settings")}
        footer={
          <>
            <button className="fs-button" disabled={saving} onClick={() => setPendingAction(null)} type="button">
              {t("common.cancel", "Cancel")} </button>
            <Button
              busy={saving}
              onClick={() => {
                if (pendingAction) ignoreAsyncResult(runRowAction(pendingAction.record, pendingAction.action));
              }}
              type="button"
            >
              {pendingAction?.action.label ?? ""}
            </Button>
          </>
        }
        onClose={() => setPendingAction(null)}
        open={Boolean(pendingAction)}
        title={pendingAction ? `${pendingAction.action.label}: ${recordLabel(pendingAction.record, resource)}` : ""}
        variant="confirm"
      />
      <RowActionDialog
        action={inputAction?.action ?? null}
        onClose={() => setInputAction(null)}
        onDone={finishInputAction}
        recordName={inputAction ? recordLabel(inputAction.record, resource) : ""}
        target={inputAction?.target ?? ""}
      />
    </div>
  );
}

function RegisteredResourceAdminSurface({
  surface,
  tab,
}: Readonly<{
  surface: SettingsControlSurface;
  tab: SettingsTab;
}>) {
  const { t } = useI18n();
  const [recordsByResource, setRecordsByResource] = useState<Record<string, AdminRecord[]>>({});
  const [optionsByPath, setOptionsByPath] = useState<OptionsByPath>({});
  const [loading, setLoading] = useState(true);
  const [message, setMessage] = useState("");
  const [unavailable, setUnavailable] = useState<string | null>(null);

  const loadSurface = useCallback(async () => {
    setLoading(true);
    setMessage("");
    setUnavailable(null);
    // The choices of reference fields are records too: they load with the lists,
    // so a provider added above is offered by the rules below at once.
    const optionPaths = [
      ...new Set(surface.resources.flatMap((resource) => resource.fields
        .filter((field) => !field.searchOptions)
        .map((field) => field.optionsPath)
        .filter(isTruthy))),
    ];
    const optionsRequest = Promise.all(
      optionPaths.map(async (path) => {
        try {
          return [path, choiceOptionsFromPayload(await fetchJson<unknown>(path))] as const;
        } catch {
          // An absent entry distinguishes a failed lookup from a valid empty result.
          return null;
        }
      }),
    );
    try {
      const entries = await Promise.all(
        surface.resources.map(async (resource) => {
          const payload = await fetchJson<ResourceCollectionResponse>(resource.listPath);
          return [resource.key, recordsFromPayload(payload, resource)] as const;
        }),
      );
      setRecordsByResource(Object.fromEntries(entries));
      setOptionsByPath(Object.fromEntries((await optionsRequest).filter(isTruthy)));
    } catch (error) {
      setRecordsByResource({});
      setOptionsByPath({});
      if (isFeatureNotEntitled(error)) {
        setUnavailable(error instanceof Error ? error.message : "");
      } else {
        setMessage(error instanceof Error ? error.message : t("react.settings.failed_to_load_this_settings_area", "Failed to load this settings area."));
      }
    } finally {
      setLoading(false);
    }
  }, [surface.resources, t]);

  useEffect(() => {
    ignoreAsyncResult(loadSurface());
  }, [loadSurface]);

  const recordCount = surface.resources.reduce(
    (total, resource) => total + (recordsByResource[resource.key] || []).length,
    0,
  );

  if (unavailable !== null) {
    return <RegisteredPageUnavailable description={unavailable} />;
  }

  return (
    <>
      <DsCard description={surface.description || undefined} title={tab.title}>
        <div className="fs-panel-heading">
          <p className="fs-ink-secondary">{t("react.settings.records_count", "{count} records", { count: recordCount })}</p>
          <Button busy={loading} busyLabel={t("registry.index.reloading", "Reloading…")} onClick={() => ignoreAsyncResult(loadSurface())} type="button" variant="secondary">
            {t("account.tokens.refresh", "Refresh")} </Button>
        </div>
        {message ? <DsAlert title={message} tone="warning" /> : null}
      </DsCard>
      {surface.resources.map((resource) => (
        <ResourceAdminPanel
          key={resource.key}
          loading={loading}
          onReload={loadSurface}
          optionsByPath={optionsByPath}
          records={recordsByResource[resource.key] || []}
          resource={resource}
        />
      ))}
    </>
  );
}

export function RegisteredSettingsResourceAdminPage({
  page,
}: Readonly<{
  page: RegisteredPageRecord | SettingsPageRecord;
}>) {
  const { t } = useI18n();
  const pageKey = normalizePageKey(firstStringFromUnknownValue([page.page_key, page.key, ""]));
  const title = firstStringFromUnknownValue([page.title, page.label, pageKey, t("monitoring.settings", "Settings")]).trim();
  const path = firstStringFromUnknownValue([page.path, ""]).trim();
  const surface = normalizeControlSurface(page.control_surface);
  const reportSurface = normalizeResourceReportSurface(page.control_surface);
  const statusSurface = normalizeStatusDocumentSurface(page.control_surface);
  const gridSurface = normalizeChoiceGridSurface(page.control_surface);
  const tab = {
    controlSurface: surface,
    reportSurface,
    statusSurface,
    pageKey,
    path,
    title,
  };

  if (gridSurface) {
    return <ChoiceGridPanel surface={gridSurface} title={title} />;
  }
  if (reportSurface) {
    return <ResourceReportPanel surface={reportSurface} title={title} />;
  }
  if (statusSurface) {
    return <StatusDocumentPanel surface={statusSurface} title={title} />;
  }
  if (surface?.kind === "resource_admin") {
    return <RegisteredResourceAdminSurface surface={surface} tab={tab} />;
  }
  return <RegisteredTabFallback tab={tab} />;
}

export function SettingsHubPage() {
  const { t } = useI18n();
  const auth = useAuth();
  const location = useLocation();
  const permissions = sessionPermissions(auth.session);
  const administers = hasCapability(permissions, "administer_platform");
  // The same rule as the profile menu's Users & access link.
  const canManageUsers = hasCapability(permissions, "manage_users");
  const tabs = useMemo(
    () => normalizeTabs(auth.session?.settings_pages || [], t, administers),
    [auth.session?.settings_pages, t, administers],
  );
  const groups = useMemo(
    () => groupSettingsTabs(tabs, t, canManageUsers ? t("react.shared.users", "Users") : undefined),
    [tabs, t, canManageUsers],
  );
  // The hub opens on the first page of its navigation.
  const orderedTabs = useMemo(
    () => groups.flatMap((group) => group.items).map((item) => item.tab).filter(isTruthy),
    [groups],
  );
  const activeTabRecord = useMemo(
    () => orderedTabs.find((tab) => tabPath(tab) === location.pathname) || orderedTabs[0],
    [location.pathname, orderedTabs],
  );

  function renderTabContent(tab: SettingsTab) {
    const pageKey = normalizePageKey(tab.pageKey);
    switch (pageKey) {
      case "general":
        return <SettingsGeneralPage />;
      case "notifications":
        return <SettingsNotificationsPage />;
      case "providers":
      case "model_providers":
        return <SettingsProvidersPage />;
      case "retention":
        return <SettingsRetentionPage />;
      case "users":
        return <SettingsUsersPage />;
      case "service_accounts":
        return <SettingsServiceAccountsPage />;
      case "security":
        return <SettingsSecurityPage embedded />;
      case "email":
        return <SettingsEmailPage />;
      case "secret_storage":
        return <SettingsSecretStoragePage />;
      default:
        if (tab.gridSurface) {
          return <ChoiceGridPanel surface={tab.gridSurface} title={tab.title} />;
        }
        if (tab.reportSurface) {
          return <ResourceReportPanel surface={tab.reportSurface} title={tab.title} />;
        }
        if (tab.statusSurface) {
          return <StatusDocumentPanel surface={tab.statusSurface} title={tab.title} />;
        }
        if (tab.controlSurface?.kind === "resource_admin") {
          return <RegisteredResourceAdminSurface surface={tab.controlSurface} tab={tab} />;
        }
        return <RegisteredTabFallback tab={tab} />;
    }
  }

  return (
    <PageContainer className="fs-page-sections" width="fluid">
      <DsPageHeader
        description={t("react.settings.platform_configuration_one_area_per_tab", "Platform configuration, one area per tab.")}
        action={
          administers ? (
            <Link className="fs-button" to="/registry">
              {t("react.settings.registry_dashboard", "Registry dashboard")} </Link>
          ) : undefined
        }
        eyebrow={t("shell.nav.settings", "Settings")}
        title={t("react.settings.settings_hub", "Settings hub")}
      />
      <div className="fs-settings-layout">
        <SettingsNavigation
          activeKey={activeTabRecord?.pageKey ?? ""}
          groups={groups}
          pathOf={(item) => (item.tab ? tabPath(item.tab) : item.path)}
        />
        {activeTabRecord ? (
          <section
            aria-labelledby={`settings-tab-${activeTabRecord.pageKey}`}
            className="fs-settings-content"
            id={`${activeTabRecord.pageKey}-content`}
            key={activeTabRecord.pageKey}
          >
            <div className="fs-panel-stack">{renderTabContent(activeTabRecord)}</div>
          </section>
        ) : null}
      </div>
    </PageContainer>
  );
}

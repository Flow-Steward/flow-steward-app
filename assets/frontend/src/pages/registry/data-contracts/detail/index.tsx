import { useMemo } from "react";

import { Link, useSearchParams } from "react-router";

import { DsAlert, DsBadge, DsPageHeader, DsTable, DsTableLink, DsTabs, PageContainer } from "@/components/shared/design-system";
import { DsLoader } from "@/components/shared/ds-loader";
import { useLoaderDelay } from "@/components/shared/use-loader-delay";
import { Button } from "@/components/ui/button";
import { useHasCapability } from "@/lib/auth/capabilities";
import { useI18n } from "@/lib/i18n/useI18n";
import { useKeyedState } from "@/lib/react/useKeyedState";
import { appHref } from "@/lib/routing/app-href";
import { ignoreAsyncResult } from "@/lib/utils/async";
import { firstStringFromUnknownValue } from "@/lib/utils/unknown-values";
import { patchRegistryEntity } from "@/pages/registry/shared/api";
import { isPlatformStructure } from "@/pages/registry/shared/catalog-surface-helpers";
import { normalizeRecordList, useRegistryEntityDetail } from "@/pages/registry/shared/detail-helpers";
import { RegistryEntityChangelogPanel } from "@/pages/registry/shared/entity-changelog-panel";
import { SaveErrorAlert, SaveStatusBadge } from "@/pages/registry/shared/save-feedback";

import { SharedStructurePanel } from "./structure-panel";

const TAB_KEYS = ["structure", "uses", "details", "changelog"] as const;
type StructureTabKey = (typeof TAB_KEYS)[number];

function textOf(value: unknown): string {
  return firstStringFromUnknownValue([value, ""]);
}

function usageHref(use: Record<string, unknown>): string {
  const id = encodeURIComponent(textOf(use.entity_id));
  return use.entity_type === "workflow" ? `/registry/workflows/${id}` : `/registry/skills/${id}?tab=io`;
}

export function RegistryDataContractsDetailPage() {
  const { t } = useI18n();
  const canAdministerPlatform = useHasCapability("administer_platform");
  // The URL owns the active section, as on the other registry pages.
  const [searchParams, setSearchParams] = useSearchParams();
  const requestedTab = searchParams.get("tab") || "";
  const activeTab: StructureTabKey = TAB_KEYS.find((key) => key === requestedTab) ?? "structure";
  const {
    detailQuery,
    entity,
    entityName,
    historyQuery,
    resolvedEntityId,
    saveConflict,
    saveEntityOperation,
    saveEntityPatch,
    saveError,
    saveStatus,
    saving,
    setSaveStatus,
    toggleEntityEnabled,
    toggling,
  } = useRegistryEntityDetail({
    changelogEntityType: "data_contract",
    endpoint: "/api/data-contracts",
    idKey: "contract_id",
    idParam: "contractId",
    title: t("react.registry.structure", "Structure"),
    updateMode: "patch",
  });
  const loaded = Boolean(detailQuery.data);
  const loaderShown = useLoaderDelay(detailQuery.isLoading);
  const platformMade = loaded && isPlatformStructure(entity);
  const editable = loaded && canAdministerPlatform && !platformMade;
  const uses = normalizeRecordList(entity.uses);

  const description = firstStringFromUnknownValue([entity.description, ""]);
  const detailsSeed = useMemo(() => ({ description, displayName: loaded ? entityName : "" }), [description, entityName, loaded]);
  const [details, setDetails] = useKeyedState(JSON.stringify(detailsSeed), detailsSeed);

  function goToTab(key: string) {
    const next = new URLSearchParams(searchParams);
    if (key === "structure") {
      next.delete("tab");
    } else {
      next.set("tab", key);
    }
    setSearchParams(next, { replace: true });
  }

  const detailsPanel = (
    <div className="fs-panel-group">
      <div className="fs-form-grid">
        <div className="fs-field full">
          <label className="fs-field-label" htmlFor="structure-display-name">{t("users.modal.display_name", "Display Name")}</label>
          <input
            className="fs-input"
            disabled={!editable}
            id="structure-display-name"
            onChange={(event) => {
              setDetails({ ...details, displayName: event.target.value });
              setSaveStatus("");
            }}
            type="text"
            value={details.displayName}
          />
        </div>
        <div className="fs-field full">
          <label className="fs-field-label" htmlFor="structure-description">{t("registry.workflows.simulation.description", "Description")}</label>
          <textarea
            className="fs-textarea"
            disabled={!editable}
            id="structure-description"
            onChange={(event) => {
              setDetails({ ...details, description: event.target.value });
              setSaveStatus("");
            }}
            value={details.description}
          />
        </div>
      </div>
      {editable ? (
        <div className="flex flex-wrap gap-2">
          <Button
            busy={saving}
            busyLabel={t("react.settings.saving", "Saving…")}
            disabled={!details.displayName.trim()}
            onClick={() => ignoreAsyncResult(saveEntityPatch({
              description: details.description.trim(),
              display_name: details.displayName.trim(),
            }))}
            type="button"
            variant="primary"
          >
            {t("react.registry.structure_save_details", "Save details")}
          </Button>
          <button
            className="fs-button"
            onClick={() => {
              setDetails(detailsSeed);
              setSaveStatus("");
            }}
            type="button"
          >
            {t("trash.reset", "Reset")}
          </button>
        </div>
      ) : null}
    </div>
  );

  const usesPanel = (
    <DsTable
      ariaLabel={t("react.registry.structure_used_in", "Used in")}
      columns={[
        {
          cell: (use) => <DsTableLink href={appHref(usageHref(use))}>{textOf(use.display_name) || textOf(use.entity_id)}</DsTableLink>,
          header: t("settings.mcp.fields.name", "Name"),
          key: "name",
        },
        {
          cell: (use) => <DsBadge>{use.entity_type === "workflow" ? t("trash.type.registry_workflow", "Workflow") : t("trash.type.registry_skill", "Skill")}</DsBadge>,
          header: t("trash.columns.type", "Type"),
          key: "type",
        },
        {
          cell: (use) => use.direction === "input"
            ? t("react.registry.structure_use_input", "Input: {name}", { name: textOf(use.field) })
            : t("react.registry.structure_use_output", "Output: {name}", { name: textOf(use.field) }),
          header: t("react.registry.structure_field", "Field"),
          key: "field",
        },
      ]}
      rowKey={(use) => [use.entity_id, use.direction, use.field].map(textOf).join(":")}
      rows={uses}
      state={uses.length ? null : (
        <div className="fs-table-state">
          <strong>{t("react.registry.structure_unused", "Not used yet")}</strong>
          <span>{t("react.registry.structure_unused_help", "In a skill, open I/O and choose Use existing structure on a JSON or list field.")}</span>
        </div>
      )}
    />
  );

  const changelogPanel = (
    <RegistryEntityChangelogPanel
      entityId={resolvedEntityId}
      entityType="data_contract"
      loading={historyQuery.isLoading}
      onRestored={async () => {
        await historyQuery.refetch();
        await detailQuery.refetch();
      }}
      restoreDisabledReason={editable ? undefined : t("react.registry.structure_restore_read_only", "This structure is read-only.")}
      restoreNote={t("react.registry.structure_restore_note", "Restoring brings back the fields, name and description of this version.")}
      rows={historyQuery.data || []}
    />
  );

  return (
    <PageContainer className="fs-page-sections" width="standard">
      <DsPageHeader
        action={
          <>
            <Link className="fs-button" to="/registry/data-contracts">
              {t("react.registry.structures_back", "Back to structures")}
            </Link>
            <SaveStatusBadge status={saveStatus} />
          </>
        }
        description={description || t("react.registry.structures_help", "What JSON and list values must contain. One structure can be used by several skills.")}
        eyebrow={t("trash.category.registry", "Registry")}
        title={entityName}
      />
      <SaveErrorAlert conflict={saveConflict} error={saveError} />
      {detailQuery.isError ? (
        <DsAlert title={t("react.registry.structure_load_failed", "The structure could not be loaded")} tone="danger">
          {detailQuery.error instanceof Error ? detailQuery.error.message : null}
        </DsAlert>
      ) : null}
      {loaded && entity.enabled === false ? (
        <DsAlert title={t("react.registry.structure_disabled", "This structure is disabled, so steps that return it fail.")} tone="warning">
          {editable ? (
            <Button busy={toggling} onClick={() => ignoreAsyncResult(toggleEntityEnabled())} type="button">
              {t("extensions.detail.enable", "Enable")}
            </Button>
          ) : null}
        </DsAlert>
      ) : null}
      {loaderShown ? <DsLoader variant="wide-block" /> : null}
      {loaded ? (
        <section aria-label={t("react.registry.structure", "Structure")} className="fs-settings-tabs">
          <DsTabs
            active={activeTab}
            ariaLabel={t("react.registry.structure_sections", "Structure sections")}
            idPrefix="structure"
            items={[
              { key: "structure", label: t("react.registry.structure", "Structure") },
              { key: "uses", label: t("react.registry.structure_used_in", "Used in") },
              { key: "details", label: t("react.registry.structure_details_tab", "Details") },
              { key: "changelog", label: t("react.registry.changelog", "Changelog") },
            ]}
            onSelect={goToTab}
          />
          <div aria-labelledby={`structure-tab-${activeTab}`} className="fs-tabs-panel" id={`structure-panel-${activeTab}`} role="tabpanel">
            <div className="fs-panel-stack">
              {/* Stays mounted, so unsaved fields survive a look at another tab. */}
              <div hidden={activeTab !== "structure"}>
                <SharedStructurePanel
                  contract={entity}
                  editable={editable}
                  key={resolvedEntityId}
                  onEdit={() => setSaveStatus("")}
                  onSave={(schema) => saveEntityOperation(() => patchRegistryEntity("/api/data-contracts", resolvedEntityId, { schema }))}
                  platformMade={platformMade}
                  saving={saving}
                />
              </div>
              {activeTab === "details" ? detailsPanel : null}
              {activeTab === "uses" ? usesPanel : null}
              {activeTab === "changelog" ? changelogPanel : null}
            </div>
          </div>
        </section>
      ) : null}
    </PageContainer>
  );
}

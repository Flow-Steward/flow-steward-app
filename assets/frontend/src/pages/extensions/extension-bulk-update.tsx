import { useI18n } from "@/lib/i18n/useI18n";
import type { I18nContextValue } from "@/lib/i18n/context";
import { useState, type ReactNode } from "react";

import { DsAlert, DsCheckbox, DsDialog } from "@/components/shared/design-system";
import { Button } from "@/components/ui/button";
import type { ExtensionCatalogEntry, ExtensionCatalogInstallState } from "@/pages/extensions/catalog-api";
import type { MainAction } from "@/pages/extensions/marketplace-model";

/**
 * "Update all": every update the Installed page offers, run through the same
 * single-update call one after another (it queues them itself), so approval,
 * progress and failure show on each row exactly as for one Update, and an update
 * that asks to trust its repository for secrets asks it here with the same box. An
 * update that cannot run here (incompatible, install blocked, one already running)
 * is listed with its reason and left to its own page. One failure never stops the others; a summary follows when all ended.
 */

export type BulkUpdateSource = {
  byId: Record<string, ExtensionCatalogEntry>;
  installStateById: Record<string, ExtensionCatalogInstallState>;
  canAdminister: boolean;
  permissionLabels: Record<string, string>;
  /** The single Update's call; `secretUpdateRepository` as its trust question answers. */
  onUpdate: (entry: ExtensionCatalogEntry, secretUpdateRepository?: string) => void;
};

export type BulkUpdatePlan = {
  /** `trustRepository`: the repository the single Update asks to trust for its secrets. */
  updatable: { entry: ExtensionCatalogEntry; addedPermissions: string[]; trustRepository: string }[];
  manual: { entry: ExtensionCatalogEntry; reason: string }[];
};

/** Which updates "Update all" runs, and which stay manual with their reason. */
export function bulkUpdatePlan(
  source: BulkUpdateSource,
  actionFor: (entry: ExtensionCatalogEntry) => MainAction,
  t: I18nContextValue["t"],
): BulkUpdatePlan {
  const plan: BulkUpdatePlan = { updatable: [], manual: [] };
  const entries = Object.values(source.byId).sort((left, right) => entryName(left).localeCompare(entryName(right)));
  for (const entry of entries) {
    const action = actionFor(entry);
    const phase = source.installStateById[entry.extension_id]?.phase ?? "idle";
    if (action.kind !== "update" || action.disabled) {
      plan.manual.push({ entry, reason: action.note || t("react.extensions.bulk_update_not_available", "This update cannot run here.") });
    } else if (phase !== "idle") {
      plan.manual.push({ entry, reason: t("react.extensions.bulk_update_already_running", "Already updating.") });
    } else {
      plan.updatable.push({ entry, addedPermissions: action.addedPermissions ?? [], trustRepository: trustQuestion(entry) });
    }
  }
  return plan;
}

/** The repository whose trust the single Update asks about (its checkbox's condition), or "". */
function trustQuestion(entry: ExtensionCatalogEntry): string {
  const repository = entry.secret_update_repository ?? "";
  return repository && entry.installed_install_id && entry.installed_release_id && entry.installed_descriptor_sha256 ? repository : "";
}

function entryName(entry: ExtensionCatalogEntry): string {
  return entry.name || entry.extension_id;
}

function versionLine(entry: ExtensionCatalogEntry): string {
  return `${entryName(entry)} — v${entry.installed_version} → v${entry.version}`;
}

/** The page header's "Update all (N)" button, its dialog, and the summary once all ended. */
export function useExtensionBulkUpdate(
  source: BulkUpdateSource,
  actionFor: (entry: ExtensionCatalogEntry) => MainAction,
): { button: ReactNode; dialog: ReactNode; summary: ReactNode } {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const [started, setStarted] = useState<string[]>([]);
  // The trust answers, by extension: unset keeps what is already trusted, as on its page.
  const [trust, setTrust] = useState<Record<string, boolean>>({});
  const plan = bulkUpdatePlan(source, actionFor, t);
  const count = plan.updatable.length;
  const asksPermissions = plan.updatable.some((item) => item.addedPermissions.length > 0);

  function trusted(entry: ExtensionCatalogEntry): boolean {
    return trust[entry.extension_id] ?? Boolean(entry.secret_update_repository_trusted);
  }

  function confirm() {
    setOpen(false);
    const ids: string[] = [];
    for (const { entry, trustRepository } of plan.updatable) {
      ids.push(entry.extension_id);
      // The single Update's own call, queued behind the ones before it. As there, an
      // answer is sent only once the box was touched: ticked trusts the repository,
      // cleared withdraws the trust; untouched sends none.
      const answered = trustRepository && entry.extension_id in trust;
      source.onUpdate(entry, answered ? (trust[entry.extension_id] ? trustRepository : "") : undefined);
    }
    setStarted(ids);
    setTrust({});
  }

  const states = started.map((id) => source.installStateById[id]);
  const finished = started.length > 0 && states.every((state) => state && state.phase === "idle" && state.outcome);
  const updated = states.filter((state) => state?.outcome === "updated").length;
  let summary: ReactNode = null;
  if (finished) {
    summary = (
      <DsAlert
        title={t("react.extensions.bulk_update_summary", "Updates finished: {updated} updated, {other} not updated.", {
          updated: String(updated),
          other: String(started.length - updated),
        })}
        tone={updated === started.length ? "success" : "warning"}
      >
        <button className="fs-button sm" onClick={() => setStarted([])} type="button">
          {t("react.extensions.dismiss", "Dismiss")}
        </button>
      </DsAlert>
    );
  }

  const button = source.canAdminister && count > 0 ? (
    <button className="fs-button" data-testid="extensions-update-all" onClick={() => setOpen(true)} type="button">
      {t("react.extensions.update_all_count", "Update all ({count})", { count: String(count) })}
    </button>
  ) : null;
  const dialog = (
      <DsDialog
        closeLabel={t("react.extensions.bulk_update_close", "Close update all")}
        description={t("react.extensions.bulk_update_description", "Each extension is updated in turn, as with its own Update; each row shows its progress.")}
        eyebrow={t("react.extensions.display_extensions_hub", "Extensions hub")}
        footer={
          <>
            <button className="fs-button" onClick={() => setOpen(false)} type="button">
              {t("common.cancel", "Cancel")}
            </button>
            <Button disabled={count === 0} onClick={confirm} type="button" variant="primary">
              {t("react.extensions.bulk_update_confirm", "Update {count} extensions", { count: String(count) })}
            </Button>
          </>
        }
        onClose={() => setOpen(false)}
        open={open}
        title={t("react.extensions.bulk_update_title", "Update all extensions")}
        variant="confirm"
      >
        <ul className="fs-extensions-bulk-list" data-testid="extensions-update-all-list">
          {plan.updatable.map(({ entry, addedPermissions, trustRepository }) => (
            <li key={entry.extension_id}>
              <strong>{versionLine(entry)}</strong>
              {addedPermissions.length ? (
                <span className="fs-ink-secondary">
                  {" "}
                  {t("react.extensions.this_version_also_asks_for", "This version also asks for:")}{" "}
                  {addedPermissions.map((id) => source.permissionLabels[id] || id).join(", ")}.
                </span>
              ) : null}
              {trustRepository ? (
                <DsCheckbox
                  checked={trusted(entry)}
                  onChange={(enabled) => setTrust((current) => ({ ...current, [entry.extension_id]: enabled }))}
                >
                  {t(
                    "react.extensions.trust_secret_updates_from_repository",
                    "Trust future updates from {repository} to use already approved secrets",
                    { repository: trustRepository },
                  )}
                </DsCheckbox>
              ) : null}
            </li>
          ))}
        </ul>
        {asksPermissions ? (
          <DsAlert
            title={t("react.extensions.bulk_update_permissions_confirmed", "Confirming also grants the permissions these versions ask for.")}
            tone="warning"
          />
        ) : null}
        {plan.manual.length ? (
          <>
            <p className="fs-field-label">{t("react.extensions.bulk_update_manual_title", "Not updated here (update them one by one):")}</p>
            <ul className="fs-extensions-bulk-list" data-testid="extensions-update-all-manual">
              {plan.manual.map(({ entry, reason }) => (
                <li key={entry.extension_id}>
                  <strong>{entryName(entry)}</strong> <span className="fs-ink-secondary">{reason}</span>
                </li>
              ))}
            </ul>
          </>
        ) : null}
      </DsDialog>
  );
  return { button, dialog: source.canAdminister ? dialog : null, summary };
}

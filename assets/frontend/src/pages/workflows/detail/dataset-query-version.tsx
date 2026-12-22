import { DsAlert } from "@/components/shared/design-system";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n/useI18n";
import { savedNumber, versionForStep, type SavedQueryRow } from "./dataset-query-version-model";

export function DatasetQueryVersionNotice({
  approved,
  onUse,
  query,
  stepVersion,
}: Readonly<{
  approved: boolean | undefined;
  onUse: (version: number) => void;
  query: SavedQueryRow;
  stepVersion: unknown;
}>) {
  const { t } = useI18n();
  if (!query.query_template_id || query.versioned_by === "extension") return null;
  const version = savedNumber(stepVersion);
  const offered = versionForStep(query);
  const newer = offered && offered > (version ?? 0) ? offered : null;
  return (
    <div className="space-y-2">
      <p className="text-xs text-[var(--fs-text-secondary)]">
        {version
          ? t("react.workflows.query_version_used", "This step uses version {version}. Later changes of the query do not affect it.", { version })
          : t("react.workflows.query_version_before_numbers", "This step was saved before queries had versions. It keeps the query as it was then.")}
      </p>
      {approved === false ? (
        <DsAlert title={t("react.workflows.query_version_not_approved", "This version is not approved yet")} tone="warning">
          {t("react.workflows.query_version_not_approved_help", "Only a test run started by an administrator uses it. Approve it on the page of its dataset.")}
        </DsAlert>
      ) : null}
      {newer ? (
        <DsAlert title={t("react.workflows.query_version_newer", "Version {version} of this query is available", { version: newer })} tone="neutral">
          <Button onClick={() => onUse(newer)} type="button" variant="secondary">
            {t("react.workflows.query_version_move", "Use version {version}", { version: newer })}
          </Button>
        </DsAlert>
      ) : null}
    </div>
  );
}

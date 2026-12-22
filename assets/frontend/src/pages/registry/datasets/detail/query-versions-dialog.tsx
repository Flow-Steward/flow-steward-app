import { useState } from "react";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router";

import { DsAlert, DsBadge, DsDialog, DsFormSelect } from "@/components/shared/design-system";
import { DsLoader } from "@/components/shared/ds-loader";
import { Button } from "@/components/ui/button";
import { useHasPermission } from "@/lib/auth/permissions";
import { useI18n } from "@/lib/i18n/useI18n";
import { firstStringFromUnknownValue } from "@/lib/utils/unknown-values";
import {
  approveDatasetQueryVersion,
  fetchDatasetQueryVersions,
  previewDatasetQueryTemplate,
  type DatasetQueryTemplate,
} from "@/pages/registry/datasets/api";

import {
  isRecord,
  normalizePreviewState,
  parseObjectJson,
  previewParamsJsonForTemplate,
  stringifyJson,
  type QueryPreviewState,
} from "./dataset-detail-helpers";
import { QueryExplanationList } from "./query-explanation";
import { QueryResultSize, QueryResultTable } from "./query-preview-modal";

/** A trial ends below the edge of a long dialog: show what it brought when it appears. */
function showOnArrival(element: HTMLElement | null) {
  element?.scrollIntoView?.({ block: "nearest" });
}

/** The versions of one saved query: what each counts, its trial, and its approval. */
export function QueryVersionsDialog({
  datasetId,
  onClose,
  projectOptions,
  query,
  requiresProject,
}: Readonly<{
  datasetId: string;
  onClose: () => void;
  projectOptions: Array<{ value: string; label: string }>;
  query: DatasetQueryTemplate;
  requiresProject: boolean;
}>) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const mayApprove = useHasPermission("queries.approve");
  const versionsKey = ["registry", "datasets", datasetId, "saved-queries", query.query_template_id, "versions"];
  const versionsQuery = useQuery({
    queryKey: versionsKey,
    queryFn: () => fetchDatasetQueryVersions(query.query_template_id),
  });
  const versions = versionsQuery.data || [];
  const [chosen, setChosen] = useState<number | null>(null);
  const [paramsText, setParamsText] = useState<string | null>(null);
  const [projectId, setProjectId] = useState(projectOptions[0]?.value || "");
  const [trial, setTrial] = useState<{ version: number; result: QueryPreviewState } | null>(null);
  const [error, setError] = useState("");
  const selected = versions.find((item) => item.version === chosen) || versions[0];
  const paramsJson = paramsText ?? (selected ? previewParamsJsonForTemplate(selected) : "{}");
  const failed = t("react.registry.failed_to_preview_saved_query", "Failed to preview saved query.");

  const trialMutation = useMutation({
    mutationFn: async (version: number) => {
      const params = parseObjectJson(paramsJson, t("react.registry.parameters", "parameters"), t);
      const payload = await previewDatasetQueryTemplate(
        query.query_template_id, params, 100, requiresProject ? projectId : undefined, version,
      );
      if (isRecord(payload) && payload.ok === false) {
        const first = Array.isArray(payload.errors) ? payload.errors.filter(isRecord)[0] : undefined;
        throw new Error(firstStringFromUnknownValue([first?.message, first?.code, failed]));
      }
      return { version, result: normalizePreviewState(query.display_name, payload, t) };
    },
    onMutate: () => { setError(""); setTrial(null); },
    onSuccess: setTrial,
    onError: (cause) => setError(cause instanceof Error ? cause.message : failed),
  });
  const approveMutation = useMutation({
    mutationFn: (version: number) => approveDatasetQueryVersion(query.query_template_id, version),
    onMutate: () => setError(""),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["registry", "datasets", datasetId, "saved-queries"] }),
    onError: (cause) => setError(cause instanceof Error ? cause.message : t("react.registry.query_approval_failed", "The version was not approved.")),
  });

  function choose(version: number) {
    setChosen(version);
    setParamsText(null);
    setTrial(null);
    setError("");
  }

  const tried = Boolean(selected && trial?.version === selected.version);
  const needsDecision = Boolean(selected && (!selected.approved || selected.needs_check));
  const busy = trialMutation.isPending || approveMutation.isPending;
  return (
    <DsDialog
      busy={busy}
      description={t("react.registry.query_versions_help", "A workflow keeps the version it was built with. Only an approved version runs in ordinary runs.")}
      eyebrow={t("react.registry.saved_queries", "Saved queries")}
      footer={
        <>
          <button className="fs-button" onClick={onClose} type="button">{t("registry.common.close", "Close")}</button>
          {selected ? (
            <Button
              busy={trialMutation.isPending}
              busyLabel={t("react.workflows.running", "Running…")}
              disabled={busy || (requiresProject && !projectId)}
              onClick={() => trialMutation.mutate(selected.version)}
              type="button"
              variant={needsDecision && mayApprove && tried ? "secondary" : "primary"}
            >
              {t("react.registry.query_try", "Try it")}
            </Button>
          ) : null}
          {selected && needsDecision && mayApprove ? (
            <Button
              busy={approveMutation.isPending}
              busyLabel={t("settings.retention.saving", "Saving…")}
              disabled={busy || !tried}
              onClick={() => approveMutation.mutate(selected.version)}
              type="button"
              variant={tried ? "primary" : "secondary"}
            >
              {selected.approved
                ? t("react.registry.query_still_right", "Still right")
                : t("react.registry.query_approve", "Approve")}
            </Button>
          ) : null}
        </>
      }
      onClose={onClose}
      open
      title={query.display_name}
    >
      <div className="fs-dialog-form">
        {error ? <div ref={showOnArrival}><DsAlert title={error} tone="danger" /></div> : null}
        {versionsQuery.isLoading ? <DsLoader variant="wide-block" /> : null}
        {versionsQuery.isError ? <DsAlert title={t("react.registry.query_versions_failed", "The versions could not be loaded.")} tone="danger" /> : null}
        {selected ? (
          <>
            <div className="fs-field full">
              <span className="fs-field-label">{t("registry.data_contracts.column.version", "Version")}</span>
              <DsFormSelect
                ariaLabel={t("registry.data_contracts.column.version", "Version")}
                disabled={busy}
                name="saved_query_version"
                onChange={(value) => choose(Number(value))}
                options={versions.map((item) => ({
                  value: String(item.version),
                  label: item.approved
                    ? t("react.registry.query_version_approved_option", "Version {version}, approved", { version: item.version })
                    : t("react.registry.query_version_waiting_option", "Version {version}, waiting for approval", { version: item.version }),
                }))}
                value={String(selected.version)}
              />
              <span className="fs-field-helper">
                {t("react.registry.query_version_saved_by", "Saved by {author}.", { author: selected.created_by || "-" })}{" "}
                {selected.approved_by ? t("react.registry.query_version_approved_by", "Approved by {author}.", { author: selected.approved_by }) : null}
              </span>
            </div>
            {selected.needs_check ? (
              <DsAlert title={t("react.registry.query_check_this", "Check this: a definition it relies on has changed")} tone="warning">
                {t("react.registry.query_check_this_help", "Try the query and compare it with the new text. If it is still right, confirm it. If not, edit the query, which saves a new version.")}
              </DsAlert>
            ) : null}
            <div className="fs-field full"><QueryExplanationList value={selected.explanation_jsonb} /></div>
            {selected.knowledge_cards.length ? (
              <div className="fs-field full">
                <span className="fs-field-label">{t("react.registry.query_definitions", "Definitions from the knowledge base")}</span>
                <ul className="grid gap-2">
                  {selected.knowledge_cards.map((card) => (
                    <li className="flex flex-wrap items-center gap-2" key={card.card_id}>
                      {card.path ? <Link className="fs-link" to={card.path}>{card.title}</Link> : <span>{card.title}</span>}
                      {card.status === "current" ? null : (
                        <DsBadge tone="orange">
                          {card.status === "changed" ? t("react.registry.query_card_changed", "changed") : t("react.registry.query_card_withdrawn", "no longer published")}
                        </DsBadge>
                      )}
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
            <div className="fs-field full">
              <span className="fs-field-label">
                {selected.query_language === "json" ? t("react.registry.json_query_definition", "JSON query definition") : t("react.registry.sql_query", "SQL query")}
              </span>
              <pre className="fs-code-value max-w-full overflow-x-auto whitespace-pre-wrap break-words">
                {firstStringFromUnknownValue([selected.query_definition_jsonb.sql, stringifyJson(selected.query_definition_jsonb)])}
              </pre>
            </div>
            {requiresProject ? (
              <div className="fs-field full">
                <span className="fs-field-label">{t("events.columns.project", "Project")}</span>
                <DsFormSelect
                  ariaLabel={t("events.columns.project", "Project")}
                  disabled={busy}
                  name="saved_query_version_project"
                  onChange={setProjectId}
                  options={projectOptions}
                  placeholder={t("extensions.detail.select_project", "Select a project")}
                  value={projectId}
                />
              </div>
            ) : null}
            {isRecord(selected.params_schema_jsonb.properties) && Object.keys(selected.params_schema_jsonb.properties).length ? (
              <div className="fs-field full">
                <label className="fs-field-label" htmlFor="saved-query-version-parameters">{t("react.registry.query_trial_values", "Values for the trial")}</label>
                <textarea
                  className="fs-textarea fs-code-value"
                  id="saved-query-version-parameters"
                  onChange={(event) => { setParamsText(event.target.value); setTrial(null); }}
                  value={paramsJson}
                />
              </div>
            ) : null}
            {tried && trial ? (
              <div className="fs-field full" data-testid="query-version-trial" ref={showOnArrival}>
                <span className="fs-field-label">{t("react.registry.query_trial_result", "Result of the trial")}</span>
                <span className="fs-field-helper"><QueryResultSize previewState={trial.result} /></span>
                <QueryResultTable previewState={trial.result} />
              </div>
            ) : needsDecision && mayApprove ? (
              <span className="fs-field-helper full">{t("react.registry.query_try_first", "Try the query first. You approve what you have seen.")}</span>
            ) : null}
            {needsDecision && !mayApprove ? (
              <span className="fs-field-helper full">{t("react.registry.query_waits_for_administrator", "An administrator tries and approves this version.")}</span>
            ) : null}
          </>
        ) : null}
      </div>
    </DsDialog>
  );
}

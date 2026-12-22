import { useState, type ReactNode } from "react";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { FileText } from "lucide-react";

import { DsAlert, DsCard } from "@/components/shared/design-system";
import { Button } from "@/components/ui/button";
import { useWorkflowPermissions } from "@/lib/auth/project-permissions";
import { fetchJson } from "@/lib/http/client";
import { useI18n } from "@/lib/i18n/useI18n";
import { formatDateTime } from "@/lib/time/date-time-format";
import { acknowledgeJob, cancelJob, restartJob, unacknowledgeJob } from "@/pages/jobs/detail/api";
import { isCancellableJobStatus } from "@/pages/jobs/detail/job-action-policy";
import { JobReportDownloadButton } from "@/pages/jobs/detail/job-report-download-button";
import { useJobReportDownload } from "@/pages/jobs/detail/use-job-report-download";
import { jobStatusGroup } from "@/pages/jobs/status-groups";

const TERMINAL_STATUSES = new Set(["failed", "completed", "cancelled", "max_iterations"]);
const ACKNOWLEDGEABLE_GROUPS = new Set(["failed", "stuck"]);

/** The answer of POST /api/reports/generate, as far as this page shows it. */
type GeneratedReport = { id?: string | null; summary_text?: string; created_at?: string; status?: string };

function generateJobReport(jobId: string) {
  return fetchJson<GeneratedReport>("/api/reports/generate", {
    method: "POST",
    body: JSON.stringify({ report_type: "job_summary", params: { job_id: jobId }, persist: true }),
  });
}

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : "";
}

/**
 * What a person may do with one job of a section, each decided by their role in the
 * job's workflow (ADR 0076 §8c, a role of a place included) and the job's state, as on
 * the full job page: Acknowledge, Cancel and Restart with `jobs.write`, Generate report
 * with `reports.write` and the report download with `reports.read`.
 */
export function useOperatorJobActions({
  projectId,
  workflowId,
  jobId,
  status,
  acknowledged,
  onRestarted,
}: Readonly<{
  projectId: string;
  workflowId: string;
  jobId: string;
  status: string;
  acknowledged: boolean;
  onRestarted?: (jobId: string) => void;
}>): { actions: ReactNode; panel: ReactNode; canOpenDetails: boolean } {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const held = useWorkflowPermissions(projectId, workflowId);
  const canWrite = held.has("jobs.write");
  const canGenerate = held.has("reports.write");
  const canDownload = held.has("reports.read");
  const [error, setError] = useState("");
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["operator", "review", jobId] });
  const cancel = useMutation({
    mutationFn: () => cancelJob(jobId),
    onMutate: () => setError(""),
    onError: (failure) => setError(errorText(failure) || t("react.jobs.cancel_request_failed", "Cancel request failed.")),
    onSuccess: refresh,
  });
  const restart = useMutation({
    mutationFn: () => restartJob(jobId),
    onMutate: () => setError(""),
    onError: (failure) => setError(errorText(failure) || t("react.jobs.restart_request_failed", "Restart request failed.")),
    onSuccess: (payload) => {
      const next = String(payload?.new_job_id ?? "").trim();
      if (next) onRestarted?.(next);
      else void refresh();
    },
  });
  const acknowledge = useMutation({
    mutationFn: (next: boolean) => (next ? acknowledgeJob(jobId) : unacknowledgeJob(jobId)),
    onMutate: () => setError(""),
    onError: (failure) => setError(errorText(failure) || t("react.jobs.acknowledge_request_failed", "Acknowledge request failed.")),
    onSuccess: refresh,
  });
  const report = useMutation({ mutationFn: () => generateJobReport(jobId) });
  const download = useJobReportDownload(canDownload && jobId ? `/api/jobs/${encodeURIComponent(jobId)}/report` : "");
  const confirmed = (text: string) => globalThis.window === undefined || globalThis.confirm(text);

  const actions = (
    <>
      {canDownload ? <JobReportDownloadButton className="fs-button secondary" controller={download} testId="operator-job-download-report" /> : null}
      {canGenerate ? (
        <Button
          busy={report.isPending}
          busyLabel={t("react.operator_job.generating_report", "Generating…")}
          data-testid="operator-job-generate-report"
          onClick={() => report.mutate()}
          type="button"
          variant="secondary"
        >
          <FileText aria-hidden="true" />
          {t("react.operator_job.generate_report", "Generate report")}
        </Button>
      ) : null}
      {canWrite && ACKNOWLEDGEABLE_GROUPS.has(jobStatusGroup(status) || "") ? (
        <Button
          busy={acknowledge.isPending}
          busyLabel={t("react.settings.updating", "Updating…")}
          data-testid="operator-job-acknowledge"
          onClick={() => acknowledge.mutate(!acknowledged)}
          type="button"
          variant="secondary"
        >
          {acknowledged ? t("react.jobs.unacknowledge", "Unacknowledge") : t("react.jobs.acknowledge", "Acknowledge")}
        </Button>
      ) : null}
      {canWrite && isCancellableJobStatus(status) ? (
        <Button
          busy={cancel.isPending}
          busyLabel={t("react.jobs.cancelling", "Cancelling…")}
          data-testid="operator-job-cancel"
          onClick={() => {
            if (confirmed(t("react.jobs.confirm_cancel_current_run", "Cancel this job? The current run will stop."))) cancel.mutate();
          }}
          type="button"
          variant="accent"
        >
          {t("registry.workflow_detail.automation.action.cancel_job", "Cancel job")}
        </Button>
      ) : null}
      {canWrite && TERMINAL_STATUSES.has(status) ? (
        <Button
          busy={restart.isPending}
          busyLabel={t("react.jobs.restarting", "Restarting…")}
          data-testid="operator-job-restart"
          onClick={() => {
            if (confirmed(t("react.jobs.confirm_restart_same_parameters", "Restart this job with the same task parameters?"))) restart.mutate();
          }}
          type="button"
          variant="secondary"
        >
          {t("react.jobs.restart_job", "Restart job")}
        </Button>
      ) : null}
    </>
  );
  const generated = report.data;
  const panel = (
    <>
      {error ? <DsAlert title={error} tone="danger" /> : null}
      {report.isError ? (
        <DsAlert title={t("react.operator_job.report_failed", "The report was not generated")} tone="danger">
          {errorText(report.error)}
        </DsAlert>
      ) : null}
      {generated ? (
        <DsCard
          description={generated.created_at ? formatDateTime(generated.created_at) : undefined}
          testId="operator-job-report"
          title={t("react.operator_job.report", "Report")}
        >
          <p className="whitespace-pre-wrap text-sm" data-testid="operator-job-report-summary">
            {generated.summary_text || t("react.operator_job.report_empty", "The report has no summary.")}
          </p>
        </DsCard>
      ) : null}
    </>
  );
  return { actions, panel, canOpenDetails: canWrite || held.has("jobs.read") };
}

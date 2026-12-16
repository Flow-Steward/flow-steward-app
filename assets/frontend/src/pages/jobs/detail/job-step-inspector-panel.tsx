import { executionStepBadgeLabel, executionStepStatusLabel, executionStepTone, formatStepDuration } from "./job-detail-execution";
import "./job-detail.css";
import { jobProjectionText } from "./job-detail-view-model";
import { useI18n } from "@/lib/i18n/useI18n";
import { fallbackContext, type I18nContextValue } from "@/lib/i18n/context";
import { X } from "lucide-react";
import type { ReactNode } from "react";
import { Link } from "react-router";
import { DsBadge, DsCard } from "@/components/shared/design-system";
import { fetchJobStepOutputValue } from "./api";
import { CopyValueButton, firstReadableText, humanizeDiagnosticLabel, listFromUnknown, normalizeTimestamp, objectOrEmpty, type Entity } from "./job-detail-core";
import { ReadableDataFields, ReadableFileList } from "./readable-data-fields";
import { collectEvidenceItems } from "./job-review-evidence";

function providerProcessingTimeLabel(value: string, unit: string, t: I18nContextValue["t"] = fallbackContext.t): string {
  if (!value) return "";
  return unit ? `${value} ${unit}` : t("react.jobs.value1_unit_not_declared", "{value1} (unit not declared)", { value1: String(value) });
}

/** Where the connection's credential came from; the value itself is never recorded. */
function credentialSourceLabel(source: unknown, t: I18nContextValue["t"]): string {
  if (source === "run") return t("react.jobs.credential_from_run", "Supplied with this run");
  return source === "connection" ? t("react.jobs.credential_from_connection", "Saved in the connection") : "";
}

const TECHNICAL_STEP_FIELD_KEYS = new Set([
  "connection_ref",
  "continuation_token",
  "cursor",
  "next_cursor",
  "page_token",
]);

function userFacingStepFields(value: unknown): Entity {
  return Object.fromEntries(
    Object.entries(objectOrEmpty(value)).filter(([key]) => {
      const normalized = key.trim().toLowerCase();
      return !TECHNICAL_STEP_FIELD_KEYS.has(normalized) && !normalized.endsWith("_cursor");
    }),
  );
}

/** A value set verbatim in code type inside a sentence that names it ("Saved file to state.x"). */
function TextWithCode({ text, code }: Readonly<{ text: string; code: string }>) {
  const at = code ? text.indexOf(code) : -1;
  if (at < 0) return <>{text}</>;
  return <>{text.slice(0, at)}<code className="job-code">{code}</code>{text.slice(at + code.length)}</>;
}

export function InspectorField({
  children,
  copy = false,
  label,
  testId,
  value,
  variant,
}: Readonly<{
  /** Shown instead of the text value, such as a status badge. */
  children?: ReactNode;
  copy?: boolean;
  label: string;
  testId?: string;
  value: string;
  /** Code type for URLs, paths and actions; even figures for dates, counts and durations. */
  variant?: "code" | "number";
}>) {
  if (!value) {
    return null;
  }
  return (
    <div className="job-fact">
      <dt>{label}</dt>
      <dd className={variant === "code" ? "is-code" : variant === "number" ? "is-number" : undefined}>
        <span className="min-w-0 flex-1" data-testid={testId}>
          {children ?? value}
        </span>
        {copy ? <CopyValueButton label={label} value={value} /> : null}
      </dd>
    </div>
  );
}

export function StepInspectorPanel({
  jobId = "",
  onClose,
  selectedStep,
  testId,
  timezone,
}: Readonly<{
  /** Enables "Show full text" for outputs the preview cut short. */
  jobId?: string;
  onClose?: () => void;
  selectedStep: Entity | null;
  testId: string;
  /** The reader's time zone, as the run overview uses it. */
  timezone?: string;
}>) {
  const { t } = useI18n();
  if (!selectedStep) {
    return (
      <DsCard
        className="min-w-0"
        description={t("react.jobs.select_a_step_from_the_execution_waterfall", "Select a step from the execution steps.")}
        testId={testId}
        title={t("react.jobs.step_inspector", "Step inspector")}
      >
        <p className="fs-empty-copy">{t("react.jobs.no_execution_step_is_selected", "No execution step is selected.")}</p>
      </DsCard>
    );
  }

  const stepMessageId = firstReadableText(selectedStep.message_id);
  const title = firstReadableText(
    selectedStep.title,
    selectedStep.display_name,
    selectedStep.step_name,
    selectedStep.name,
    t("registry.workflow_detail.step.drawer_title", "Step"),
  );
  const status = executionStepStatusLabel(selectedStep, t);
  const groupId = firstReadableText(selectedStep.group_id);
  const group = groupId ? humanizeDiagnosticLabel(groupId) : "";
  // A step run by its own kind (control flow, transform, an extension action)
  // has no agent: it shows its step type, and a tool and action when it used
  // one. An agent step shows the agent and its skill.
  const stepType = jobProjectionText(selectedStep, "step_type_label", t);
  const agent = stepType
    ? ""
    : firstReadableText(
        selectedStep.agent_label,
        selectedStep.agent,
        selectedStep.agent_id,
        selectedStep.agent_display_name,
      );
  const skill = agent ? firstReadableText(selectedStep.skill_label, selectedStep.skill) : "";
  const tool = firstReadableText(selectedStep.tool_label, selectedStep.tool, selectedStep.tool_name);
  // A step that called an extension names the extension; "tool" is for MCP and system tools.
  const toolFieldLabel = selectedStep.tool_kind === "extension"
    ? t("extension_page.extension_fallback", "Extension")
    : t("registry.tools.title_single", "Tool");
  const operation = firstReadableText(selectedStep.operation_label, selectedStep.operation_id);
  const model = firstReadableText(selectedStep.model, selectedStep.model_name, selectedStep.model_used);
  const attempt = firstReadableText(selectedStep.attempt, selectedStep.attempt_no, selectedStep.retry_no);
  const started = firstReadableText(selectedStep.started_at, selectedStep.started);
  const finished = firstReadableText(selectedStep.finished_at, selectedStep.completed_at, selectedStep.finished);
  const duration = firstReadableText(selectedStep.duration_display, selectedStep.duration_ms, selectedStep.elapsed_ms);
  const providerProcessingTime = firstReadableText(selectedStep.provider_processing_time);
  const providerProcessingTimeUnit = firstReadableText(selectedStep.provider_processing_time_unit);
  const summary = firstReadableText(jobProjectionText(selectedStep, "summary", t), selectedStep.description);
  const result = firstReadableText(selectedStep.result, selectedStep.output_summary);
  const message = firstReadableText(selectedStep.message, selectedStep.content_preview);
  const failure = firstReadableText(
    selectedStep.error,
    selectedStep.error_text,
    selectedStep.failure_reason,
    selectedStep.last_error,
  );
  const nextAction = firstReadableText(selectedStep.next, selectedStep.next_action);
  const childJobId = firstReadableText(selectedStep.child_job_id);
  const childRunTitle = firstReadableText(selectedStep.child_run_title);
  const evidenceItems = collectEvidenceItems(selectedStep, t);
  const inputs = userFacingStepFields(
    selectedStep.inputs || selectedStep.input || selectedStep.input_payload,
  );
  const outputs = userFacingStepFields(
    selectedStep.outputs || selectedStep.output || selectedStep.output_payload,
  );
  const inputArtifacts = listFromUnknown(selectedStep.input_artifacts);
  const outputArtifacts = listFromUnknown(selectedStep.output_artifacts);
  const isHttpRequest = selectedStep.step_type_label_key === "react.workflows.http_request";
  const savedOutput = isHttpRequest ? objectOrEmpty(selectedStep.saved_output) : {};
  const savedTarget = firstReadableText(savedOutput.target);
  const hasSavedValue = Boolean(savedTarget) && Object.hasOwn(savedOutput, "value");
  const savedValueIsFile = savedOutput.is_file === true;

  return (
    <article className="fs-card min-w-0" data-testid={testId}>
      <header className="fs-card-header">
        <div className="flex min-w-0 items-start justify-between gap-3">
          <div className="min-w-0">
            <h2 className="fs-card-title break-words">{title}</h2>
            <p className="fs-card-description job-step-meta">
              {firstReadableText(summary, status)}
            </p>
          </div>
          {onClose ? (
            <button
              aria-label={t("react.jobs.close_step_inspector", "Close step inspector")}
              className="fs-icon-button"
              onClick={onClose}
              type="button"
            >
              <X aria-hidden="true" />
            </button>
          ) : null}
        </div>
      </header>
      <div className="fs-card-body space-y-3">
        <dl className="job-facts job-facts--two">
          <InspectorField label={t("account_settings.card.status", "Status")} value={status}>
            <DsBadge tone={executionStepTone(selectedStep)}>{executionStepBadgeLabel(selectedStep, t)}</DsBadge>
          </InspectorField>
          <InspectorField label={t("events.columns.group", "Group")} value={group} />
          <InspectorField label={t("react.jobs.step_type", "Step type")} value={stepType} />
          <InspectorField label={t("events.columns.agent", "Agent")} value={agent} />
          <InspectorField label={t("registry.skills.title_single", "Skill")} value={skill} />
          <InspectorField label={toolFieldLabel} value={tool} />
          <InspectorField label={t("registry.agent_detail.changelog.action", "Action")} value={operation} variant="code" />
          <InspectorField label={t("react.jobs.credential_used", "Credential used")} value={credentialSourceLabel(selectedStep.credential_source, t)} />
          <InspectorField label={t("project_edit.ai_models.model", "Model")} value={model} />
          <InspectorField label={t("react.jobs.attempt", "Attempt")} value={attempt} variant="number" />
          <InspectorField label={t("project_detail.jobs.grid.started", "Started")} value={started ? normalizeTimestamp(started, timezone) : ""} variant="number" />
          <InspectorField label={t("react.jobs.finished_2", "Finished")} value={finished ? normalizeTimestamp(finished, timezone) : ""} variant="number" />
          <InspectorField label={t("jobs.columns.duration", "Duration")} value={formatStepDuration(duration) || t("react.jobs.not_recorded", "Not recorded")} variant="number" />
          <InspectorField
            label={t("react.jobs.provider_processing_time", "Provider processing time")}
            value={providerProcessingTimeLabel(providerProcessingTime, providerProcessingTimeUnit, t)}
            variant="number"
          />
        </dl>
        {childJobId ? (
          <p className="text-sm fs-ink-primary">
            <Link className="fs-link" data-testid={`${testId}-child-run-link`} to={`/jobs/${encodeURIComponent(childJobId)}`}>
              {childRunTitle
                ? t("react.jobs.open_the_run_behind_this_step_titled", "Open the run behind this step: {title}", { title: childRunTitle })
                : t("react.jobs.open_the_run_behind_this_step", "Open the run behind this step")}
            </Link>
          </p>
        ) : null}

        <section className="space-y-2" aria-labelledby={`${testId}-inputs-heading`}>
          <h3 className="text-sm font-semibold fs-ink-primary" id={`${testId}-inputs-heading`}>
            {t("registry.agent_detail.io.inputs", "Inputs")} </h3>
          <ReadableDataFields emptyText={t("react.jobs.no_step_inputs", "No step inputs were recorded.")} fieldLabelKeys={objectOrEmpty(selectedStep.input_field_label_keys)} value={inputs} />
        </section>

        {inputArtifacts.length ? (
          <section className="space-y-2" aria-labelledby={`${testId}-input-files-heading`}>
            <h3 className="text-sm font-semibold fs-ink-primary" id={`${testId}-input-files-heading`}>
              {t("react.jobs.input_files", "Input files")} </h3>
            <ReadableFileList files={inputArtifacts} />
          </section>
        ) : null}

        {hasSavedValue ? (
          <section className="space-y-2" aria-labelledby={`${testId}-saved-response-heading`}>
            <h3 className="text-sm font-semibold fs-ink-primary" id={`${testId}-saved-response-heading`}>
              {savedValueIsFile
                ? t("react.jobs.http_saved_file", "Saved file")
                : t("react.jobs.http_saved_response", "Saved response")}
            </h3>
            <p className="text-sm fs-ink-secondary">
              <TextWithCode
                code={savedTarget}
                text={savedValueIsFile
                  ? t("react.jobs.http_saved_file_target", "Saved file to {target}", { target: savedTarget })
                  : t("react.jobs.http_saved_body_target", "Saved to {target}", { target: savedTarget })}
              />
            </p>
            {savedValueIsFile ? (
              <p className="text-sm fs-ink-secondary">
                {t("react.jobs.http_saved_file_guidance", "An artifact handle is stored at this target.")}
              </p>
            ) : (
              <>
                <p className="text-sm fs-ink-secondary">
                  {t("react.jobs.http_saved_body_guidance", "Later steps select {target} directly; do not append .body.", { target: savedTarget })}
                </p>
                <ReadableDataFields value={{ value: savedOutput.value }} />
              </>
            )}
          </section>
        ) : null}

        <section className="space-y-2" aria-labelledby={`${testId}-outputs-heading`}>
          <h3 className="text-sm font-semibold fs-ink-primary" id={`${testId}-outputs-heading`}>
            {isHttpRequest
              ? t("react.jobs.http_response_diagnostics", "HTTP response diagnostics")
              : t("registry.agent_detail.io.outputs", "Outputs")} </h3>
          <ReadableDataFields
            emptyText={t("react.jobs.no_step_outputs", "No step outputs were recorded.")}
            fieldLabelKeys={objectOrEmpty(selectedStep.output_field_label_keys)}
            loadFullValue={stepMessageId && jobId
              ? async (field) => (await fetchJobStepOutputValue(jobId, stepMessageId, field)).value
              : undefined}
            value={outputs}
          />
        </section>

        {outputArtifacts.length ? (
          <section className="space-y-2" aria-labelledby={`${testId}-output-files-heading`}>
            <h3 className="text-sm font-semibold fs-ink-primary" id={`${testId}-output-files-heading`}>
              {t("react.jobs.generated_files", "Generated files")} </h3>
            <ReadableFileList files={outputArtifacts} />
          </section>
        ) : null}

        {/* No Summary block: the line under the step's title already says it, word for word.
            Result, Message and Next action follow the same rule: a text already shown is not repeated. */}
        {[
          [t("jobs.detail.inspector.result", "Result"), result],
          [t("registry.workflow_detail.field.message", "Message"), message],
          [t("jobs.detail.next_action.title", "Next action"), nextAction],
        ]
          .filter(([, value], index, rows) => Boolean(value) && value.trim() !== firstReadableText(summary, status).trim()
            && !rows.slice(0, index).some(([, earlier]) => earlier.trim() === value.trim()))
          .map(([label, value]) => (
            <div
              className="min-w-0 fs-surface-radius border border-subtle fs-surface-inset px-3 py-2 text-sm fs-ink-primary"
              key={label}
            >
              <p className="text-xs uppercase tracking-[0.14em] fs-ink-tertiary">{label}</p>
              <p className="mt-1 break-words">{value}</p>
            </div>
          ))}

        {failure ? (
          <section className="space-y-2" aria-labelledby={`${testId}-errors-heading`}>
            <h3 className="text-sm font-semibold fs-ink-primary" id={`${testId}-errors-heading`}>
              {t("extension_page.validation.errors", "Errors")} </h3>
            <div className="fs-surface-radius border border-danger fs-card-danger px-3 py-2 text-sm fs-ink-primary">
              <p className="break-words">{failure}</p>
            </div>
          </section>
        ) : null}

        {evidenceItems.length ? (
          <div className="min-w-0 fs-surface-radius border border-subtle fs-surface-inset px-3 py-2 text-sm fs-ink-primary">
            <p className="text-xs uppercase tracking-[0.14em] fs-ink-tertiary">{t("react.jobs.artifacts", "Artifacts")}</p>
            <ul className="mt-2 space-y-2">
              {evidenceItems.map((item) => (
                <li className="min-w-0" key={item.key}>
                  <p className="font-medium fs-ink-primary">{item.label}</p>
                  {item.href ? (
                    <a className="fs-link mt-1 block break-all" href={item.href}>
                      {item.summary}
                    </a>
                  ) : (
                    <p className="mt-1 break-words fs-ink-secondary">{item.summary}</p>
                  )}
                </li>
              ))}
            </ul>
          </div>
        ) : null}
      </div>
    </article>
  );
}

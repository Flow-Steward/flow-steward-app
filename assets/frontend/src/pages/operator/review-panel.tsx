import { ChevronLeft, ChevronRight } from "lucide-react";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router";

import { FilePreview } from "@/components/file-preview/file-preview";
import { filePreviewKind, filePreviewUrl, previewTooLarge } from "@/components/file-preview/file-preview-model";
import { isReport, ReportView } from "@/components/report";
import { useReportLabels } from "@/components/report/use-report-labels";
import { DsAlert, DsBadge, DsCard } from "@/components/shared/design-system";
import type { FormFieldView, FormValues } from "@/components/workflow-inputs/form-field";
import { WorkflowInputFields } from "@/components/workflow-inputs/workflow-input-fields";
import { Button } from "@/components/ui/button";
import { useFilePreviewMaxBytes } from "@/lib/auth/file-preview-limit";
import { useI18n } from "@/lib/i18n/useI18n";
import { ignoreAsyncResult } from "@/lib/utils/async";
import { submitApprovalDecision, type ApprovalDecisionPayload } from "@/pages/jobs/detail/api";
import { JobFileItem } from "@/pages/jobs/detail/job-detail-file-preview";
import { ReadableDataFields } from "@/pages/jobs/detail/readable-data-fields";

import { OperatorPageShell } from "./operator-page-shell";

import {
  gateActions,
  reviewConflict,
  reviewEdits,
  reviewFieldError,
  reviewFileUrl,
  reviewFieldFiles,
  reviewFormField,
  reviewFormValues,
  reviewNumberProblems,
  reviewValueChanged,
  type JobReview,
  type ReviewField,
  type ReviewFile,
} from "./review-model";

/**
 * One original file at a time, with its preview, and paging through several.
 * The page draws the preview itself (ADR 0080), the browser's PDF viewer never.
 */
export function ReviewOriginal({
  jobId,
  files,
  layout = "inline",
}: Readonly<{
  jobId: string;
  files: readonly ReviewFile[];
  /** "pane": the review page's left column, a bar over a scrolling preview. */
  layout?: "inline" | "pane";
}>) {
  const { t } = useI18n();
  const maxBytes = useFilePreviewMaxBytes();
  const [index, setIndex] = useState(0);
  if (!files.length) return null;
  const at = Math.min(index, files.length - 1);
  const file = files[at];
  const href = reviewFileUrl(jobId, file);
  const kind = previewTooLarge(file, maxBytes) ? "" : filePreviewKind(file);
  const preview = kind ? filePreviewUrl(href) : "";
  const name = file.filename || t("react.operator_review.original", "Original");
  const pager =
    files.length > 1 ? (
      <div className="fs-operator-original-pager">
        <button
          aria-label={t("react.operator_review.previous_file", "Previous file")}
          className="fs-icon-button"
          disabled={at === 0}
          onClick={() => setIndex(at - 1)}
          type="button"
        >
          <ChevronLeft aria-hidden="true" />
        </button>
        <span>{t("react.operator_review.file_position", "File {position} of {total}", { position: String(at + 1), total: String(files.length) })}</span>
        <button
          aria-label={t("react.operator_review.next_file", "Next file")}
          className="fs-icon-button"
          disabled={at >= files.length - 1}
          onClick={() => setIndex(at + 1)}
          type="button"
        >
          <ChevronRight aria-hidden="true" />
        </button>
      </div>
    ) : null;
  const item = <JobFileItem file={{ ...file, download_url: href }} fallbackName={name} preview={false} />;
  const shown = kind && preview ? <FilePreview key={preview} kind={kind} name={name} url={preview} /> : null;
  return (
    <div className="fs-operator-original" data-layout={layout} data-testid="review-original">
      {layout === "pane" ? (
        <>
          <div className="fs-operator-original-bar">
            {pager}
            {item}
          </div>
          <div className="fs-operator-original-canvas">{shown}</div>
        </>
      ) : (
        <>
          {pager}
          {item}
          {shown}
        </>
      )}
    </div>
  );
}

function shownValue(value: unknown, t: ReturnType<typeof useI18n>["t"]): string {
  if (value === undefined || value === null || value === "") return t("react.operator_review.empty_value", "empty");
  if (typeof value === "boolean") return value ? t("react.operator.filter_yes", "Yes") : t("react.operator.filter_no", "No");
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

/** A job's file values with their name, size, preview and download. */
export function JobValueFiles({ jobId, files }: Readonly<{ jobId: string; files: ReviewFile[] }>) {
  return (
    <div className="grid gap-2">
      {files.map((file, index) => (
        <JobFileItem file={{ ...file, download_url: reviewFileUrl(jobId, file) }} key={`${file.artifact_id}-${index}`} />
      ))}
    </div>
  );
}

/** A field the form cannot edit: its value, read-only. */
function ReadOnlyReviewValue({ field, value, jobId }: Readonly<{ field: ReviewField; value: unknown; jobId: string }>) {
  const files = reviewFieldFiles(field, value);
  const reportLabels = useReportLabels();
  if (isReport(value)) {
    return (
      <section aria-label={field.label || field.name} className="fs-field fs-workflow-field" data-field={field.name}>
        <span className="fs-field-label">{field.label || field.name}</span>
        <ReportView labels={reportLabels} report={value} />
      </section>
    );
  }
  return (
    <div className="fs-field fs-workflow-field" data-field={field.name}>
      <span className="fs-field-label">{field.label || field.name}</span>
      {files.length ? (
        <JobValueFiles files={files} jobId={jobId} />
      ) : (
        <ReadableDataFields value={{ [field.label || field.name]: value }} />
      )}
    </div>
  );
}

type Decided = { approved: boolean; status: string; actor: string };

/**
 * The review of an Approval step with fields (ADR 0075): originals and
 * submissions on the left, and review fields as their own widgets on the right. An
 * edited field says it was corrected and what it held; a refused value is
 * shown at its field. Who may only read sees the same page without inputs or
 * buttons. Ctrl+Enter (Cmd+Enter) approves and opens the next job.
 */
export function OperatorReviewPanel({
  review,
  head,
  back,
  original,
  submitted,
  onApprovedNext,
  onSkip,
  onDecided,
}: Readonly<{
  review: JobReview;
  /** The panel's heading: title, what to do and the steps through the list. */
  head?: ReactNode;
  /** The way back to the list, kept in the panel's footer beside the decision. */
  back?: { to: string; label: string };
  original: ReactNode;
  submitted: ReactNode;
  /** After "Approve and next": open the next job of the list. */
  onApprovedNext: () => void;
  /** Leave this one undecided and open the next job. */
  onSkip?: () => void;
  onDecided?: () => void;
}>) {
  const { t } = useI18n();
  const gate = review.gate;
  const captured = gate?.review;
  const reviewJobId = gate?.job_id ?? "";
  const payload = gate?.payload ?? {};
  const canDecide = review.access === "decide";
  // Only the decisions the gate allows, as the existing review panel does.
  const actions = gateActions(gate);
  const canApprove = canDecide && actions.has("approve");
  const canReject = canDecide && actions.has("reject");
  const fields = useMemo(() => captured?.fields ?? [], [captured]);
  const capturedValues = useMemo(() => captured?.values ?? {}, [captured]);
  // Lists of plain values are edited as rows; the decision sends them back as lists.
  const initial = useMemo(() => reviewFormValues(fields, capturedValues), [fields, capturedValues]);
  const formFields = useMemo(() => {
    const shown: FormFieldView[] = [];
    const other: ReviewField[] = [];
    for (const field of fields) {
      const form = reviewFormField(field);
      if (form && !isReport(capturedValues[field.name]) && (field.editable || !reviewFieldFiles(field, capturedValues[field.name]).length)) shown.push(form);
      else other.push(field);
    }
    return { shown, other };
  }, [capturedValues, fields]);
  const readOnly = useMemo(() => new Set(fields.filter((field) => !field.editable).map((field) => field.name)), [fields]);
  const [values, setValues] = useState<FormValues>(initial);
  const [comment, setComment] = useState("");
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [formError, setFormError] = useState("");
  const [pending, setPending] = useState<"approve" | "approve_next" | "reject" | null>(null);
  const [decided, setDecided] = useState<Decided | null>(null);

  const approveLabel = String(payload.approve_label || "") || t("jobs.actions.approve", "Approve");
  const rejectLabel = String(payload.reject_label || "") || t("jobs.detail.review.reject", "Reject");
  const message = String(payload.message || "");

  async function decide(mode: "approve" | "approve_next" | "reject") {
    if (!canDecide || pending || decided || !gate) return;
    setFormError("");
    if (!gate.thread_id || !gate.approval_id) {
      setFormError(t("react.jobs.this_approval_gate_has_no_approval_id_recorded_refresh_before_deciding", "This approval gate has no approval ID recorded. Refresh before deciding."));
      return;
    }
    const approved = mode !== "reject";
    if (approved ? !canApprove : !canReject) return;
    if (!approved && !comment.trim()) {
      setFormError(t("react.jobs.rejection_comment_required", "A rejection comment is required for this review gate."));
      return;
    }
    if (approved) {
      const numbers = reviewNumberProblems(fields, initial, values);
      if (numbers.length) {
        const errors: Record<string, string> = {};
        for (const entry of numbers) {
          if (entry.code === "row_invalid_number") {
            const sub = formFields.shown.find((field) => field.name === entry.field)?.sub_fields?.find((item) => item.name === entry.subField);
            errors[entry.field] ??= t("react.operator.row_field_invalid_number", "Enter a number in {field} in row {row}.", { field: sub?.label ?? entry.subField, row: String(entry.row) });
          } else {
            errors[entry.field] ??= t("react.operator.field_invalid_number", "Enter a number.");
          }
        }
        setFieldErrors(errors);
        return;
      }
    }
    const decision: ApprovalDecisionPayload = { approval_id: gate.approval_id, approved, comment: comment.trim() };
    const edits = approved ? reviewEdits(fields, initial, values) : {};
    if (Object.keys(edits).length) decision.values = edits;
    setPending(mode);
    setFieldErrors({});
    try {
      const result = await submitApprovalDecision(gate.thread_id, decision);
      if (mode === "approve_next") {
        onApprovedNext();
        return;
      }
      setDecided({ approved, status: String(result.status ?? ""), actor: String(result.actor ?? "") });
      onDecided?.();
    } catch (error) {
      const refused = reviewFieldError(error);
      if (refused) {
        // The person stays on this job with the field named.
        setFieldErrors({ [refused.field]: refused.message });
      } else if (reviewConflict(error)) {
        setFormError(t("react.operator_review.already_decided", "This review was already decided elsewhere. Open the next job."));
      } else {
        setFormError(error instanceof Error ? error.message : t("react.jobs.approval_request_failed", "Approval request failed."));
      }
    } finally {
      setPending(null);
    }
  }

  const decideRef = useRef(decide);
  useEffect(() => {
    decideRef.current = decide;
  });
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Enter" || !(event.ctrlKey || event.metaKey) || event.defaultPrevented) return;
      event.preventDefault();
      ignoreAsyncResult(decideRef.current("approve_next"));
    };
    globalThis.addEventListener("keydown", onKey);
    return () => globalThis.removeEventListener("keydown", onKey);
  }, []);

  if (!gate || !captured) return null;

  const notes: Record<string, ReactNode> = {};
  for (const field of fields) {
    if (field.editable && reviewValueChanged(initial[field.name], values[field.name])) {
      notes[field.name] = (
        <span className="fs-operator-corrected" data-testid={`review-corrected-${field.name}`}>
          <DsBadge tone="orange">{t("react.operator_review.corrected", "Corrected")}</DsBadge>{" "}
          {t("react.operator_review.was", "Was: {value}", { value: shownValue(capturedValues[field.name], t) })}
        </span>
      );
    }
  }
  const errors = { ...captured.invalid, ...fieldErrors };
  const locked = !canDecide || Boolean(decided) || Boolean(pending);

  const approveButtons = canApprove ? (
    <>
      <Button
        busy={pending === "approve"}
        busyLabel={t("react.projects.secret_approval.approving", "Approving…")}
        data-testid="review-approve"
        onClick={() => ignoreAsyncResult(decide("approve"))}
        type="button"
        variant="secondary"
      >
        {approveLabel}
      </Button>
      <Button
        aria-keyshortcuts="Control+Enter Meta+Enter"
        busy={pending === "approve_next"}
        busyLabel={t("react.projects.secret_approval.approving", "Approving…")}
        data-testid="review-approve-next"
        onClick={() => ignoreAsyncResult(decide("approve_next"))}
        type="button"
        variant="primary"
      >
        {t("react.operator_review.approve_and_next", "{label} and next", { label: approveLabel })}
      </Button>
    </>
  ) : null;
  const deciding = canDecide && !decided;

  return (
    <OperatorPageShell
      actions={
        <>
          {back ? (
            <Link className="fs-button secondary" to={back.to}>
              {back.label}
            </Link>
          ) : null}
          {deciding && onSkip ? (
            <Button data-testid="review-skip" onClick={onSkip} type="button" variant="secondary">
              {t("react.operator_review.skip", "Skip")}
            </Button>
          ) : null}
          {deciding && canReject ? (
            <Button
              busy={pending === "reject"}
              busyLabel={t("react.jobs.rejecting", "Rejecting…")}
              data-testid="review-reject"
              onClick={() => ignoreAsyncResult(decide("reject"))}
              type="button"
              variant="danger"
            >
              {rejectLabel}
            </Button>
          ) : null}
          {deciding ? approveButtons : null}
        </>
      }
      footNote={
        formError ? (
          <p className="fs-operator-review-foot-note fs-ink-danger" role="alert">
            {formError}
          </p>
        ) : canDecide ? null : (
          <p className="fs-operator-review-foot-note">
            {t("react.jobs.viewer_mode_is_read_only_an_operator_or_admin_has_to_decide_this_gate", "Viewer mode is read-only. An operator or admin has to decide this gate.")}
          </p>
        )
      }
      head={head}
      original={original}
      originalLabel={t("react.operator_review.original", "Original")}
      panelLabel={t("react.operator_review.fields", "Check and correct")}
      submitted={submitted}
      testId="operator-review"
    >
      {decided ? (
        <DsAlert
          title={decided.approved ? t("react.operator_review.approved", "Approved with these values") : t("react.operator_review.rejected", "Rejected")}
          tone="success"
        >
          <p>
            {t("react.operator_review.decided_status", "Run status: {status}", { status: decided.status || "—" })}
            {decided.actor ? ` · ${t("react.operator_review.decided_by", "Decided by {actor}", { actor: decided.actor })}` : ""}
          </p>
        </DsAlert>
      ) : null}
      {captured.hidden_fields ? (
        <DsAlert title={t("react.operator_review.hidden_fields", "An administrator hid a field of this review")} tone="neutral">
          <p>{t("react.operator_review.hidden_fields_detail", "Its value stays as it is when you decide. Ask an administrator if you need to know it.")}</p>
        </DsAlert>
      ) : null}
      <DsCard className="min-w-0" description={message || undefined} title={t("react.operator_review.fields", "Check and correct")}>
        <WorkflowInputFields
          disabled={locked}
          errors={errors}
          fields={formFields.shown}
          notes={notes}
          onChange={(name, next) => {
            setValues((current) => ({ ...current, [name]: next }));
            setFieldErrors((current) => {
              if (!(name in current)) return current;
              const rest = { ...current };
              delete rest[name];
              return rest;
            });
          }}
          readOnlyFields={readOnly}
          values={values}
        />
        {formFields.other.map((field) => (
          <ReadOnlyReviewValue field={field} jobId={reviewJobId} key={field.name} value={capturedValues[field.name]} />
        ))}
      </DsCard>
      {deciding ? (
        <DsCard className="min-w-0" title={t("jobs.detail.review.comment", "Comment")}>
          <div className="fs-field min-w-0">
            <textarea
              aria-label={t("jobs.detail.review.comment", "Comment")}
              className="fs-textarea"
              data-testid="review-comment"
              disabled={Boolean(pending)}
              onChange={(event) => setComment(event.target.value)}
              value={comment}
            />
            <span className="fs-field-helper">
              {t("jobs.detail.review.comment_rejection_requirement", "Required when rejecting. Optional when approving.")}
            </span>
          </div>
        </DsCard>
      ) : null}
    </OperatorPageShell>
  );
}

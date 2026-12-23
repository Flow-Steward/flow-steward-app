import { firstStringFromUnknownValue } from "@/lib/utils/unknown-values";
import { jobStatusGroup } from "@/pages/jobs/status-groups";

/**
 * Cancel, restart and acknowledge need `jobs.write` (ADR 0076), the permission of
 * POST /api/jobs/{id}/cancel and its siblings. Shared with the full Jobs header; the
 * API remains the mutation authority.
 */
export function canMutateJob(permissions: ReadonlySet<string>): boolean {
  return permissions.has("jobs.write");
}

export function isCancellableJobStatus(status: unknown): boolean {
  return ["in_progress", "resume_pending", "pending", "awaiting_approval", "awaiting_timer", "awaiting_child", "awaiting_event", "running"]
    .includes(firstStringFromUnknownValue([status, ""]).trim().toLowerCase());
}

/** The statuses of a finished run, which Restart offers to run again. */
const TERMINAL_JOB_STATUSES = new Set(["failed", "completed", "cancelled", "max_iterations"]);
/** The status groups whose runs an operator acknowledges (or acknowledges no more). */
const ACKNOWLEDGEABLE_JOB_GROUPS = new Set(["failed", "stuck"]);

export function isTerminalJobStatus(status: unknown): boolean {
  return TERMINAL_JOB_STATUSES.has(firstStringFromUnknownValue([status, ""]).trim().toLowerCase());
}

/** Acknowledge is offered on a failed or stuck run, on the job page and the section page alike. */
export function isAcknowledgeableJobStatus(status: unknown): boolean {
  return ACKNOWLEDGEABLE_JOB_GROUPS.has(jobStatusGroup(firstStringFromUnknownValue([status, ""]).trim()) || "");
}

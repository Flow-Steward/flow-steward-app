import { fetchJson } from "@/lib/http/client";

/** The answer of POST /api/projects/{id}/notifications/dispatch. */
export type ProjectNotificationDispatchResult = {
  project_id: string;
  notification_deliveries: Array<Record<string, unknown>>;
  routes_matched: number;
  /** Set only when nothing was delivered: no_enabled_route or no_route_matched_event. */
  reason?: string;
  message?: string;
};

export type ProjectNotificationDispatchInput = {
  event_type: string;
  severity: string;
  job_id: string;
  workflow_id?: string;
  payload: Record<string, unknown>;
};

export async function dispatchProjectNotification(projectId: string, input: ProjectNotificationDispatchInput) {
  return fetchJson<ProjectNotificationDispatchResult>(`/api/projects/${encodeURIComponent(projectId)}/notifications/dispatch`, {
    method: "POST",
    body: JSON.stringify(input),
  });
}

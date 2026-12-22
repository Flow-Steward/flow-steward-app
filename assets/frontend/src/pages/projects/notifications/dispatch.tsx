import { useState, type SubmitEvent } from "react";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Send } from "lucide-react";

import { DsAlert, DsSelect, RequiredLabel, OptionalLabel } from "@/components/shared/design-system";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { useProjectAllows } from "@/lib/auth/project-permissions";
import { fetchJson } from "@/lib/http/client";
import { useI18n } from "@/lib/i18n/useI18n";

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

const SEVERITIES = ["info", "warning", "error", "critical"] as const;

/**
 * Send one notification through the project's routes (ADR 0076 §8c): shown with
 * `notify.dispatch` in this project, which a role of a place may hold. The event is
 * about one run (the API needs its job id); the routes whose event type, severity
 * and workflow accept it deliver it, and the answer says why when none did.
 */
export function ProjectNotificationDispatch({ projectId }: Readonly<{ projectId: string }>) {
  const { t } = useI18n();
  const queryClient = useQueryClient();
  const allowed = useProjectAllows(projectId, "notify.dispatch");
  const [eventType, setEventType] = useState("manual.notification");
  const [severity, setSeverity] = useState<string>("info");
  const [jobId, setJobId] = useState("");
  const [message, setMessage] = useState("");
  const [problem, setProblem] = useState("");
  const send = useMutation({
    mutationFn: () =>
      dispatchProjectNotification(projectId, {
        event_type: eventType.trim(),
        severity,
        job_id: jobId.trim(),
        payload: message.trim() ? { message: message.trim() } : {},
      }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["projects", "notification-overview", projectId] }),
  });
  if (!allowed || !projectId) return null;
  const submit = (event: SubmitEvent<HTMLFormElement>) => {
    event.preventDefault();
    let next = "";
    if (!eventType.trim()) next = t("react.projects.notify_dispatch.event_required", "Enter the event type.");
    else if (!jobId.trim()) next = t("react.projects.notify_dispatch.job_required", "Enter the job the notification is about.");
    setProblem(next);
    if (!next) send.mutate();
  };
  const result = send.data;
  return (
    <Card className="fs-card" data-testid="project-notification-dispatch">
      <CardHeader>
        <CardTitle className="text-lg">{t("react.projects.notify_dispatch.title", "Send notification")}</CardTitle>
        <CardDescription>
          {t("react.projects.notify_dispatch.description", "Send an event about one run through this project's notification routes. Each route whose event type, severity and workflow accept it delivers it.")}
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form className="fs-form-block grid gap-3 md:grid-cols-2" noValidate onSubmit={submit}>
          <label className="fs-field">
            <RequiredLabel>{t("react.projects.notify_dispatch.event_type", "Event type")}</RequiredLabel>
            <input className="fs-input" maxLength={200} onChange={(event) => setEventType(event.target.value)} value={eventType} />
          </label>
          <div className="fs-field">
            <span className="fs-field-label">{t("react.projects.notify_dispatch.severity", "Severity")}</span>
            <DsSelect
              ariaLabel={t("react.projects.notify_dispatch.severity", "Severity")}
              onChange={setSeverity}
              options={SEVERITIES.map((value) => ({ value, label: value }))}
              value={severity}
            />
          </div>
          <label className="fs-field">
            <RequiredLabel>{t("react.projects.notify_dispatch.job", "Job ID")}</RequiredLabel>
            <input className="fs-input mono" maxLength={128} onChange={(event) => setJobId(event.target.value)} value={jobId} />
            <span className="fs-field-helper">{t("react.projects.notify_dispatch.job_help", "The run of this project the notification is about.")}</span>
          </label>
          <label className="fs-field">
            <OptionalLabel>{t("react.projects.notify_dispatch.message", "Message")}</OptionalLabel>
            <input className="fs-input" maxLength={2000} onChange={(event) => setMessage(event.target.value)} value={message} />
          </label>
          <div className="md:col-span-2 space-y-2">
            {problem ? <DsAlert tone="danger" title={problem} /> : null}
            {send.isError ? (
              <DsAlert tone="danger" title={t("react.projects.notify_dispatch.failed", "Not sent")}>
                {send.error instanceof Error ? send.error.message : ""}
              </DsAlert>
            ) : null}
            {result && result.routes_matched > 0 ? (
              <DsAlert tone="success" title={t("react.projects.notify_dispatch.sent", "Sent through {count} route(s).", { count: String(result.routes_matched) })} />
            ) : null}
            {result && result.routes_matched === 0 ? (
              <DsAlert tone="warning" title={t("react.projects.notify_dispatch.nothing_sent", "Nothing was sent")}>{result.message || ""}</DsAlert>
            ) : null}
            <Button busy={send.isPending} busyLabel={t("react.projects.notify_dispatch.sending", "Sending…")} data-testid="project-notification-dispatch-send" type="submit" variant="primary">
              <Send aria-hidden="true" className="h-3.5 w-3.5" />
              {t("react.projects.notify_dispatch.send", "Send notification")}
            </Button>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}

import { useI18n } from "@/lib/i18n/useI18n";
import type { I18nContextValue } from "@/lib/i18n/context";
import { firstReadableText, normalizeTimestamp, type Entity } from "./job-detail-core";

function actorRole(role: unknown, t: I18nContextValue["t"]): string {
  switch (role) {
    case "admin": return t("react.settings.role_admin", "Admin");
    case "operator": return t("react.settings.role_operator", "Operator");
    case "viewer": return t("react.settings.role_viewer", "Viewer");
    case "service_account": return t("react.jobs.actor_service_account", "Service account");
    case "system_actor": return t("react.jobs.actor_system", "System");
    default: return "";
  }
}

export function JobDecisionActor({ decision }: Readonly<{ decision: Entity }>) {
  const { t } = useI18n();
  const actor = firstReadableText(decision.actor, decision.created_by);
  const role = actorRole(decision.actor_type, t);
  if (!actor) return null;
  const identity = role ? `${actor} (${role})` : actor;
  return <span className="break-words">{t("react.jobs.decided_by", "Decided by: {actor}", { actor: identity })}</span>;
}

export function JobDecisionEntries({ decisions, timezone }: Readonly<{ decisions: readonly Entity[]; timezone: string }>) {
  const { t } = useI18n();
  return <ul className="space-y-2">
    {decisions.map((decision, index) => {
      const id = firstReadableText(decision.entry_id, decision.id, decision.approval_id);
      const title = firstReadableText(decision.title, decision.override_key, t("jobs.detail.previous_decisions.decision", "Decision"));
      const timestamp = firstReadableText(decision.timestamp, decision.created_at);
      const outcome = firstReadableText(decision.outcome_label, decision.status);
      const question = firstReadableText(decision.question);
      const comment = firstReadableText(decision.comment);
      const summary = question || (!comment ? firstReadableText(decision.summary, decision.override_value, decision.reason) : "");
      return <li className="fs-surface-radius border border-subtle fs-surface-inset px-3 py-2 text-sm fs-ink-primary" key={`${id}-${index}`}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="font-medium">{title}</span>
          {timestamp ? <time className="text-xs fs-ink-tertiary" dateTime={timestamp}>{normalizeTimestamp(timestamp, timezone)}</time> : null}
        </div>
        <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
          {outcome ? <span className="font-medium">{outcome}</span> : null}
          <JobDecisionActor decision={decision} />
        </div>
        {summary ? <p className="mt-1 break-words text-xs fs-ink-tertiary">{summary}</p> : null}
        {comment ? <p className="mt-1 whitespace-pre-wrap break-words text-xs">{comment}</p> : null}
      </li>;
    })}
  </ul>;
}

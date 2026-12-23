import { DsAlert } from "@/components/shared/design-system";
import { useI18n } from "@/lib/i18n/useI18n";

/**
 * Why a run shows only a part of itself to this viewer: it used a closed knowledge base
 * (ADR 0086), or an administrator hid result fields (ADR 0075).
 */
export function RestrictedRunNote({ reason }: Readonly<{ reason?: unknown }>) {
  const { t } = useI18n();
  if (reason === "hidden_fields") {
    return (
      <DsAlert title={t("react.jobs.hidden_fields_title", "An administrator hid a part of this result")} tone="neutral">
        <p>{t("react.jobs.hidden_fields_detail", "Only an administrator can see the hidden fields and the details of this run.")}</p>
      </DsAlert>
    );
  }
  return (
    <DsAlert title={t("react.jobs.restricted_title", "Only an administrator can see this run in full")} tone="neutral">
      <p>{t("react.jobs.restricted_detail", "It worked with a knowledge base that is not open to all employees. You see its status, its result and the fields of a review.")}</p>
    </DsAlert>
  );
}

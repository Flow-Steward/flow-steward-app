import { DsAlert } from "@/components/shared/design-system";
import { useI18n } from "@/lib/i18n/useI18n";

/** Why a run shows only its state and its result to this viewer (ADR 0086). */
export function RestrictedRunNote() {
  const { t } = useI18n();
  return (
    <DsAlert title={t("react.jobs.restricted_title", "Only an administrator can see this run in full")} tone="neutral">
      <p>{t("react.jobs.restricted_detail", "It worked with a knowledge base that is not open to all employees. You see its status, its result and the fields of a review.")}</p>
    </DsAlert>
  );
}

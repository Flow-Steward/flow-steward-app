import { DsBadge } from "@/components/shared/design-system";
import type { I18nContextValue } from "@/lib/i18n/context";
import type { DatasetQueryTemplate } from "../api";

export function QueryApprovalBadge({ query, t }: Readonly<{ query: DatasetQueryTemplate; t: I18nContextValue["t"] }>) {
  if (query.needs_check) return <DsBadge tone="orange">{t("react.registry.query_check_this_short", "check this")}</DsBadge>;
  if (query.approved) return <DsBadge tone="green">{t("react.registry.query_approved", "approved")}</DsBadge>;
  return <DsBadge tone="orange">{t("react.registry.query_waiting", "waiting for approval")}</DsBadge>;
}

import type { AccountAdminLabels } from "@/lib/auth/AuthProvider";
import type { I18nContextValue } from "@/lib/i18n/context";

export function scopedAdminLabel(
  labels: AccountAdminLabels | undefined,
  accountId: string,
  t: I18nContextValue["t"],
): string | undefined {
  if (!labels || !accountId) return undefined;
  return accountId === labels.installation_account_id
    ? t("react.settings.role_installation_admin", "Global Admin")
    : t("react.settings.role_company_admin", "Tenant Admin");
}

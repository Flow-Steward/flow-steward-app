import type { AccountAdminLabels } from "@/lib/auth/AuthProvider";
import { fallbackContext, type I18nContextValue } from "@/lib/i18n/context";

/** The system roles, lowest first (ADR 0066, ADR 0076 §7). */
export const SYSTEM_ROLES = ["viewer", "operator", "admin"] as const;
export type SystemRole = (typeof SYSTEM_ROLES)[number];

export function isSystemRole(role: unknown): role is SystemRole {
  return typeof role === "string" && (SYSTEM_ROLES as readonly string[]).includes(role);
}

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

/**
 * A system role's human name in the reader's language. `adminLabel` is the
 * account's own name for its administrators (see `scopedAdminLabel`), when it has
 * one. A role that is not a system role is shown as it was given.
 */
export function roleLabel(
  role: string,
  t: I18nContextValue["t"] = fallbackContext.t,
  adminLabel?: string,
): string {
  if (role === "admin") return adminLabel || t("react.settings.role_admin", "Admin");
  if (role === "operator") return t("react.settings.role_operator", "Operator");
  if (role === "viewer") return t("react.settings.role_viewer", "Viewer");
  return role;
}

/**
 * A person's role in one company as the account menu words it: a module's label for
 * that company when it gives one, else the system role (an administrator named as the
 * company's administrators are, see `scopedAdminLabel`). Empty without a role.
 */
export function companyRoleLabel(
  company: Readonly<{ accountId: string; role?: string; roleLabel?: string }>,
  labels: AccountAdminLabels | undefined,
  t: I18nContextValue["t"] = fallbackContext.t,
): string {
  if (company.roleLabel) return company.roleLabel;
  return isSystemRole(company.role) ? roleLabel(company.role, t, scopedAdminLabel(labels, company.accountId, t)) : "";
}

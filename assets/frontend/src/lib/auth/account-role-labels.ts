import type { AccountAdminLabels } from "@/lib/auth/AuthProvider";

export function scopedAdminLabel(
  labels: AccountAdminLabels | undefined,
  accountId: string,
): string | undefined {
  if (!labels || !accountId) return undefined;
  return accountId === labels.installation_account_id ? labels.installation : labels.account;
}

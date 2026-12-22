/** `event_type` Core gives the message about a company the person no longer belongs to. */
export const ACCESS_REMOVED_KIND = "account.access_removed";

/** Whether none of the person's companies gives them a role (ADR 0085: nothing to open). */
export function withoutAnyCompany(memberships: ReadonlyArray<{ isActive: boolean; withoutRole: boolean }>): boolean {
  return memberships.length > 0 && memberships.every((membership) => !membership.isActive || membership.withoutRole);
}

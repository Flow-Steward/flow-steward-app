import type { UserCompany, UserRecord } from "@/pages/settings/shared/types";
import { highestSystemRole } from "./user-form-model";

/** How many companies a row lists before "+N more" (which opens the person's page). */
export const COMPANY_LINES_SHOWN = 3;

/**
 * The companies a row lists, the company the viewer acts in first. Without the
 * list's `companies` (an older answer) the row shows this company with the person's
 * role here, as before.
 */
export function rowCompanies(user: UserRecord, accountId: string, companyName: string): UserCompany[] {
  const companies = user.companies?.length
    ? [...user.companies]
    : [{ account_id: accountId, name: companyName, role: highestSystemRole(user.roles) }];
  return companies.sort((left, right) => Number(right.account_id === accountId) - Number(left.account_id === accountId));
}

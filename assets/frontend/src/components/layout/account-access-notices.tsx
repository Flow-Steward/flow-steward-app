import { DsAlert } from "@/components/shared/design-system-primitives";
import type { PersonalNotification } from "@/components/layout/use-personal-notifications";
import { ACCESS_REMOVED_KIND } from "@/components/layout/account-access";
import { useI18n } from "@/lib/i18n/useI18n";

/**
 * ADR 0085 §4: a person removed from a company keeps working in their next one, and
 * the message about it shows once here, above the page. Dismissing it marks it read,
 * so it does not come back; it stays in the bell's history like any message.
 */
export function AccessRemovedBanner({
  items,
  onDismiss,
}: Readonly<{ items: PersonalNotification[]; onDismiss: (id: string) => void | Promise<void> }>) {
  const { t } = useI18n();
  const removed = items.filter((item) => item.kind === ACCESS_REMOVED_KIND);
  if (!removed.length) return null;
  return (
    <div className="px-4 py-2" data-testid="access-removed-notice">
      {removed.map((item) => (
        <DsAlert key={item.id} title={item.title} tone="warning">
          <button className="fs-link" onClick={() => void onDismiss(item.id)} type="button">
            {t("common.close", "Close")}
          </button>
        </DsAlert>
      ))}
    </div>
  );
}

/** The whole screen of a signed-in person who has no company with a role left. */
export function NoCompanyAccess({
  loggingOut,
  onSignOut,
}: Readonly<{ loggingOut: boolean; onSignOut: () => void | Promise<void> }>) {
  const { t } = useI18n();
  return (
    <main className="flex min-h-screen items-center justify-center p-6" data-testid="no-company-access">
      <div className="flex max-w-md flex-col items-center gap-4 text-center">
        <DsAlert
          title={t("react.shell.no_company_access", "You don't have access to any company. Contact your administrator.")}
          tone="warning"
        />
        <button className="fs-button" disabled={loggingOut} onClick={() => void onSignOut()} type="button">
          {t("shell.sign_out", "Sign Out")}
        </button>
      </div>
    </main>
  );
}

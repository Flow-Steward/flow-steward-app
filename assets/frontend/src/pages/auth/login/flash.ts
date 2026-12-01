type Translate = (key: string, fallback: string) => string;

export function normalizeFlashMessage(raw: string | null, t: Translate = (_key, fallback) => fallback) {
  switch (raw) {
    case "invitation_joined":
      return t("react.auth.invitation_joined", "You joined the company. Sign in again to open it.");
    case "approval_required":
      return t("react.auth.external_approval_required", "Your SSO sign-in is pending administrator approval.");
    case "external_attempt_expired":
      return t("react.auth.external_attempt_expired", "External sign-in session expired. Try again.");
    case "link_needs_recent_password":
      return t("react.auth.external_link_needs_recent_password", "To link a sign-in, sign in with your password again and open the link right away.");
    case "external_sign_in_failed":
      return t("react.auth.external_sign_in_failed", "External sign-in did not complete. Try again, or contact your administrator.");
    default:
      return "";
  }
}

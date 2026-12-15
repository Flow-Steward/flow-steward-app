import { fallbackContext, type I18nContextValue } from "@/lib/i18n/context";

import { PASSWORD_MIN_LENGTH } from "@/lib/auth/password-policy";
import { HttpError } from "@/lib/http/errors";
import type { AuthenticatorEnrollment } from "@/pages/auth/login/authenticator-enrollment";

export type AccountOption = {
  account_id: string;
  account_name?: string;
  display_name?: string;
};

export type PasswordChange = { minLength: number; expired: boolean };

export type AuthNotice = {
  copy: string;
  title: string;
  tone: "danger" | "info" | "neutral" | "warning";
};

export function payloadRecord(error: HttpError) {
  if (!error.payload || typeof error.payload !== "object" || Array.isArray(error.payload)) {
    return {} as Record<string, unknown>;
  }
  return error.payload as Record<string, unknown>;
}

export function readAuthenticatorEnrollment(value: unknown): AuthenticatorEnrollment | null {
  if (!value || typeof value !== "object") return null;
  const { token, secret, uri } = value as Record<string, unknown>;
  return typeof token === "string" && typeof secret === "string" && typeof uri === "string" && uri.startsWith("otpauth://") // pragma: allowlist secret -- type checks of an enrollment payload, not a credential
    ? { token, secret, uri }
    : null;
}

export function loginErrorNotice(error: unknown, t: I18nContextValue["t"] = fallbackContext.t): AuthNotice {
  if (!(error instanceof HttpError)) {
    return {
      copy: t("react.auth.check_your_connection_and_try_again", "Check your connection and try again."),
      title: t("react.auth.we_couldn_t_reach_flow_steward", "We couldn’t reach Flow Steward."),
      tone: "danger",
    };
  }

  const payload = payloadRecord(error);
  const message = error.message.toLowerCase();

  if (error.status === 401) {
    return {
      copy: t("react.auth.check_your_email_and_password_then_try_again", "Check your email and password, then try again."),
      title: t("react.auth.we_couldn_t_sign_you_in", "We couldn’t sign you in."),
      tone: "danger",
    };
  }

  if (error.status === 429) {
    const retryAfterSeconds = Number(payload.retry_after_seconds || error.retryAfterSeconds);
    const retryCopy = Number.isFinite(retryAfterSeconds) && retryAfterSeconds > 0
      ? t("react.auth.try_again_in_value1_seconds", "Try again in {value1} seconds.", { value1: String(Math.ceil(retryAfterSeconds)) })
      : t("react.auth.wait_a_moment_before_trying_again", "Wait a moment before trying again.");
    return {
      copy: retryCopy,
      title: t("react.auth.too_many_sign_in_attempts", "Too many sign-in attempts."),
      tone: "warning",
    };
  }

  if (error.status === 403 && message.includes("selected account is disabled")) {
    return {
      copy: t("react.auth.choose_another_account_or_contact_your_workspace_administrator", "Choose another account or contact your workspace administrator."),
      title: t("react.auth.this_account_is_disabled", "This account is disabled."),
      tone: "danger",
    };
  }

  if (error.status === 403 && message.includes("selected account is not available")) {
    return {
      copy: t("react.auth.choose_an_account_linked_to_this_sign_in_and_try_again", "Choose an account linked to this sign-in and try again."),
      title: t("react.auth.that_account_is_unavailable", "That account is unavailable."),
      tone: "danger",
    };
  }

  if (error.status === 400 && message.includes("local auth is disabled")) {
    return {
      copy: t("react.auth.use_a_configured_external_provider_to_continue", "Use a configured external provider to continue."),
      title: t("react.auth.password_sign_in_is_unavailable", "Password sign-in is unavailable."),
      tone: "neutral",
    };
  }

  if (error.status >= 500) {
    return {
      copy: t("react.auth.your_details_are_still_here_try_again_in_a_moment", "Your details are still here. Try again in a moment."),
      title: t("react.auth.sign_in_is_temporarily_unavailable", "Sign-in is temporarily unavailable."),
      tone: "danger",
    };
  }

  return {
    copy: error.message || t("react.auth.try_again_in_a_moment", "Try again in a moment."),
    title: t("react.auth.we_couldn_t_complete_sign_in", "We couldn’t complete sign-in."),
    tone: "danger",
  };
}

export function accountSelectionFromLoginError(error: unknown): {
  required: boolean;
  options: AccountOption[];
} {
  if (!(error instanceof HttpError) || error.status !== 409) {
    return { required: false, options: [] };
  }
  const payload = payloadRecord(error);
  if (!payload.requires_account_selection) return { required: false, options: [] };
  const candidates = Array.isArray(payload.account_options) ? payload.account_options : [];
  const options = candidates.filter((option): option is AccountOption => (
    Boolean(option)
    && typeof option === "object"
    && typeof (option as AccountOption).account_id === "string"
    && Boolean((option as AccountOption).account_id)
  ));
  return { required: true, options };
}

export function passwordChangeFromLoginError(error: unknown): PasswordChange | null {
  if (!(error instanceof HttpError) || error.status !== 403) return null;
  const payload = payloadRecord(error);
  if (!payload.password_change_required) return null;
  const minLength = Number(payload.password_min_length);
  return {
    minLength: Number.isFinite(minLength) && minLength > 0 ? minLength : PASSWORD_MIN_LENGTH,
    expired: payload.password_expired === true,
  };
}

export function newPasswordErrorFromLoginError(error: unknown): string {
  if (!(error instanceof HttpError) || error.status !== 400) return "";
  return payloadRecord(error).field === "new_password" ? error.message : "";
}

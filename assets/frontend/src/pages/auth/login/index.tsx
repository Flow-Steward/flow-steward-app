import { useI18n } from "@/lib/i18n/useI18n";
import { fallbackContext, type I18nContextValue } from "@/lib/i18n/context";
import {
  lazy,
  Suspense,
  type FocusEvent,
  type RefObject,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";

import { zodResolver } from "@hookform/resolvers/zod";
import { Check, ChevronDown } from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import {
  useForm,
  useWatch,
  type UseFormRegisterReturn,
  type UseFormReturn,
} from "react-hook-form";
import { Link, Navigate, useNavigate, useParams, useSearchParams } from "react-router";

import { normalizeAccountMemberships } from "@/components/layout/app-shell-helpers";
import { DsLoader } from "@/components/shared/ds-loader";
import { useLoaderDelay } from "@/components/shared/use-loader-delay";
import { PASSWORD_MIN_LENGTH, passwordRequirements } from "@/lib/auth/password-policy";
import { useAuth } from "@/lib/auth/useAuth";
import { invitationTokenFromPath } from "@/lib/auth/account-invitations";
import { fetchJson } from "@/lib/http/client";
import { HttpError } from "@/lib/http/errors";
import { ignoreAsyncResult } from "@/lib/utils/async";
import { firstStringFromUnknownValue } from "@/lib/utils/unknown-values";
import { z } from "@/lib/validation/zod";
import { normalizeFlashMessage } from "@/pages/auth/login/flash";
import type { AuthenticatorEnrollment } from "@/pages/auth/login/authenticator-enrollment";
import { Notice } from "@/pages/auth/login/auth-notice";
import { ExternalProviderSection } from "@/pages/auth/login/external-provider-section";
import {
  externalSignInOptionsPath,
  normalizeNextPath,
  readExternalSignInOptions,
  type ExternalSignInOptionsPayload,
  type ExternalSignInState,
} from "@/pages/auth/login/external-sign-in-options";
import {
  accountSelectionFromLoginError,
  loginErrorNotice,
  newPasswordErrorFromLoginError,
  passwordChangeFromLoginError,
  payloadRecord,
  readAuthenticatorEnrollment,
  type AccountOption,
  type AuthNotice,
  type PasswordChange,
} from "@/pages/auth/login/login-errors";
import { LoginMfaField } from "@/pages/auth/login/verification-code-field";
import { PasswordVisibilityToggle } from "@/pages/auth/password-visibility-toggle";
import { ConfirmPasswordField, NewPasswordField } from "@/pages/auth/reset-password";
import {
  AuthContentPresence,
  MotionButton,
} from "@/pages/auth/public-auth-motion";
import {
  AUTH_BUTTON_MOTION,
  AUTH_FEEDBACK_MOTION,
  AUTH_FEEDBACK_TRANSITION,
  AUTH_LAYOUT_TRANSITION,
} from "@/pages/auth/public-auth-motion-config";

import "@/pages/auth/login/public-auth-sign-in.css";

const LoginAuthenticatorEnrollment = lazy(() => import("@/pages/auth/login/authenticator-enrollment"));

function getLoginschema(t: I18nContextValue["t"] = fallbackContext.t) {
  return z.object({
  email: z.string().trim().min(1, t("react.auth.enter_your_email", "Enter your email.")).pipe(z.email(t("users.validation.invalid_email", "Enter a valid email address."))),
  password: z.string().min(1, t("react.auth.enter_your_password", "Enter your password.")),
  rememberMe: z.boolean(),
  accountId: z.string(),
  newPassword: z.string(),
  confirmPassword: z.string(),
  mfaCode: z.string(),
});
}

type LoginFormValues = z.infer<ReturnType<typeof getLoginschema>>;

type LoginResponse = {
  password_expires_in_days?: number;
  recovery_codes?: string[];
  user: {
    username: string;
  };
};

type LoginCompletion = { showPasswordLengthNotice: boolean; passwordExpiresInDays?: number };
type Recovery = { codes: string[]; completion: LoginCompletion };

function placeCaretAfterAutofilledPassword(event: FocusEvent<HTMLInputElement>) {
  const input = event.currentTarget;
  window.requestAnimationFrame(() => {
    if (document.activeElement !== input) return;
    if (input.selectionStart === input.selectionEnd) return;
    const end = input.value.length;
    input.setSelectionRange(end, end);
  });
}

function LoginEmailField({ form, onCredentialsChanged }: Readonly<{ form: UseFormReturn<LoginFormValues>; onCredentialsChanged: () => void }>) {
  const { t } = useI18n();
  const error = form.formState.errors.email;
  return (
    <motion.div className="fs-public-auth__field" layout transition={{ layout: AUTH_LAYOUT_TRANSITION }}>
      <label className="fs-public-auth__field-label" htmlFor="email">{t("react.auth.email_address", "Email address")}</label>
      <input {...form.register("email", { onChange: onCredentialsChanged })} aria-describedby={error ? "email-error" : undefined} aria-invalid={Boolean(error)} autoCapitalize="none" autoComplete="username" className="fs-public-auth__input" id="email" inputMode="email" placeholder={t("react.auth.you_company_com", "you@company.com")} spellCheck={false} type="email" />
      <AnimatePresence initial={false}>{error ? <motion.span {...AUTH_FEEDBACK_MOTION} className="fs-public-auth__field-helper fs-public-auth__field-helper--error" id="email-error" key="email-error">{error.message}</motion.span> : null}</AnimatePresence>
    </motion.div>
  );
}

function LoginPasswordField({
  forgotPasswordAvailable,
  form,
  label,
  onCredentialsChanged,
  passwordVisible,
  setPasswordVisible,
}: Readonly<{
  forgotPasswordAvailable: boolean;
  form: UseFormReturn<LoginFormValues>;
  label?: string;
  onCredentialsChanged: () => void;
  passwordVisible: boolean;
  setPasswordVisible: (updater: (visible: boolean) => boolean) => void;
}>) {
  const { t } = useI18n();
  const error = form.formState.errors.password;
  return (
    <motion.div className="fs-public-auth__field" layout transition={{ layout: AUTH_LAYOUT_TRANSITION }}>
      <div className="fs-public-auth__field-label-row"><label className="fs-public-auth__field-label" htmlFor="password">{label || t("auth.common.password", "Password")}</label>{forgotPasswordAvailable ? <Link className="fs-public-auth__quiet-link" to="/forgot-password">{t("auth.login.forgot_password", "Forgot password?")}</Link> : null}</div>
      <span className="fs-public-auth__input-shell" data-password-state={passwordVisible ? "visible" : "masked"}>
        <input {...form.register("password", { onChange: onCredentialsChanged })} aria-describedby={error ? "password-error" : undefined} aria-invalid={Boolean(error)} autoComplete="current-password" className="fs-public-auth__input" id="password" onFocus={placeCaretAfterAutofilledPassword} placeholder={t("react.auth.enter_password", "Enter password")} type={passwordVisible ? "text" : "password"} />
        <span aria-hidden="true" className="fs-public-auth__fixed-password-mask">••••••••••</span>
        <PasswordVisibilityToggle hideLabel={t("react.auth.hide_password", "Hide password")} onToggle={() => setPasswordVisible((visible) => !visible)} showLabel={t("react.auth.show_password", "Show password")} visible={passwordVisible} />
      </span>
      <AnimatePresence initial={false}>{error ? <motion.span {...AUTH_FEEDBACK_MOTION} className="fs-public-auth__field-helper fs-public-auth__field-helper--error" id="password-error" key="password-error">{error.message}</motion.span> : null}</AnimatePresence>
    </motion.div>
  );
}

function LoginAccountField({
  accountOptions,
  accountRegistration,
  accountSelectRef,
  form,
}: Readonly<{
  accountOptions: AccountOption[];
  accountRegistration: UseFormRegisterReturn<"accountId">;
  accountSelectRef: RefObject<HTMLSelectElement | null>;
  form: UseFormReturn<LoginFormValues>;
}>) {
  const { t } = useI18n();
  if (!accountOptions.length) return null;
  const error = form.formState.errors.accountId;
  return (
    <AnimatePresence initial={false}>
      <motion.div {...AUTH_FEEDBACK_MOTION} className="fs-public-auth__field" key="account-selection" layout>
        <label className="fs-public-auth__field-label" htmlFor="account-id">{t("auth.login.account_label", "Account")}</label>
        <span className="fs-public-auth__select-shell">
          <select {...accountRegistration} aria-describedby={error ? "account-error" : "account-helper"} aria-invalid={Boolean(error)} className="fs-public-auth__select" id="account-id" ref={(element) => { accountRegistration.ref(element); accountSelectRef.current = element; }}>
            <option value="">{t("react.auth.choose_an_account", "Choose an account")}</option>
            {accountOptions.map((option) => <option key={option.account_id} value={option.account_id}>{option.account_name || option.display_name || option.account_id}</option>)}
          </select>
          <ChevronDown aria-hidden="true" data-icon size={14} strokeWidth={2} />
        </span>
        {error ? <span className="fs-public-auth__field-helper fs-public-auth__field-helper--error" id="account-error">{error.message}</span> : <span className="fs-public-auth__field-helper" id="account-helper">{t("react.auth.choose_the_workspace_account_you_want_to_enter", "Choose the workspace account you want to enter.")}</span>}
      </motion.div>
    </AnimatePresence>
  );
}

function LoginSubmitArea({ activeNotice, label, submitting }: Readonly<{ activeNotice: AuthNotice | null; label: string; submitting: boolean }>) {
  const { t } = useI18n();
  // Public Auth submit exception (button.md): busy and disabled at once; after
  // the loader delay the label hides and the round mono Loader stands centred.
  const loaderShown = useLoaderDelay(submitting);
  return (
    <>
      <AnimatePresence initial={false}>{activeNotice ? <Notice key={`${activeNotice.tone}-${activeNotice.title}`} notice={activeNotice} /> : null}</AnimatePresence>
      <MotionButton {...AUTH_BUTTON_MOTION} aria-label={submitting ? t("react.auth.signing_in", "Signing in…") : undefined} aria-busy={submitting} className="fs-public-auth__button fs-public-auth__sign-in-button" data-loading={loaderShown ? "true" : undefined} disabled={submitting} id="login-btn" size="lg" type="submit">
        {loaderShown ? <span className="fs-public-auth__button-loader" data-testid="auth-submit-spinner"><DsLoader variant="orbit-inline" /></span> : null}
        <span className="fs-public-auth__button-label">{label}</span>
      </MotionButton>
    </>
  );
}

function LocalLoginForm({
  accountOptions,
  accountRegistration,
  accountSelectRef,
  activeNotice,
  enabled,
  enrollment,
  forgotPasswordAvailable,
  form,
  mfaRequired,
  onCredentialsChanged,
  onRestartEnrollment,
  onSubmit,
  passwordChange,
  passwordVisible,
  rememberMe,
  setPasswordVisible,
}: Readonly<{
  accountOptions: AccountOption[];
  accountRegistration: UseFormRegisterReturn<"accountId">;
  accountSelectRef: RefObject<HTMLSelectElement | null>;
  activeNotice: AuthNotice | null;
  enabled: boolean;
  enrollment: AuthenticatorEnrollment | null;
  forgotPasswordAvailable: boolean;
  form: UseFormReturn<LoginFormValues>;
  mfaRequired: boolean;
  onCredentialsChanged: () => void;
  onRestartEnrollment: () => void;
  onSubmit: (values: LoginFormValues) => Promise<void>;
  passwordChange: PasswordChange | null;
  passwordVisible: boolean;
  rememberMe: boolean;
  setPasswordVisible: (updater: (visible: boolean) => boolean) => void;
}>) {
  const { t } = useI18n();
  const [newPasswordVisible, setNewPasswordVisible] = useState(false);
  const [confirmationVisible, setConfirmationVisible] = useState(false);
  if (!enabled) return null;
  return (
    <form className="fs-public-auth__form" noValidate onSubmit={(event) => { ignoreAsyncResult(form.handleSubmit(onSubmit)(event)); }}>
      <LoginEmailField form={form} onCredentialsChanged={onCredentialsChanged} />
      <LoginPasswordField
        forgotPasswordAvailable={forgotPasswordAvailable}
        form={form}
        label={passwordChange && !passwordChange.expired ? t("react.auth.temporary_password", "Temporary password") : undefined}
        onCredentialsChanged={onCredentialsChanged}
        passwordVisible={passwordVisible}
        setPasswordVisible={setPasswordVisible}
      />
      {passwordChange ? (
        <>
          <NewPasswordField form={form} helper={passwordRequirements(t, passwordChange.minLength)} name="newPassword" passwordVisible={newPasswordVisible} setPasswordVisible={setNewPasswordVisible} />
          <ConfirmPasswordField confirmationVisible={confirmationVisible} form={form} name="confirmPassword" setConfirmationVisible={setConfirmationVisible} />
        </>
      ) : null}
      {enrollment ? (
        <Suspense fallback={<DsLoader label={t("react.settings.authenticator_loading", "Loading authenticator settings…")} variant="orbit-inline" />}>
          <LoginAuthenticatorEnrollment enrollment={enrollment} />
        </Suspense>
      ) : <LoginAccountField accountOptions={accountOptions} accountRegistration={accountRegistration} accountSelectRef={accountSelectRef} form={form} />}
      {mfaRequired ? <LoginMfaField enrolling={Boolean(enrollment)} error={form.formState.errors.mfaCode?.message} registration={form.register("mfaCode")} /> : null}
      <label className="fs-public-auth__checkbox-label">
        <input {...form.register("rememberMe")} type="checkbox" />
        <motion.span animate={{ transform: rememberMe ? "scale(1)" : "scale(0.94)" }} aria-hidden="true" className="fs-public-auth__checkbox-mark" transition={{ bounce: 0, type: "spring", visualDuration: 0.16 }}>
          <motion.span animate={{ opacity: rememberMe ? 1 : 0, transform: rememberMe ? "scale(1)" : "scale(0.8)" }} className="fs-public-auth__checkbox-glyph" transition={AUTH_FEEDBACK_TRANSITION}><Check data-icon size={12} strokeWidth={2} /></motion.span>
        </motion.span>
        <span>{t("react.auth.keep_me_signed_in", "Keep me signed in")}</span>
      </label>
      <LoginSubmitArea
        activeNotice={activeNotice}
        label={enrollment ? t("react.auth.authenticator_setup_submit", "Verify and sign in") : passwordChange ? t("react.auth.set_password_and_sign_in", "Set password and sign in") : t("auth.login.heading", "Sign in")}
        submitting={form.formState.isSubmitting}
      />
      {enrollment ? (
        <button className="fs-public-auth__quiet-link justify-self-start" disabled={form.formState.isSubmitting} onClick={onRestartEnrollment} type="button">
          {t("react.auth.authenticator_setup_back", "Back to sign-in")}
        </button>
      ) : null}
    </form>
  );
}

function PasswordUnavailableNotice({
  externalUnavailable,
  localAuthEnabled,
  providersVisible,
}: Readonly<{ externalUnavailable: boolean; localAuthEnabled: boolean; providersVisible: boolean }>) {
  const { t } = useI18n();
  if (localAuthEnabled || (externalUnavailable && providersVisible)) return null;
  return <Notice notice={{ copy: providersVisible ? t("react.auth.use_a_configured_external_provider_to_continue", "Use a configured external provider to continue.") : t("react.auth.no_external_sign_in_flow_is_configured_contact_your_workspace_administrator", "No external sign-in flow is configured. Contact your workspace administrator."), title: t("react.auth.password_sign_in_is_unavailable", "Password sign-in is unavailable."), tone: "neutral" }} role="status" />;
}

export function LoginPage() {
  const { t } = useI18n();
  const auth = useAuth();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const rawNextPath = searchParams.get("next");
  const { accountKey } = useParams();
  const companyOnly = accountKey !== undefined;
  const nextPath = normalizeNextPath(rawNextPath, companyOnly);
  const [accountOptions, setAccountOptions] = useState<AccountOption[]>([]);
  const [notice, setNotice] = useState<AuthNotice | null>(null);
  const [passwordChange, setPasswordChange] = useState<PasswordChange | null>(null);
  const [mfaRequired, setMfaRequired] = useState(false);
  const [enrollment, setEnrollment] = useState<AuthenticatorEnrollment | null>(null);
  const [recovery, setRecovery] = useState<Recovery | null>(null);
  const [continuing, setContinuing] = useState(false);
  const [flashDismissed, setFlashDismissed] = useState(false);
  const [passwordVisible, setPasswordVisible] = useState(false);
  const [externalSignIn, setExternalSignIn] = useState<ExternalSignInState>({
    account: "",
    accountHintSupported: false,
    providers: [],
    requestedPath: "",
    status: "idle",
  });
  const [companyHint, setCompanyAccount] = useState("");
  const companyAccount = accountKey ?? companyHint;
  // ADR 0083 amendment: after an installation-wide external sign-in, a person with a
  // role in several companies chooses one here, as after a password sign-in; the
  // session starts in their default company and can switch later too.
  const chooseAccountRequested = searchParams.get("choose_account") === "1";
  const [accountChosen, setAccountChosen] = useState(false);
  const [choosingAccount, setChoosingAccount] = useState(false);
  const sessionAccountId = firstStringFromUnknownValue([auth.session?.user?.account_id, ""]).trim();
  const sessionAccountOptions = useMemo<AccountOption[]>(
    () => normalizeAccountMemberships(auth.session?.user?.account_memberships)
      .filter((membership) => membership.isActive && !membership.withoutRole)
      .map((membership) => ({ account_id: membership.accountId, account_name: membership.accountName })),
    [auth.session?.user?.account_memberships],
  );
  const chooserShown = auth.isAuthenticated && chooseAccountRequested && !accountChosen && sessionAccountOptions.length > 1;
  const accountSelectRef = useRef<HTMLSelectElement | null>(null);
  const flashMessage = flashDismissed ? "" : normalizeFlashMessage(searchParams.get("flash"), t);
  const localAuthEnabled = !companyOnly && (auth.session ? auth.session.local_auth_enabled : true);
  const externalSignInProvidersPath = firstStringFromUnknownValue([
    auth.session?.external_sign_in?.providers_path,
    "",
  ]).trim();
  const shouldLoadExternalSignIn = Boolean(externalSignInProvidersPath)
    && !auth.isAuthenticated
    && !auth.session?.bootstrap_required;
  const optionsPath = externalSignInProvidersPath
    ? externalSignInOptionsPath(externalSignInProvidersPath, companyAccount, companyOnly)
    : "";

  const form = useForm<LoginFormValues>({
    defaultValues: {
      email: "",
      password: "",
      rememberMe: true,
      accountId: "",
      newPassword: "",
      confirmPassword: "",
      mfaCode: "",
    },
    resolver: zodResolver(getLoginschema(t)),
  });
  const accountRegistration = form.register("accountId");
  const rememberMe = useWatch({ control: form.control, name: "rememberMe" });

  useEffect(() => {
    let active = true;
    if (!shouldLoadExternalSignIn) {
      return () => {
        active = false;
      };
    }

    fetchJson<ExternalSignInOptionsPayload>(
      optionsPath,
    )
      .then((payload) => {
        if (!active) return;
        const { accountHintSupported, companyName, providers } = readExternalSignInOptions(payload);
        setExternalSignIn({
          account: companyAccount,
          accountHintSupported,
          companyName,
          providers,
          requestedPath: optionsPath,
          status: providers.length > 0 || (!companyOnly && accountHintSupported) ? "ready" : "unavailable",
        });
      })
      .catch(() => {
        if (active) {
          setExternalSignIn({
            account: companyAccount,
            accountHintSupported: false,
            providers: [],
            requestedPath: optionsPath,
            status: "unavailable",
          });
        }
      });

    return () => {
      active = false;
    };
  }, [companyAccount, companyOnly, optionsPath, shouldLoadExternalSignIn]);

  useEffect(() => {
    if (chooserShown && !form.getValues("accountId")) form.setValue("accountId", sessionAccountId);
  }, [chooserShown, form, sessionAccountId]);

  if (auth.isAuthenticated && !recovery && !form.formState.isSubmitting && !chooserShown) {
    return <Navigate replace to={nextPath} />;
  }

  if (auth.session?.bootstrap_required) {
    return <Navigate replace to="/bootstrap" />;
  }

  function resetLoginContinuation() {
    if (!accountOptions.length && !passwordChange && !mfaRequired) return;
    setAccountOptions([]);
    setPasswordChange(null);
    setMfaRequired(false);
    setEnrollment(null);
    setNotice(null);
    form.resetField("accountId");
    form.resetField("newPassword");
    form.resetField("confirmPassword");
    form.resetField("mfaCode");
  }

  function restartEnrollment() {
    setEnrollment(null);
    setMfaRequired(false);
    setNotice(null);
    form.resetField("mfaCode");
    form.setFocus("password");
  }

  async function finishLogin(state: LoginCompletion) {
    await auth.refresh();
    await navigate(nextPath, { replace: true, state });
  }

  async function chooseSignedInAccount() {
    const accountId = form.getValues("accountId");
    if (!accountId) {
      form.setError("accountId", { message: t("react.auth.choose_an_account_to_continue", "Choose an account to continue."), type: "required" });
      accountSelectRef.current?.focus();
      return;
    }
    setChoosingAccount(true);
    setNotice(null);
    try {
      if (accountId !== sessionAccountId) await auth.switchAccount(accountId);
      setAccountChosen(true);
      await navigate(nextPath, { replace: true });
    } catch (error) {
      setNotice(loginErrorNotice(error, t));
    } finally {
      setChoosingAccount(false);
    }
  }

  async function continueFromRecovery() {
    if (!recovery || continuing) return;
    setContinuing(true);
    setNotice(null);
    try {
      await finishLogin(recovery.completion);
    } catch (error) {
      setNotice(loginErrorNotice(error, t));
    } finally {
      setContinuing(false);
    }
  }

  function newPasswordReady(values: LoginFormValues, change: PasswordChange): boolean {
    if (Array.from(values.newPassword).length < change.minLength) {
      form.setError("newPassword", {
        message: t("react.auth.use_at_least_count_characters", "Use at least {count} characters.", { count: change.minLength }),
        type: "minLength",
      });
      return false;
    }
    if (values.newPassword === values.password) {
      form.setError("newPassword", {
        message: change.expired
          ? t("react.auth.choose_a_different_password", "Choose a password different from your current one.")
          : t("react.auth.choose_a_password_different_from_the_temporary_one", "Choose a password different from the temporary one."),
        type: "validate",
      });
      return false;
    }
    if (values.confirmPassword !== values.newPassword) {
      form.setError("confirmPassword", {
        message: t("auth.common.passwords_do_not_match", "Passwords do not match."),
        type: "validate",
      });
      return false;
    }
    return true;
  }

  async function onSubmit(values: LoginFormValues) {
    setFlashDismissed(true);
    setNotice(null);

    if (accountOptions.length > 0 && !values.accountId) {
      form.setError("accountId", {
        message: t("react.auth.choose_an_account_to_continue", "Choose an account to continue."),
        type: "required",
      });
      setNotice({
        copy: t("react.auth.select_the_workspace_account_you_want_to_enter", "Select the workspace account you want to enter."),
        title: t("react.auth.choose_an_account_2", "Choose an account."),
        tone: "warning",
      });
      accountSelectRef.current?.focus();
      return;
    }
    if (passwordChange && !newPasswordReady(values, passwordChange)) return;
    const mfaCode = values.mfaCode.trim();
    if (mfaRequired && (enrollment ? !/^[0-9]{6}$/.test(mfaCode) : !mfaCode)) {
      form.setError("mfaCode", {
        message: enrollment
          ? t("react.auth.authenticator_setup_code_required", "Enter the six-digit code from your authenticator app.")
          : t("react.auth.mfa_code_required", "Enter a code from your authenticator app or a recovery code."),
        type: "required",
      }, { shouldFocus: true });
      return;
    }

    try {
      const result = await fetchJson<LoginResponse>("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({
          email: values.email,
          password: values.password,
          remember_me: values.rememberMe,
          account_id: values.accountId || undefined,
          new_password: passwordChange ? values.newPassword : undefined,
          mfa_code: mfaRequired ? mfaCode : undefined,
          authenticator_enrollment_token: enrollment?.token,
          // ADR 0085: signing in to answer an invitation link. A person with a role
          // nowhere yet may then sign in, to answer that invitation only.
          invitation_token: invitationTokenFromPath(nextPath) || undefined,
        }),
      });
      const activePassword = passwordChange ? values.newPassword : values.password;
      const completion = {
        showPasswordLengthNotice: Array.from(activePassword).length < PASSWORD_MIN_LENGTH,
        passwordExpiresInDays: result.password_expires_in_days,
      };
      if (result.recovery_codes?.length) {
        setRecovery({ codes: result.recovery_codes, completion });
        setEnrollment(null);
        setMfaRequired(false);
        form.reset();
        return;
      }
      await finishLogin(completion);
    } catch (error) {
      const accountSelection = accountSelectionFromLoginError(error);
      if (accountSelection.required) {
        if (!accountSelection.options.length) {
          setNotice({
            copy: t("react.auth.try_again_or_contact_your_workspace_administrator", "Try again or contact your workspace administrator."),
            title: t("react.auth.account_selection_is_temporarily_unavailable", "Account selection is temporarily unavailable."),
            tone: "danger",
          });
          return;
        }
        setAccountOptions(accountSelection.options);
        setNotice({
          copy: t("react.auth.select_the_workspace_account_you_want_to_enter", "Select the workspace account you want to enter."),
          title: t("react.auth.choose_an_account_2", "Choose an account."),
          tone: "info",
        });
        requestAnimationFrame(() => accountSelectRef.current?.focus());
        return;
      }

      if (error instanceof HttpError && error.status === 403) {
        const payload = payloadRecord(error);
        if (payload.mfa_enrollment_required === true) {
          const pending = readAuthenticatorEnrollment(payload.authenticator_enrollment);
          if (pending) {
            setEnrollment(pending);
            setMfaRequired(true);
            form.setValue("mfaCode", "");
            requestAnimationFrame(() => form.setFocus("mfaCode"));
            return;
          }
          setNotice({
            copy: t("react.auth.mfa_contact_admin", "Contact your workspace administrator to set up multi-factor authentication."),
            title: t("react.auth.mfa_enrollment_required", "Multi-factor authentication is required"),
            tone: "danger",
          });
          return;
        }
        if (payload.mfa_required === true) {
          setMfaRequired(true);
          if (mfaCode) {
            form.setValue("mfaCode", "");
            form.setError("mfaCode", {
              message: t("react.auth.mfa_code_invalid", "The code could not be verified. Enter a new code and try again."),
              type: "server",
            });
          }
          requestAnimationFrame(() => form.setFocus("mfaCode"));
          return;
        }
      }

      const passwordChangeRequired = passwordChangeFromLoginError(error);
      if (passwordChangeRequired) {
        setPasswordChange(passwordChangeRequired);
        if (!passwordChangeRequired.expired) {
          setNotice({
            copy: t("react.auth.your_temporary_password_worked_choose_a_new_password_to_finish_signing_in", "Your temporary password worked. Choose a new password to finish signing in."),
            title: t("react.auth.set_a_new_password", "Set a new password"),
            tone: "info",
          });
        }
        requestAnimationFrame(() => form.setFocus("newPassword"));
        return;
      }
      const newPasswordError = newPasswordErrorFromLoginError(error);
      if (newPasswordError) {
        form.setError("newPassword", { message: newPasswordError, type: "server" });
        return;
      }

      setNotice(loginErrorNotice(error, t));
    }
  }

  const activeNotice = notice ?? (flashMessage
    ? {
        copy: flashMessage,
        title: t("react.auth.sign_in_update", "Sign-in update"),
        tone: "info" as const,
      }
    : null);
  const providersVisible = shouldLoadExternalSignIn;
  const externalSignInStatus = providersVisible
    && (externalSignIn.requestedPath !== optionsPath
      || externalSignIn.account !== companyAccount)
    ? "loading"
    : externalSignIn.status;
  const showPasswordDivider = providersVisible && localAuthEnabled;
  return (
    <>
      <a className="fs-public-auth__skip-link" href="#public-auth-sign-in">
        {t("react.auth.skip_to_account_access", "Skip to account access")} </a>
      <main className="fs-public-auth" id="public-auth-main">
        <section
          aria-labelledby="public-auth-sign-in-title"
          className="fs-public-auth__sign-in-panel"
          id="public-auth-sign-in"
        >
          <motion.div
            className="fs-public-auth__sign-in-column"
            layout
            style={{
              borderRadius: "var(--fs-radius-large)",
              boxShadow: "0 20px 48px -30px rgb(0 5 9 / 30%)",
            }}
            transition={{ layout: AUTH_LAYOUT_TRANSITION }}
          >
            <AuthContentPresence
              className="fs-public-auth__sign-in-content"
              stateKey="form"
            >
              {recovery ? (
                <form className="fs-public-auth__form" onSubmit={(event) => { event.preventDefault(); ignoreAsyncResult(continueFromRecovery()); }}>
                  <header className="fs-public-auth__sign-in-header">
                    <h2 id="public-auth-sign-in-title">{t("react.settings.authenticator_recovery_codes", "Save your recovery codes")}</h2>
                    <p>{t("react.settings.authenticator_recovery_instructions", "Keep these codes somewhere safe. Each code works once, and you can only see them now.")}</p>
                  </header>
                  <ul className="grid gap-1">
                    {recovery.codes.map((code) => <li key={code}><code className="break-all">{code}</code></li>)}
                  </ul>
                  <LoginSubmitArea activeNotice={activeNotice} label={t("react.settings.authenticator_continue_setup", "Continue")} submitting={continuing} />
                </form>
              ) : chooserShown ? (
                <form className="fs-public-auth__form" onSubmit={(event) => { event.preventDefault(); ignoreAsyncResult(chooseSignedInAccount()); }}>
                  <header className="fs-public-auth__sign-in-header">
                    <h2 id="public-auth-sign-in-title">{t("react.auth.choose_an_account_2", "Choose an account.")}</h2>
                    <p>{t("react.auth.select_the_workspace_account_you_want_to_enter", "Select the workspace account you want to enter.")}</p>
                  </header>
                  <LoginAccountField accountOptions={sessionAccountOptions} accountRegistration={accountRegistration} accountSelectRef={accountSelectRef} form={form} />
                  <LoginSubmitArea activeNotice={activeNotice} label={t("react.settings.authenticator_continue_setup", "Continue")} submitting={choosingAccount} />
                </form>
              ) : <>
                <header className="fs-public-auth__sign-in-header">
                  <h2 id="public-auth-sign-in-title">
                    {enrollment ? t("react.auth.authenticator_setup_sign_in_title", "Set up your authenticator") : passwordChange
                      ? t("react.auth.set_a_new_password", "Set a new password")
                      : mfaRequired
                        ? t("react.auth.mfa_required", "Verify your sign-in")
                        : t("auth.login.heading", "Sign in")}
                  </h2>
                  {passwordChange?.expired ? <p>{t("react.auth.password_expired", "Your password has expired. Choose a new password to sign in.")}</p> : null}
                  {passwordChange && !passwordChange.expired ? <p>{t("react.auth.your_administrator_set_a_temporary_password_replace_it_with_your_own_to_continue", "Your administrator set a temporary password. Replace it with your own to continue.")}</p> : null}
                  {companyOnly && externalSignInStatus === "ready" && externalSignIn.companyName ? <p>{externalSignIn.companyName}</p> : null}
                  {!passwordChange && !mfaRequired ? <p>{t("react.auth.welcome_back_enter_your_details_to_continue", "Welcome back — enter your details to continue.")}</p> : null}
                </header>

                {companyOnly && activeNotice ? <Notice notice={activeNotice} /> : null}

                <ExternalProviderSection
                  account={externalSignIn.account}
                  accountHintSupported={!companyOnly && externalSignIn.accountHintSupported}
                  localAuthEnabled={localAuthEnabled}
                  nextPath={nextPath}
                  onCompanySubmit={setCompanyAccount}
                  providers={externalSignIn.providers}
                  status={externalSignInStatus}
                  visible={providersVisible}
                />

                {showPasswordDivider ? (
                  <div className="fs-public-auth__divider"><span>{t("react.auth.or_use_your_password", "or use your password")}</span></div>
                ) : null}

                <LocalLoginForm
                  accountOptions={accountOptions}
                  accountRegistration={accountRegistration}
                  accountSelectRef={accountSelectRef}
                  activeNotice={activeNotice}
                  enabled={localAuthEnabled}
                  enrollment={enrollment}
                  forgotPasswordAvailable={Boolean(auth.session?.system_email_available)}
                  form={form}
                  mfaRequired={mfaRequired}
                  onCredentialsChanged={resetLoginContinuation}
                  onRestartEnrollment={restartEnrollment}
                  onSubmit={onSubmit}
                  passwordChange={passwordChange}
                  passwordVisible={passwordVisible}
                  rememberMe={rememberMe}
                  setPasswordVisible={setPasswordVisible}
                />
                {companyOnly && !providersVisible ? (
                  <Notice notice={{
                    copy: t("react.auth.company_sign_in_try_general", "Use the general sign-in page or contact your workspace administrator."),
                    title: t("react.auth.company_sign_in_unavailable", "Company sign-in is unavailable."),
                    tone: "neutral",
                  }} role="status" />
                ) : null}
                {companyOnly ? (
                  <Link className="fs-public-auth__quiet-link" to={`/login?next=${encodeURIComponent(nextPath)}`}>{t("react.auth.back_to_sign_in", "Back to sign in")}</Link>
                ) : (
                  <PasswordUnavailableNotice
                    externalUnavailable={externalSignInStatus === "unavailable"}
                    localAuthEnabled={localAuthEnabled}
                    providersVisible={providersVisible}
                  />
                )}
              </>}
            </AuthContentPresence>
          </motion.div>
        </section>
      </main>
    </>
  );
}

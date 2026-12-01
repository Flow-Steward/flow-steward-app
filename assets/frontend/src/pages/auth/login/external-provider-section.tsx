import { useI18n } from "@/lib/i18n/useI18n";
import { useState } from "react";

import { DsLoader } from "@/components/shared/ds-loader";
import { useLoaderDelay } from "@/components/shared/use-loader-delay";
import { Notice } from "@/pages/auth/login/auth-notice";
import {
  appendNextParam,
  type ExternalSignInProvider,
  type ExternalSignInState,
} from "@/pages/auth/login/external-sign-in-options";
import { MotionButton } from "@/pages/auth/public-auth-motion";
import { AUTH_BUTTON_MOTION } from "@/pages/auth/public-auth-motion-config";

function CompanySignInStep({
  account,
  onSubmit,
  providersFound,
}: Readonly<{
  account: string;
  onSubmit: (account: string) => void;
  providersFound: boolean;
}>) {
  const { t } = useI18n();
  const [value, setValue] = useState(account);
  const notFound = Boolean(account) && !providersFound;
  return (
    <form
      aria-label={t("react.auth.company_sign_in", "Company sign-in")}
      className="fs-public-auth__form"
      onSubmit={(event) => {
        event.preventDefault();
        const trimmed = value.trim();
        if (trimmed) onSubmit(trimmed);
      }}
    >
      <div className="fs-public-auth__field">
        <label className="fs-public-auth__field-label" htmlFor="company-identifier">{t("react.auth.company_identifier", "Company identifier")}</label>
        <input
          aria-describedby="company-identifier-help"
          autoCapitalize="none"
          autoComplete="organization"
          className="fs-public-auth__input"
          id="company-identifier"
          onChange={(event) => setValue(event.target.value)}
          spellCheck={false}
          type="text"
          value={value}
        />
        <span className={notFound ? "fs-public-auth__field-helper fs-public-auth__field-helper--error" : "fs-public-auth__field-helper"} id="company-identifier-help">
          {notFound
            ? t("react.auth.company_sign_in_not_found", "No sign-in options were found for this company.")
            : t("react.auth.company_identifier_help", "Enter the identifier your company gave you to see its sign-in options.")}
        </span>
      </div>
      <MotionButton {...AUTH_BUTTON_MOTION} className="fs-public-auth__button" size="lg" type="submit" variant="secondary">
        {t("react.auth.company_sign_in", "Company sign-in")}
      </MotionButton>
    </form>
  );
}

export function ExternalProviderSection({
  account,
  accountHintSupported,
  localAuthEnabled,
  nextPath,
  onCompanySubmit,
  providers,
  status,
  visible,
}: Readonly<{
  account: string;
  accountHintSupported: boolean;
  localAuthEnabled: boolean;
  nextPath: string;
  onCompanySubmit: (account: string) => void;
  providers: ExternalSignInProvider[];
  status: ExternalSignInState["status"];
  visible: boolean;
}>) {
  const { t } = useI18n();
  const loaderShown = useLoaderDelay(status === "loading");
  if (!visible) return null;
  return (
    <section aria-labelledby="public-auth-provider-title" className="fs-public-auth__provider-section">
      <h3 id="public-auth-provider-title">{t("react.auth.continue_with_external_sign_in", "Continue with external sign-in")}</h3>
      {status === "loading" && loaderShown ? <div className="fs-public-auth__provider-loading"><DsLoader label={t("react.auth.loading_sign_in_providers", "Loading sign-in providers…")} variant="orbit-inline" /></div> : null}
      {status === "ready" ? (
        <div className="fs-public-auth__provider-list">
          {providers.map((provider) => (
            <MotionButton {...AUTH_BUTTON_MOTION} asChild className="fs-public-auth__button fs-public-auth__provider-button" key={provider.provider_key} size="lg" variant="secondary">
              <a href={appendNextParam(provider.login_path || "", nextPath)}>{t("react.auth.continue_with", "Continue with")} {provider.display_name}{provider.authorization_host ? ` (${provider.authorization_host})` : ""}</a>
            </MotionButton>
          ))}
        </div>
      ) : null}
      {status === "ready" && accountHintSupported ? (
        <CompanySignInStep account={account} key={account} onSubmit={onCompanySubmit} providersFound={providers.length > 0} />
      ) : null}
      {status === "unavailable" ? (
        <Notice notice={{ copy: localAuthEnabled ? t("react.auth.you_can_still_use_your_email_and_password", "You can still use your email and password.") : t("react.auth.contact_your_workspace_administrator_or_try_again_later", "Contact your workspace administrator or try again later."), title: t("react.auth.no_external_providers_are_available", "No external providers are available."), tone: "neutral" }} role="status" />
      ) : null}
    </section>
  );
}

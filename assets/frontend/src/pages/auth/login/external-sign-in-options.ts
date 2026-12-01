import { firstStringFromUnknownValue } from "@/lib/utils/unknown-values";

export type ExternalSignInProvider = {
  provider_key: string;
  display_name?: string;
  login_path?: string;
  authorization_host?: string;
};

export type ExternalSignInState = {
  /** The company identifier the options were asked for; empty for the first list. */
  account: string;
  /** Some options belong to one company and are listed only once it is named. */
  accountHintSupported: boolean;
  providers: ExternalSignInProvider[];
  requestedPath: string;
  companyName?: string;
  status: "idle" | "loading" | "ready" | "unavailable";
};

export type ExternalSignInOptionsPayload = ExternalSignInProvider[] | {
  account_hint_supported?: unknown;
  company_name?: unknown;
  options?: unknown;
};

/** Safe buttons and whether a company identifier can list more (ADR 0083). */
export function readExternalSignInOptions(payload: ExternalSignInOptionsPayload | null | undefined) {
  const record = payload && !Array.isArray(payload) && typeof payload === "object" ? payload : null;
  const raw: unknown[] = Array.isArray(payload)
    ? payload
    : Array.isArray(record?.options) ? record.options : [];
  const providers = raw
    .map((item) => {
      const provider = (item && typeof item === "object" ? item : {}) as Record<string, unknown>;
      return {
        provider_key: firstStringFromUnknownValue([provider.provider_key, ""]).trim(),
        display_name: firstStringFromUnknownValue([
          provider.display_name,
          provider.provider_key,
          "",
        ]).trim(),
        login_path: firstStringFromUnknownValue([provider.login_path, ""]).trim(),
        authorization_host: firstStringFromUnknownValue([provider.authorization_host, ""]).trim(),
      };
    })
    .filter((provider) => (
      provider.provider_key
      && provider.display_name
      && provider.login_path
      && isSafeLocalPath(provider.login_path)
    ));
  return {
    accountHintSupported: record?.account_hint_supported === true,
    companyName: firstStringFromUnknownValue([record?.company_name, ""]).trim(),
    providers,
  };
}

export function externalSignInOptionsPath(path: string, account: string, companyOnly: boolean) {
  if (!account && !companyOnly) return path;
  const separator = path.includes("?") ? "&" : "?";
  return `${path}${separator}account=${encodeURIComponent(account)}${companyOnly ? "&company_only=1" : ""}`;
}

function isSafeLocalPath(path: string) {
  return path.startsWith("/") && !path.startsWith("//") && !path.includes("\\");
}

export function appendNextParam(path: string, nextPath: string) {
  const separator = path.includes("?") ? "&" : "?";
  return `${path}${separator}next=${encodeURIComponent(nextPath)}`;
}

/**
 * Where a successful sign-in goes: a safe explicit `next`, else the index, whose
 * HomeGate sends each role to its own landing (admins to the Dashboard,
 * operators and viewers to their sections, ADR 0075).
 */
export function normalizeNextPath(raw: string | null, companyOnly = false) {
  if (!raw || !isSafeLocalPath(raw)) return "/";
  if (companyOnly) {
    const target = new URL(raw, globalThis.location.origin);
    if (target.origin !== globalThis.location.origin
      || /^\/(?:app\/)?login(?:\/|$)/i.test(target.pathname)) return "/";
  }
  return raw;
}

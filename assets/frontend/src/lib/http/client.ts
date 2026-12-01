import { HttpError } from "@/lib/http/errors";
import { isApiEnvelope } from "@/lib/http/types";
import { stringFromUnknownValue } from "@/lib/utils/unknown-values";

export const EXPECTED_SESSION_ACCOUNT_HEADER = "x-fs-expected-account";
export const SESSION_ACCOUNT_CONFLICT_EVENT = "fs:session-account-conflict";
let expectedSessionAccount = "";

export function setExpectedSessionAccount(accountId: string): void {
  expectedSessionAccount = accountId;
}

const UNSAFE_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

function readCsrfToken() {
  if (globalThis.document === undefined) {
    return "";
  }

  const parts = document.cookie.split(";").map((value) => value.trim());
  const csrfCookie = parts.find((value) => value.startsWith("fs_csrf="));
  return csrfCookie ? decodeURIComponent(csrfCookie.split("=", 2)[1] ?? "") : "";
}

async function parseResponseBody(response: Response): Promise<unknown> {
  if (response.status === 204) {
    return undefined;
  }

  const contentType = response.headers.get("content-type") || "";

  if (contentType.includes("application/json")) {
    return response.json();
  }

  const text = await response.text();
  if (!text) {
    return undefined;
  }

  try {
    return JSON.parse(text) as unknown;
  } catch {
    return { message: text };
  }
}

export function buildHttpHeaders(init: RequestInit = {}): Headers {
  const headers = new Headers(init.headers);
  const method = (init.method || "GET").toUpperCase();

  if (!headers.has("Accept")) {
    headers.set("Accept", "application/json");
  }

  if (init.body !== undefined && !(init.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  if (UNSAFE_METHODS.has(method) && !headers.has("x-csrf-token")) {
    const csrfToken = readCsrfToken();
    if (csrfToken) {
      headers.set("x-csrf-token", csrfToken);
    }
  }

  return headers;
}

function sessionHeaders(input: RequestInfo | URL, init: RequestInit): Headers {
  const headers = buildHttpHeaders(init);
  if (globalThis.window === undefined || !expectedSessionAccount) return headers;

  const request = input instanceof Request ? input : null;
  const method = (init.method || request?.method || "GET").toUpperCase();
  if (!UNSAFE_METHODS.has(method) || init.credentials === "omit" || headers.has("Authorization")) return headers;

  const url = new URL(request?.url || String(input), window.location.href);
  if (
    url.origin === window.location.origin &&
    !["/api/auth/logout", "/api/auth/switch-account"].includes(url.pathname)
  ) {
    headers.set(EXPECTED_SESSION_ACCOUNT_HEADER, expectedSessionAccount);
  }
  return headers;
}

function notifySessionAccountConflict(response: Response, payload: unknown): void {
  if (
    response.status === 409 &&
    typeof payload === "object" && payload !== null &&
    "code" in payload && payload.code === "session_account_changed"
  ) {
    globalThis.window?.dispatchEvent(new Event(SESSION_ACCOUNT_CONFLICT_EVENT));
  }
}

export async function fetchJson<T>(
  input: RequestInfo | URL,
  init: RequestInit = {},
): Promise<T> {
  const headers = sessionHeaders(input, init);
  const response = await fetch(input, {
    ...init,
    credentials: init.credentials || "same-origin",
    headers,
  });

  const payload = await parseResponseBody(response);
  notifySessionAccountConflict(response, payload);

  if (isApiEnvelope(payload)) {
    if (!payload.ok) {
      throw new HttpError({
        headers: response.headers,
        status: payload.error?.status ?? response.status,
        url: response.url || stringFromUnknownValue(input),
        payload,
      });
    }
    return payload.data as T;
  }

  if (!response.ok) {
    throw new HttpError({
      headers: response.headers,
      status: response.status,
      url: response.url || stringFromUnknownValue(input),
      payload,
    });
  }

  return payload as T;
}

/** A text body as it is, with the same credentials and errors as `fetchJson`. */
export async function fetchText(input: RequestInfo | URL, init: RequestInit = {}): Promise<string> {
  const headers = sessionHeaders(input, { ...init, headers: { Accept: "text/plain", ...init.headers } });
  const response = await fetch(input, {
    ...init,
    credentials: init.credentials || "same-origin",
    headers,
  });
  if (!response.ok) {
    const payload = await parseResponseBody(response);
    notifySessionAccountConflict(response, payload);
    throw new HttpError({
      headers: response.headers,
      status: response.status,
      url: response.url || stringFromUnknownValue(input),
      payload,
    });
  }
  return await response.text();
}

/** A file's bytes for a previewer the page runs itself, read with the session. */
export async function fetchArrayBuffer(input: RequestInfo | URL, init: RequestInit = {}): Promise<ArrayBuffer> {
  const headers = sessionHeaders(input, { ...init, headers: { Accept: "application/octet-stream", ...init.headers } });
  const response = await fetch(input, {
    ...init,
    credentials: init.credentials || "same-origin",
    headers,
  });
  if (!response.ok) {
    const payload = await parseResponseBody(response);
    notifySessionAccountConflict(response, payload);
    throw new HttpError({
      headers: response.headers,
      status: response.status,
      url: response.url || stringFromUnknownValue(input),
      payload,
    });
  }
  return await response.arrayBuffer();
}

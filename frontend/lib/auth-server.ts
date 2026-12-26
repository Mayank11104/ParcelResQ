import { NextResponse } from "next/server";
import {
  isValidOperatorProfile,
  type AuthErrorPayload,
  type LogoutResultPayload,
  type OperatorProfile,
  type OperatorSessionResponse,
} from "@/features/auth/types";
import {
  buildNoStoreJsonResponse,
  getBackendServerConfig,
  type BackendFetchFn,
} from "@/lib/backend-proxy";

export const DEV_OPERATOR_COOKIE_NAME = "parcelresq_op_session";
export const PROD_OPERATOR_COOKIE_NAME = "__Host-parcelresq_op_session";

const AUTH_REQUEST_TIMEOUT_MS = 8_000;
const MIN_COOKIE_TTL_SECONDS = 60;
const MAX_COOKIE_TTL_SECONDS = 86_400;

export function isProductionAuthEnv(): boolean {
  return process.env.NODE_ENV === "production";
}

export function getOperatorCookieName(): string {
  return isProductionAuthEnv()
    ? PROD_OPERATOR_COOKIE_NAME
    : DEV_OPERATOR_COOKIE_NAME;
}

export function getCookieMaxAgeSeconds(
  expiresIn?: number,
  expiresAtIso?: string,
  nowMs = Date.now(),
): number {
  let maxAge = 3600;
  if (typeof expiresIn === "number" && Number.isFinite(expiresIn) && expiresIn > 0) {
    maxAge = Math.floor(expiresIn);
  } else if (typeof expiresAtIso === "string") {
    const expMs = Date.parse(expiresAtIso);
    if (!Number.isNaN(expMs)) {
      maxAge = Math.floor((expMs - nowMs) / 1000);
    }
  }
  return Math.max(MIN_COOKIE_TTL_SECONDS, Math.min(MAX_COOKIE_TTL_SECONDS, maxAge));
}

export function parseCookieHeader(
  cookieHeader: string | null | undefined,
): Record<string, string> {
  const result: Record<string, string> = {};
  if (!cookieHeader) {
    return result;
  }
  for (const part of cookieHeader.split(";")) {
    const idx = part.indexOf("=");
    if (idx <= 0) {
      continue;
    }
    const name = part.slice(0, idx).trim();
    const rawVal = part.slice(idx + 1).trim();
    if (!name || !rawVal) {
      continue;
    }
    try {
      result[name] = decodeURIComponent(rawVal);
    } catch {
      result[name] = rawVal;
    }
  }
  return result;
}

export function readOperatorTokenFromRequest(request: Request): string | null {
  const cookies = parseCookieHeader(request.headers.get("cookie"));
  const primary = cookies[getOperatorCookieName()];
  if (primary && !/\s/.test(primary)) {
    return primary;
  }
  return null;
}

export function attachOperatorSessionCookie(
  response: NextResponse,
  token: string,
  maxAgeSeconds: number,
): void {
  const isProd = isProductionAuthEnv();
  response.cookies.set({
    name: getOperatorCookieName(),
    value: token,
    httpOnly: true,
    secure: isProd,
    sameSite: "lax",
    path: "/",
    maxAge: maxAgeSeconds,
  });
}

export function clearOperatorSessionCookies(response: NextResponse): void {
  const isProd = isProductionAuthEnv();
  response.cookies.set({
    name: DEV_OPERATOR_COOKIE_NAME,
    value: "",
    httpOnly: true,
    secure: isProd,
    sameSite: "lax",
    path: "/",
    maxAge: 0,
  });
  response.cookies.set({
    name: PROD_OPERATOR_COOKIE_NAME,
    value: "",
    httpOnly: true,
    secure: true,
    sameSite: "lax",
    path: "/",
    maxAge: 0,
  });
}

interface ParsedOrigin {
  protocol: "http:" | "https:";
  host: string;
}

function parseStrictOriginHeader(rawOrigin: string): ParsedOrigin | null {
  const trimmed = rawOrigin.trim();
  if (!trimmed || trimmed.toLowerCase() === "null") {
    return null;
  }
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
      return null;
    }
    if (
      !parsed.host ||
      parsed.username !== "" ||
      parsed.password !== "" ||
      parsed.pathname !== "/" ||
      parsed.search !== "" ||
      parsed.hash !== ""
    ) {
      return null;
    }
    return {
      protocol: parsed.protocol,
      host: parsed.host.toLowerCase(),
    };
  } catch {
    return null;
  }
}

function parseRefererOrigin(rawReferer: string): ParsedOrigin | null {
  const trimmed = rawReferer.trim();
  if (!trimmed) {
    return null;
  }
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
      return null;
    }
    if (!parsed.host || parsed.username !== "" || parsed.password !== "") {
      return null;
    }
    return {
      protocol: parsed.protocol,
      host: parsed.host.toLowerCase(),
    };
  } catch {
    return null;
  }
}

function parseUniformCommaHeader(rawValue: string | null): {
  present: boolean;
  value: string | null;
  valid: boolean;
} {
  if (!rawValue) {
    return { present: false, value: null, valid: true };
  }
  const parts = rawValue
    .split(",")
    .map((part) => part.trim())
    .filter((part) => part.length > 0);
  if (parts.length === 0) {
    return { present: true, value: null, valid: false };
  }
  const firstLower = parts[0].toLowerCase();
  if (parts.some((part) => part.toLowerCase() !== firstLower)) {
    return { present: true, value: null, valid: false };
  }
  return { present: true, value: parts[0], valid: true };
}

function parseCanonicalHost(
  rawHost: string,
  protocolForDefaultPort: "http:" | "https:",
): string | null {
  const trimmed = rawHost.trim();
  if (!trimmed || /[\s,/@?#\\]/.test(trimmed)) {
    return null;
  }
  try {
    const parsed = new URL(`${protocolForDefaultPort}//${trimmed}`);
    if (
      !parsed.hostname ||
      !parsed.host ||
      parsed.username !== "" ||
      parsed.password !== "" ||
      parsed.pathname !== "/" ||
      parsed.search !== "" ||
      parsed.hash !== ""
    ) {
      return null;
    }
    return parsed.host.toLowerCase();
  } catch {
    return null;
  }
}

function isTrustProxyEnabled(): boolean {
  return process.env.PARCELRESQ_TRUST_PROXY?.trim().toLowerCase() === "true";
}

function makeOriginForbiddenResponse(
  code: string,
  error: string,
): NextResponse<AuthErrorPayload> {
  return buildNoStoreJsonResponse<AuthErrorPayload>(
    {
      error,
      code,
      statusCode: 403,
    },
    { status: 403 },
  );
}

export function validateSameOriginPostRequest(
  request: Request,
): NextResponse<AuthErrorPayload> | null {
  const originHeader = request.headers.get("origin")?.trim() || null;
  const refererHeader = request.headers.get("referer")?.trim() || null;

  if (!originHeader && !refererHeader) {
    return makeOriginForbiddenResponse(
      "MISSING_ORIGIN_OR_REFERER",
      "Browser authentication requests require a valid same-origin Origin or Referer header.",
    );
  }

  const parsedOrigin = originHeader ? parseStrictOriginHeader(originHeader) : null;
  if (originHeader && !parsedOrigin) {
    return makeOriginForbiddenResponse(
      "CROSS_ORIGIN_FORBIDDEN",
      "Invalid Origin header on authentication request.",
    );
  }

  const parsedReferer = refererHeader ? parseRefererOrigin(refererHeader) : null;
  if (refererHeader && !parsedReferer) {
    return makeOriginForbiddenResponse(
      "CROSS_ORIGIN_FORBIDDEN",
      "Invalid Referer header on authentication request.",
    );
  }

  const primaryCallerOrigin = parsedOrigin ?? parsedReferer;
  if (!primaryCallerOrigin) {
    return makeOriginForbiddenResponse(
      "MISSING_ORIGIN_OR_REFERER",
      "Browser authentication requests require a valid same-origin Origin or Referer header.",
    );
  }

  if (
    parsedOrigin &&
    parsedReferer &&
    (parsedOrigin.protocol !== parsedReferer.protocol ||
      parsedOrigin.host !== parsedReferer.host)
  ) {
    return makeOriginForbiddenResponse(
      "CROSS_ORIGIN_FORBIDDEN",
      "Conflicting Origin and Referer headers on authentication request.",
    );
  }

  const trustProxy = isTrustProxyEnabled();
  const forwardedHostInfo = parseUniformCommaHeader(
    request.headers.get("x-forwarded-host"),
  );
  const forwardedProtoInfo = parseUniformCommaHeader(
    request.headers.get("x-forwarded-proto"),
  );

  let expectedProtocol: "http:" | "https:" | null = null;
  if (trustProxy && forwardedProtoInfo.present) {
    if (!forwardedProtoInfo.valid || !forwardedProtoInfo.value) {
      return makeOriginForbiddenResponse(
        "INVALID_PROXY_HEADERS",
        "Conflicting forwarded protocol headers on authentication request.",
      );
    }
    const lowerProto = forwardedProtoInfo.value.toLowerCase();
    if (lowerProto !== "http" && lowerProto !== "https") {
      return makeOriginForbiddenResponse(
        "INVALID_PROXY_HEADERS",
        "Unsupported forwarded protocol header on authentication request.",
      );
    }
    expectedProtocol = `${lowerProto}:`;
  }

  const configuredOriginRaw = process.env.PARCELRESQ_APP_ORIGIN?.trim() || null;
  if (configuredOriginRaw) {
    const pinnedOrigin = parseStrictOriginHeader(configuredOriginRaw);
    if (!pinnedOrigin) {
      return buildNoStoreJsonResponse<AuthErrorPayload>(
        {
          error: "Authentication origin configuration is invalid.",
          code: "AUTH_ORIGIN_CONFIG_INVALID",
          statusCode: 503,
        },
        { status: 503 },
      );
    }

    if (trustProxy) {
      if (expectedProtocol && expectedProtocol !== pinnedOrigin.protocol) {
        return makeOriginForbiddenResponse(
          "INVALID_PROXY_HEADERS",
          "Reverse proxy protocol header does not match configured application origin.",
        );
      }
      if (forwardedHostInfo.present) {
        const proxyHost =
          forwardedHostInfo.valid && forwardedHostInfo.value
            ? parseCanonicalHost(forwardedHostInfo.value, pinnedOrigin.protocol)
            : null;
        if (!proxyHost || proxyHost !== pinnedOrigin.host) {
          return makeOriginForbiddenResponse(
            "INVALID_PROXY_HEADERS",
            "Reverse proxy host header does not match configured application origin.",
          );
        }
      }
    }

    if (
      primaryCallerOrigin.protocol !== pinnedOrigin.protocol ||
      primaryCallerOrigin.host !== pinnedOrigin.host
    ) {
      return makeOriginForbiddenResponse(
        "CROSS_ORIGIN_FORBIDDEN",
        "Cross-origin authentication requests are not allowed.",
      );
    }
    return null;
  }

  const hostHeader = request.headers.get("host")?.trim() || null;
  let rawExpectedHost: string | null = null;

  if (trustProxy && forwardedHostInfo.present) {
    if (!forwardedHostInfo.valid || !forwardedHostInfo.value) {
      return makeOriginForbiddenResponse(
        "INVALID_PROXY_HEADERS",
        "Conflicting forwarded host headers on authentication request.",
      );
    }
    rawExpectedHost = forwardedHostInfo.value;
  } else if (hostHeader) {
    rawExpectedHost = hostHeader;
  } else {
    try {
      rawExpectedHost = new URL(request.url).host;
    } catch {
      rawExpectedHost = null;
    }
  }

  if (!rawExpectedHost) {
    return makeOriginForbiddenResponse(
      "INVALID_ORIGIN",
      "Unable to verify request host.",
    );
  }

  const normalizedExpectedHost = parseCanonicalHost(
    rawExpectedHost,
    expectedProtocol ?? primaryCallerOrigin.protocol,
  );
  if (!normalizedExpectedHost) {
    return makeOriginForbiddenResponse(
      "INVALID_ORIGIN",
      "Invalid host header on authentication request.",
    );
  }

  if (expectedProtocol && primaryCallerOrigin.protocol !== expectedProtocol) {
    return makeOriginForbiddenResponse(
      "CROSS_ORIGIN_FORBIDDEN",
      "Request origin protocol does not match reverse proxy protocol.",
    );
  }

  if (primaryCallerOrigin.host !== normalizedExpectedHost) {
    return makeOriginForbiddenResponse(
      "CROSS_ORIGIN_FORBIDDEN",
      "Cross-origin authentication requests are not allowed.",
    );
  }

  return null;
}

export type VerifyTokenOutcome =
  | { status: "valid"; operator: OperatorProfile }
  | { status: "unauthorized" }
  | { status: "unavailable"; statusCode: number; code: string; error: string };

export async function verifyOperatorTokenWithBackend(
  token: string | null | undefined,
  options?: { fetchFn?: BackendFetchFn; timeoutMs?: number },
): Promise<VerifyTokenOutcome> {
  if (!token || !token.trim() || /\s/.test(token)) {
    return { status: "unauthorized" };
  }

  let baseUrl: string;
  try {
    baseUrl = getBackendServerConfig().baseUrl;
  } catch {
    return {
      status: "unavailable",
      statusCode: 503,
      code: "BACKEND_CONFIG_INVALID",
      error: "Authentication service configuration is invalid.",
    };
  }

  const fetchImpl = options?.fetchFn ?? fetch;

  try {
    const upstream = await fetchImpl(`${baseUrl}/api/auth/me`, {
      method: "GET",
      headers: {
        Accept: "application/json",
        Authorization: `Bearer ${token.trim()}`,
      },
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(options?.timeoutMs ?? AUTH_REQUEST_TIMEOUT_MS),
    });

    if (upstream.status === 401 || upstream.status === 403) {
      return { status: "unauthorized" };
    }
    if (upstream.status === 503) {
      return {
        status: "unavailable",
        statusCode: 503,
        code: "AUTH_NOT_CONFIGURED",
        error: "Operator sign-in is not configured on the backend yet.",
      };
    }
    if (!upstream.ok) {
      return {
        status: "unavailable",
        statusCode: 502,
        code: "AUTH_UPSTREAM_ERROR",
        error: "Unable to verify operator session right now.",
      };
    }

    const payload = await upstream.json();
    if (!isValidOperatorProfile(payload)) {
      return {
        status: "unavailable",
        statusCode: 502,
        code: "INVALID_AUTH_RESPONSE",
        error: "Received unexpected authentication response from service.",
      };
    }

    return { status: "valid", operator: payload };
  } catch (error) {
    const isTimeout =
      error instanceof Error &&
      (error.name === "TimeoutError" || error.name === "AbortError");
    return {
      status: "unavailable",
      statusCode: isTimeout ? 504 : 502,
      code: isTimeout ? "AUTH_TIMEOUT" : "AUTH_BACKEND_UNREACHABLE",
      error: isTimeout
        ? "Sign-in verification timed out. Please try again."
        : "Authentication service is temporarily unavailable.",
    };
  }
}

export async function requireOperatorSessionForRoute(
  request: Request,
  options?: { fetchFn?: BackendFetchFn },
): Promise<OperatorProfile | NextResponse<AuthErrorPayload>> {
  const token = readOperatorTokenFromRequest(request);
  const outcome = await verifyOperatorTokenWithBackend(token, options);

  if (outcome.status === "valid") {
    return outcome.operator;
  }

  if (outcome.status === "unauthorized") {
    const resp = buildNoStoreJsonResponse<AuthErrorPayload>(
      {
        error: "Your operator session has expired or is missing. Please sign in.",
        code: "OPERATOR_UNAUTHORIZED",
        statusCode: 401,
      },
      { status: 401 },
    );
    clearOperatorSessionCookies(resp);
    return resp;
  }

  return buildNoStoreJsonResponse<AuthErrorPayload>(
    {
      error: outcome.error,
      code: outcome.code,
      statusCode: outcome.statusCode,
    },
    { status: outcome.statusCode },
  );
}

export async function handleOperatorLogin(
  request: Request,
  options?: { fetchFn?: BackendFetchFn; timeoutMs?: number },
): Promise<NextResponse<OperatorSessionResponse | AuthErrorPayload>> {
  const originError = validateSameOriginPostRequest(request);
  if (originError) {
    return originError;
  }

  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return buildNoStoreJsonResponse<AuthErrorPayload>(
      {
        error: "Please enter both your username and password.",
        code: "INVALID_REQUEST_BODY",
        statusCode: 400,
      },
      { status: 400 },
    );
  }

  if (!body || typeof body !== "object") {
    return buildNoStoreJsonResponse<AuthErrorPayload>(
      {
        error: "Please enter both your username and password.",
        code: "INVALID_REQUEST_BODY",
        statusCode: 400,
      },
      { status: 400 },
    );
  }

  const record = body as Record<string, unknown>;
  const username =
    typeof record.username === "string" ? record.username.trim() : "";
  const password =
    typeof record.password === "string" ? record.password : "";

  if (!username || !password) {
    return buildNoStoreJsonResponse<AuthErrorPayload>(
      {
        error: "Username and password are both required.",
        code: "MISSING_CREDENTIALS",
        statusCode: 400,
      },
      { status: 400 },
    );
  }

  if (username.length > 120 || password.length > 256) {
    return buildNoStoreJsonResponse<AuthErrorPayload>(
      {
        error: "Entered credentials exceed allowed length.",
        code: "INVALID_CREDENTIALS_LENGTH",
        statusCode: 422,
      },
      { status: 422 },
    );
  }

  let baseUrl: string;
  try {
    baseUrl = getBackendServerConfig().baseUrl;
  } catch {
    return buildNoStoreJsonResponse<AuthErrorPayload>(
      {
        error: "Sign-in configuration is invalid. Please contact your administrator.",
        code: "BACKEND_CONFIG_INVALID",
        statusCode: 503,
      },
      { status: 503 },
    );
  }

  const fetchImpl = options?.fetchFn ?? fetch;

  let upstream: Response;
  try {
    upstream = await fetchImpl(`${baseUrl}/api/auth/login`, {
      method: "POST",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ username, password }),
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(options?.timeoutMs ?? AUTH_REQUEST_TIMEOUT_MS),
    });
  } catch (error) {
    const isTimeout =
      error instanceof Error &&
      (error.name === "TimeoutError" || error.name === "AbortError");
    return buildNoStoreJsonResponse<AuthErrorPayload>(
      {
        error: isTimeout
          ? "Sign-in timed out. Please try again."
          : "Authentication service is temporarily unavailable. Please try again.",
        code: isTimeout ? "AUTH_TIMEOUT" : "AUTH_BACKEND_UNREACHABLE",
        statusCode: isTimeout ? 504 : 502,
      },
      { status: isTimeout ? 504 : 502 },
    );
  }

  if (upstream.status === 401 || upstream.status === 403) {
    return buildNoStoreJsonResponse<AuthErrorPayload>(
      {
        error: "Invalid username or password.",
        code: "INVALID_CREDENTIALS",
        statusCode: 401,
      },
      { status: 401 },
    );
  }

  if (upstream.status === 422) {
    return buildNoStoreJsonResponse<AuthErrorPayload>(
      {
        error: "Please check your username and password and try again.",
        code: "VALIDATION_ERROR",
        statusCode: 422,
      },
      { status: 422 },
    );
  }

  if (upstream.status === 503) {
    return buildNoStoreJsonResponse<AuthErrorPayload>(
      {
        error: "Operator authentication is not configured yet. Please contact your administrator.",
        code: "AUTH_NOT_CONFIGURED",
        statusCode: 503,
      },
      { status: 503 },
    );
  }

  if (!upstream.ok) {
    return buildNoStoreJsonResponse<AuthErrorPayload>(
      {
        error: "Unable to sign in right now. Please try again later.",
        code: "AUTH_UPSTREAM_ERROR",
        statusCode: 502,
      },
      { status: 502 },
    );
  }

  let data: unknown;
  try {
    data = await upstream.json();
  } catch {
    return buildNoStoreJsonResponse<AuthErrorPayload>(
      {
        error: "Received unexpected response from authentication service.",
        code: "INVALID_AUTH_RESPONSE",
        statusCode: 502,
      },
      { status: 502 },
    );
  }

  if (!data || typeof data !== "object") {
    return buildNoStoreJsonResponse<AuthErrorPayload>(
      {
        error: "Received unexpected response from authentication service.",
        code: "INVALID_AUTH_RESPONSE",
        statusCode: 502,
      },
      { status: 502 },
    );
  }

  const parsed = data as Record<string, unknown>;
  const accessToken =
    typeof parsed.access_token === "string" ? parsed.access_token.trim() : "";
  const operatorRaw = parsed.operator;

  if (!accessToken || /\s/.test(accessToken) || !isValidOperatorProfile(operatorRaw)) {
    return buildNoStoreJsonResponse<AuthErrorPayload>(
      {
        error: "Authentication service returned an incomplete session response.",
        code: "INVALID_AUTH_RESPONSE",
        statusCode: 502,
      },
      { status: 502 },
    );
  }

  const maxAgeSeconds = getCookieMaxAgeSeconds(
    typeof parsed.expires_in === "number" ? parsed.expires_in : undefined,
    typeof parsed.expires_at === "string" ? parsed.expires_at : undefined,
  );

  const safeOperator: OperatorProfile = {
    authenticated: true,
    operator_id: operatorRaw.operator_id,
    username: operatorRaw.username,
    display_name: operatorRaw.display_name,
    tenant_scope: operatorRaw.tenant_scope,
  };

  const response = buildNoStoreJsonResponse<OperatorSessionResponse>(
    {
      authenticated: true,
      operator: safeOperator,
    },
    { status: 200 },
  );
  attachOperatorSessionCookie(response, accessToken, maxAgeSeconds);
  return response;
}

export async function handleOperatorLogout(
  request: Request,
  options?: { fetchFn?: BackendFetchFn; timeoutMs?: number },
): Promise<NextResponse<LogoutResultPayload | AuthErrorPayload>> {
  const originError = validateSameOriginPostRequest(request);
  if (originError) {
    return originError;
  }

  const token = readOperatorTokenFromRequest(request);
  let backendNotified = false;

  if (token) {
    try {
      const { baseUrl } = getBackendServerConfig();
      const fetchImpl = options?.fetchFn ?? fetch;
      const upstream = await fetchImpl(`${baseUrl}/api/auth/logout`, {
        method: "POST",
        headers: {
          Accept: "application/json",
          Authorization: `Bearer ${token}`,
        },
        cache: "no-store",
        redirect: "error",
        signal: AbortSignal.timeout(options?.timeoutMs ?? AUTH_REQUEST_TIMEOUT_MS),
      });
      backendNotified = upstream.ok;
    } catch {
      backendNotified = false;
    }
  }

  const response = buildNoStoreJsonResponse<LogoutResultPayload>(
    {
      loggedOut: true,
      immediateRevocation: false,
      revocationMode: "stateless_expiry",
      backendNotified,
      message: backendNotified
        ? "Signed out on this browser. Existing tokens remain stateless until expiration."
        : "Browser session cleared locally. Backend confirmation was unavailable, and existing tokens remain stateless until expiration.",
    },
    { status: 200 },
  );
  clearOperatorSessionCookies(response);
  return response;
}

export async function handleOperatorSessionMe(
  request: Request,
  options?: { fetchFn?: BackendFetchFn },
): Promise<NextResponse<OperatorSessionResponse | AuthErrorPayload>> {
  const token = readOperatorTokenFromRequest(request);
  const outcome = await verifyOperatorTokenWithBackend(token, options);

  if (outcome.status === "valid") {
    return buildNoStoreJsonResponse<OperatorSessionResponse>(
      { authenticated: true, operator: outcome.operator },
      { status: 200 },
    );
  }

  if (outcome.status === "unauthorized") {
    const response = buildNoStoreJsonResponse<AuthErrorPayload>(
      {
        error: "Your operator session is invalid or expired.",
        code: "OPERATOR_UNAUTHORIZED",
        statusCode: 401,
      },
      { status: 401 },
    );
    clearOperatorSessionCookies(response);
    return response;
  }

  return buildNoStoreJsonResponse<AuthErrorPayload>(
    {
      error: outcome.error,
      code: outcome.code,
      statusCode: outcome.statusCode,
    },
    { status: outcome.statusCode },
  );
}

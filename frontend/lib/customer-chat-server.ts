import { NextResponse } from "next/server";
import {
  isProductionAuthEnv,
  parseCookieHeader,
  validateSameOriginPostRequest,
} from "@/lib/auth-server";

export const DEV_CUSTOMER_COOKIE_NAME = "parcelresq_cust_session";
export const PROD_CUSTOMER_COOKIE_NAME = "__Host-parcelresq_cust_session";

const DEFAULT_TIMEOUT_MS = 10_000;
const MIN_COOKIE_TTL_SECONDS = 60;
const MAX_COOKIE_TTL_SECONDS = 259_200; // 72h max

export function getCustomerCookieName(): string {
  return isProductionAuthEnv()
    ? PROD_CUSTOMER_COOKIE_NAME
    : DEV_CUSTOMER_COOKIE_NAME;
}

function getBackendBaseUrl(): string {
  const raw =
    process.env.PARCELRESQ_BACKEND_URL?.trim() || "http://127.0.0.1:8000";
  const parsed = new URL(raw);
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    throw new Error("Invalid backend URL protocol");
  }
  return raw.replace(/\/+$/, "");
}

function noStoreJson<T>(data: T, status: number): NextResponse<T> {
  const resp = NextResponse.json(data, { status });
  resp.headers.set("Cache-Control", "no-store");
  resp.headers.set("Pragma", "no-cache");
  resp.headers.set("X-Content-Type-Options", "nosniff");
  return resp;
}

export function readCustomerTokenFromRequest(request: Request): string | null {
  const cookies = parseCookieHeader(request.headers.get("cookie"));
  const token = cookies[getCustomerCookieName()];
  if (token && /^[A-Za-z0-9_\-]{32,128}$/.test(token)) {
    return token;
  }
  return null;
}

export function attachCustomerSessionCookie(
  response: NextResponse,
  token: string,
  expiresAtIso?: string,
): void {
  let maxAge = 86_400;
  if (expiresAtIso) {
    const expMs = Date.parse(expiresAtIso);
    if (!Number.isNaN(expMs)) {
      maxAge = Math.floor((expMs - Date.now()) / 1000);
    }
  }
  maxAge = Math.max(MIN_COOKIE_TTL_SECONDS, Math.min(MAX_COOKIE_TTL_SECONDS, maxAge));

  response.cookies.set({
    name: getCustomerCookieName(),
    value: token,
    httpOnly: true,
    secure: isProductionAuthEnv(),
    sameSite: "lax",
    path: "/",
    maxAge,
  });
}

export function clearCustomerSessionCookies(response: NextResponse): void {
  response.cookies.set({
    name: DEV_CUSTOMER_COOKIE_NAME,
    value: "",
    httpOnly: true,
    secure: isProductionAuthEnv(),
    sameSite: "lax",
    path: "/",
    maxAge: 0,
  });
  response.cookies.set({
    name: PROD_CUSTOMER_COOKIE_NAME,
    value: "",
    httpOnly: true,
    secure: true,
    sameSite: "lax",
    path: "/",
    maxAge: 0,
  });
}

function rejectUnauthorized(): NextResponse {
  const resp = noStoreJson(
    {
      error: "Your chat session has expired or is invalid. Please enter a valid access code.",
      code: "CUSTOMER_SESSION_INVALID",
    },
    401,
  );
  clearCustomerSessionCookies(resp);
  return resp;
}

export async function handleCustomerSessionExchange(
  request: Request,
  fetchFn: typeof fetch = fetch,
): Promise<NextResponse> {
  const originErr = validateSameOriginPostRequest(request);
  if (originErr) {
    return originErr;
  }

  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return noStoreJson(
      { error: "Please enter a valid access code.", code: "INVALID_BODY" },
      400,
    );
  }
  const rawToken =
    body && typeof body === "object" && "token" in body && typeof (body as { token: unknown }).token === "string"
      ? (body as { token: string }).token.trim()
      : "";
  if (!/^[A-Za-z0-9_\-]{32,128}$/.test(rawToken)) {
    return noStoreJson(
      { error: "Please enter a valid access code.", code: "INVALID_TOKEN_FORMAT" },
      400,
    );
  }

  try {
    const upstream = await fetchFn(`${getBackendBaseUrl()}/api/customer/session`, {
      method: "POST",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ token: rawToken }),
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(DEFAULT_TIMEOUT_MS),
    });

    if (upstream.status === 401 || upstream.status === 403) {
      return rejectUnauthorized();
    }
    if (upstream.status === 429) {
      return noStoreJson(
        { error: "Too many attempts. Please wait a moment and try again.", code: "RATE_LIMITED" },
        429,
      );
    }
    if (!upstream.ok) {
      return noStoreJson(
        { error: "Unable to verify your chat session right now.", code: "SESSION_UNAVAILABLE" },
        503,
      );
    }

    const data = (await upstream.json()) as { expires_at?: string };
    const resp = noStoreJson(data, 200);
    // Raw token stays strictly inside HttpOnly cookie — NEVER returned in JSON body
    attachCustomerSessionCookie(resp, rawToken, data.expires_at);
    return resp;
  } catch {
    return noStoreJson(
      { error: "Chat service is temporarily unavailable.", code: "UPSTREAM_UNREACHABLE" },
      502,
    );
  }
}

export async function handleCustomerSessionRevoke(
  request: Request,
  fetchFn: typeof fetch = fetch,
): Promise<NextResponse> {
  const originErr = validateSameOriginPostRequest(request);
  if (originErr) {
    return originErr;
  }

  const token = readCustomerTokenFromRequest(request);
  if (token) {
    try {
      await fetchFn(`${getBackendBaseUrl()}/api/customer/session`, {
        method: "DELETE",
        headers: {
          Accept: "application/json",
          "X-Customer-Token": token,
        },
        cache: "no-store",
        redirect: "error",
        signal: AbortSignal.timeout(DEFAULT_TIMEOUT_MS),
      });
    } catch {
      // Always clear local browser cookie even if backend is unreachable
    }
  }
  const resp = noStoreJson({ revoked: true }, 200);
  clearCustomerSessionCookies(resp);
  return resp;
}

export async function handleCustomerConversationGet(
  request: Request,
  fetchFn: typeof fetch = fetch,
): Promise<NextResponse> {
  const token = readCustomerTokenFromRequest(request);
  if (!token) {
    return rejectUnauthorized();
  }
  try {
    const upstream = await fetchFn(`${getBackendBaseUrl()}/api/customer/conversation`, {
      method: "GET",
      headers: { Accept: "application/json", "X-Customer-Token": token },
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(DEFAULT_TIMEOUT_MS),
    });
    if (upstream.status === 401 || upstream.status === 403) {
      return rejectUnauthorized();
    }
    if (!upstream.ok) {
      return noStoreJson(
        { error: "Unable to load delivery chat details.", code: "CONVERSATION_UNAVAILABLE" },
        upstream.status === 429 ? 429 : 503,
      );
    }
    return noStoreJson(await upstream.json(), 200);
  } catch {
    return noStoreJson(
      { error: "Chat service is temporarily unavailable.", code: "UPSTREAM_UNREACHABLE" },
      502,
    );
  }
}

export async function handleCustomerMessagesGet(
  request: Request,
  fetchFn: typeof fetch = fetch,
): Promise<NextResponse> {
  const token = readCustomerTokenFromRequest(request);
  if (!token) {
    return rejectUnauthorized();
  }
  const url = new URL(request.url);
  const limit = Math.min(100, Math.max(1, Number(url.searchParams.get("limit") || 50) || 50));
  const offset = Math.max(0, Number(url.searchParams.get("offset") || 0) || 0);

  try {
    const upstream = await fetchFn(
      `${getBackendBaseUrl()}/api/customer/messages?limit=${limit}&offset=${offset}`,
      {
        method: "GET",
        headers: { Accept: "application/json", "X-Customer-Token": token },
        cache: "no-store",
        redirect: "error",
        signal: AbortSignal.timeout(DEFAULT_TIMEOUT_MS),
      },
    );
    if (upstream.status === 401 || upstream.status === 403) {
      return rejectUnauthorized();
    }
    if (!upstream.ok) {
      return noStoreJson(
        { error: "Unable to load messages right now.", code: "MESSAGES_UNAVAILABLE" },
        upstream.status === 429 ? 429 : 503,
      );
    }
    return noStoreJson(await upstream.json(), 200);
  } catch {
    return noStoreJson(
      { error: "Chat service is temporarily unavailable.", code: "UPSTREAM_UNREACHABLE" },
      502,
    );
  }
}

export async function handleCustomerMessagePost(
  request: Request,
  fetchFn: typeof fetch = fetch,
): Promise<NextResponse> {
  const originErr = validateSameOriginPostRequest(request);
  if (originErr) {
    return originErr;
  }
  const token = readCustomerTokenFromRequest(request);
  if (!token) {
    return rejectUnauthorized();
  }

  let body: Record<string, unknown>;
  try {
    const parsed = await request.json();
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      throw new Error("bad");
    }
    body = parsed as Record<string, unknown>;
  } catch {
    return noStoreJson({ error: "Invalid message request.", code: "INVALID_BODY" }, 400);
  }

  const content = typeof body.content === "string" ? body.content : "";
  if (!content.trim() || content.length > 2000) {
    return noStoreJson(
      { error: "Message must be between 1 and 2,000 characters.", code: "INVALID_CONTENT" },
      422,
    );
  }
  const outbound: Record<string, string> = { content };
  if (typeof body.language === "string" && ["en", "hi", "hinglish", "ta"].includes(body.language)) {
    outbound.language = body.language;
  }
  if (typeof body.idempotency_key === "string" && body.idempotency_key.trim().length > 0 && body.idempotency_key.length <= 128) {
    outbound.idempotency_key = body.idempotency_key.trim();
  }

  try {
    const upstream = await fetchFn(`${getBackendBaseUrl()}/api/customer/messages`, {
      method: "POST",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        "X-Customer-Token": token,
      },
      body: JSON.stringify(outbound),
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(DEFAULT_TIMEOUT_MS),
    });
    if (upstream.status === 401 || upstream.status === 403) {
      return rejectUnauthorized();
    }
    if (upstream.status === 429) {
      return noStoreJson(
        { error: "You are sending messages too quickly. Please wait a moment.", code: "RATE_LIMITED" },
        429,
      );
    }
    if (upstream.status === 409) {
      return noStoreJson(
        { error: "Your previous message is still being processed. Please retry shortly.", code: "CONFLICT" },
        409,
      );
    }
    if (upstream.status === 413 || upstream.status === 422) {
      return noStoreJson(
        { error: "Your message could not be accepted. Please shorten or rephrase it.", code: "VALIDATION_ERROR" },
        upstream.status,
      );
    }
    if (!upstream.ok) {
      return noStoreJson(
        { error: "Unable to send your message right now. Please try again.", code: "SEND_FAILED" },
        503,
      );
    }
    return noStoreJson(await upstream.json(), 200);
  } catch {
    return noStoreJson(
      { error: "Chat service is temporarily unavailable.", code: "UPSTREAM_UNREACHABLE" },
      502,
    );
  }
}

export async function handleCustomerConfirmPost(
  request: Request,
  fetchFn: typeof fetch = fetch,
): Promise<NextResponse> {
  const originErr = validateSameOriginPostRequest(request);
  if (originErr) {
    return originErr;
  }
  const token = readCustomerTokenFromRequest(request);
  if (!token) {
    return rejectUnauthorized();
  }

  let body: Record<string, unknown>;
  try {
    const parsed = await request.json();
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      throw new Error("bad");
    }
    body = parsed as Record<string, unknown>;
  } catch {
    return noStoreJson({ error: "Invalid confirmation request.", code: "INVALID_BODY" }, 400);
  }

  const allowedKeys = [
    "action_type",
    "expected_action_version",
    "expected_action_fingerprint",
    "expected_state_version",
    "canonical_payload",
    "idempotency_key",
  ];
  const outbound: Record<string, unknown> = {};
  for (const key of allowedKeys) {
    if (key in body) {
      outbound[key] = body[key];
    }
  }

  try {
    const upstream = await fetchFn(`${getBackendBaseUrl()}/api/customer/confirm`, {
      method: "POST",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        "X-Customer-Token": token,
      },
      body: JSON.stringify(outbound),
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(DEFAULT_TIMEOUT_MS),
    });
    if (upstream.status === 401 || upstream.status === 403) {
      return rejectUnauthorized();
    }
    if (upstream.status === 429) {
      return noStoreJson(
        { error: "Too many confirmation attempts. Please wait a moment.", code: "RATE_LIMITED" },
        429,
      );
    }
    if (upstream.status === 409) {
      return noStoreJson(
        { error: "This confirmation has expired or changed. Please refresh and review.", code: "CONFIRM_CONFLICT" },
        409,
      );
    }
    if (!upstream.ok) {
      return noStoreJson(
        { error: "Unable to confirm your request right now.", code: "CONFIRM_UNAVAILABLE" },
        503,
      );
    }
    return noStoreJson(await upstream.json(), 200);
  } catch {
    return noStoreJson(
      { error: "Confirmation service is temporarily unavailable.", code: "UPSTREAM_UNREACHABLE" },
      502,
    );
  }
}

/**
 * Shared server-side Next.js BFF proxy for authenticated Ops/Admin endpoints.
 *
 * Security invariants:
 * - Independently enforces `requireOperatorSessionForRoute()` on every request.
 * - Enforces `validateSameOriginPostRequest()` on every state-changing POST.
 * - Injects server-only `X-Ops-API-Key` and `X-TMS-API-Key` (never browser-visible).
 * - Never returns raw secrets, backend URLs, or stack traces to clients.
 */

import { NextResponse } from "next/server";
import {
  readOperatorTokenFromRequest,
  requireOperatorSessionForRoute,
  validateSameOriginPostRequest,
} from "@/lib/auth-server";
import {
  type BackendFetchFn,
  buildNoStoreJsonResponse,
  getBackendServerConfig,
} from "@/lib/backend-proxy";
import { UUID_PATTERN } from "@/features/ndr/types";

const DEFAULT_TIMEOUT_MS = 12_000;

function friendlyErrorMessage(status: number): string {
  if (status === 401) return "Your session has expired. Please sign in again.";
  if (status === 403) return "You do not have permission to perform this action.";
  if (status === 404) return "The requested item could not be found.";
  if (status === 409) return "This action conflicts with the current record state. Please refresh.";
  if (status === 422) return "The request could not be processed with the submitted details.";
  if (status === 429) return "Too many requests right now. Please wait a moment and try again.";
  if (status === 503) return "This service is temporarily unavailable.";
  return "Unable to complete this request right now.";
}

export async function proxyOpsRequest(
  request: Request,
  backendPath: string,
  options: {
    method: "GET" | "POST";
    body?: unknown;
    allowQueryKeys?: readonly string[];
    fetchFn?: BackendFetchFn;
  },
): Promise<NextResponse> {
  if (options.method === "POST") {
    const originErr = validateSameOriginPostRequest(request);
    if (originErr) {
      return originErr;
    }
  }

  const auth = await requireOperatorSessionForRoute(request, options);
  if (auth instanceof NextResponse) {
    return auth;
  }

  let config;
  try {
    config = getBackendServerConfig();
  } catch {
    return buildNoStoreJsonResponse(
      { error: "Service configuration is invalid.", code: "BACKEND_CONFIG_INVALID" },
      { status: 503 },
    );
  }
  if (!config.opsApiKey) {
    return buildNoStoreJsonResponse(
      { error: "Operations service is not configured.", code: "OPS_NOT_CONFIGURED" },
      { status: 503 },
    );
  }

  const targetUrl = new URL(`${config.baseUrl}${backendPath}`);
  if (options.allowQueryKeys && options.allowQueryKeys.length > 0) {
    const src = new URL(request.url);
    for (const key of options.allowQueryKeys) {
      const value = src.searchParams.get(key);
      if (value !== null && value.trim() !== "") {
        targetUrl.searchParams.set(key, value.trim());
      }
    }
  }

  const headers: Record<string, string> = {
    Accept: "application/json",
    "X-Ops-API-Key": config.opsApiKey,
  };
  if (config.tmsApiKey) {
    headers["X-TMS-API-Key"] = config.tmsApiKey;
  }
  const init: RequestInit = {
    method: options.method,
    headers,
    cache: "no-store",
    redirect: "error",
    signal: AbortSignal.timeout(DEFAULT_TIMEOUT_MS),
  };
  if (options.method === "POST" && options.body !== undefined) {
    headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(options.body);
  }

  const fetchFn = options.fetchFn ?? fetch;
  try {
    const upstream = await fetchFn(targetUrl.toString(), init);
    if (!upstream.ok) {
      let detailMsg = friendlyErrorMessage(upstream.status);
      try {
        const errBody = (await upstream.json()) as { detail?: unknown };
        if (typeof errBody.detail === "string" && errBody.detail.length < 180) {
          if (upstream.status === 409 || upstream.status === 422 || upstream.status === 404) {
            detailMsg = errBody.detail;
          }
        }
      } catch {
        // Keep safe generic message
      }
      const retryAfter = upstream.headers.get("retry-after");
      return buildNoStoreJsonResponse(
        { error: detailMsg, code: `UPSTREAM_${upstream.status}` },
        {
          status: upstream.status >= 500 ? 502 : upstream.status,
          headers: retryAfter ? { "Retry-After": retryAfter } : undefined,
        },
      );
    }
    const data = await upstream.json();
    return buildNoStoreJsonResponse(data, { status: upstream.status });
  } catch {
    return buildNoStoreJsonResponse(
      { error: "Unable to reach the operations service right now.", code: "UPSTREAM_UNREACHABLE" },
      { status: 502 },
    );
  }
}

export async function proxyOperatorJwtPost(
  request: Request,
  backendPath: string,
  options?: { body?: unknown; fetchFn?: BackendFetchFn },
): Promise<NextResponse> {
  const originErr = validateSameOriginPostRequest(request);
  if (originErr) {
    return originErr;
  }
  const token = readOperatorTokenFromRequest(request);
  if (!token) {
    return buildNoStoreJsonResponse(
      { error: "Your session has expired. Please sign in again.", code: "UNAUTHORIZED" },
      { status: 401 },
    );
  }
  let config;
  try {
    config = getBackendServerConfig();
  } catch {
    return buildNoStoreJsonResponse(
      { error: "Service configuration is invalid.", code: "BACKEND_CONFIG_INVALID" },
      { status: 503 },
    );
  }
  const headers: Record<string, string> = {
    Accept: "application/json",
    Authorization: `Bearer ${token}`,
  };
  const init: RequestInit = {
    method: "POST",
    headers,
    cache: "no-store",
    redirect: "error",
    signal: AbortSignal.timeout(DEFAULT_TIMEOUT_MS),
  };
  if (options?.body !== undefined) {
    headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(options.body);
  }
  const fetchFn = options?.fetchFn ?? fetch;
  try {
    const upstream = await fetchFn(`${config.baseUrl}${backendPath}`, init);
    if (!upstream.ok) {
      return buildNoStoreJsonResponse(
        { error: friendlyErrorMessage(upstream.status), code: `UPSTREAM_${upstream.status}` },
        { status: upstream.status >= 500 ? 502 : upstream.status },
      );
    }
    return buildNoStoreJsonResponse(await upstream.json(), { status: upstream.status });
  } catch {
    return buildNoStoreJsonResponse(
      { error: "Unable to reach the operations service right now.", code: "UPSTREAM_UNREACHABLE" },
      { status: 502 },
    );
  }
}

export function validateUuidParam(id: string): NextResponse | null {
  if (!UUID_PATTERN.test(id)) {
    return buildNoStoreJsonResponse(
      { error: "Invalid identifier.", code: "INVALID_ID" },
      { status: 400 },
    );
  }
  return null;
}

export async function readSafeJsonBody(request: Request): Promise<Record<string, unknown>> {
  try {
    const parsed = await request.json();
    if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
      return parsed as Record<string, unknown>;
    }
    return {};
  } catch {
    return {};
  }
}

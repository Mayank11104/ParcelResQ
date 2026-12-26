import { NextResponse, type NextRequest } from "next/server";
import {
  type BackendHealthStatus,
  type ProxyErrorPayload,
  isValidDashboardSummary,
} from "@/features/dashboard/types";
import {
  UUID_PATTERN,
  isValidNdrListResponse,
  sanitizeNdrDetailForBrowser,
} from "@/features/ndr/types";

const DEFAULT_BACKEND_URL = "http://127.0.0.1:8000";
const DEFAULT_TIMEOUT_MS = 10_000;
const HEALTH_TIMEOUT_MS = 5_000;

export interface BackendServerConfig {
  baseUrl: string;
  opsApiKey: string | null;
  tmsApiKey: string | null;
}

export type BackendFetchFn = typeof fetch;

/**
 * Resolve server-only FastAPI backend settings.
 * Never read or fall back to NEXT_PUBLIC_* variables for credentials.
 */
export function getBackendServerConfig(): BackendServerConfig {
  const rawUrl = (
    process.env.PARCELRESQ_BACKEND_URL ||
    process.env.BACKEND_API_URL ||
    DEFAULT_BACKEND_URL
  ).trim();

  let parsedUrl: URL;
  try {
    parsedUrl = new URL(rawUrl);
  } catch {
    throw new Error("PARCELRESQ_BACKEND_URL must be a valid http(s) URL.");
  }

  if (parsedUrl.protocol !== "http:" && parsedUrl.protocol !== "https:") {
    throw new Error("PARCELRESQ_BACKEND_URL must use http or https protocol.");
  }

  const normalizedUrl = parsedUrl.toString().replace(/\/+$/, "");
  const opsApiKey = process.env.OPS_API_KEY?.trim() || null;
  const tmsApiKey = process.env.DELLIVERY_TMS_API_KEY?.trim() || null;

  return {
    baseUrl: normalizedUrl,
    opsApiKey,
    tmsApiKey,
  };
}

export function buildNoStoreJsonResponse<T>(
  payload: T,
  init: { status: number; headers?: Record<string, string> },
): NextResponse<T> {
  return NextResponse.json(payload, {
    status: init.status,
    headers: {
      "Cache-Control": "no-store, max-age=0",
      ...init.headers,
    },
  });
}

export function parseRetryAfterSeconds(
  retryAfter: string | null | undefined,
  nowMs = Date.now(),
): number | undefined {
  if (!retryAfter) {
    return undefined;
  }
  const trimmed = retryAfter.trim();
  if (/^\d+$/.test(trimmed)) {
    const seconds = Number.parseInt(trimmed, 10);
    return Number.isFinite(seconds) && seconds >= 0 ? seconds : undefined;
  }
  const targetMs = Date.parse(trimmed);
  if (!Number.isNaN(targetMs)) {
    return Math.max(0, Math.ceil((targetMs - nowMs) / 1000));
  }
  return undefined;
}

export async function fetchFromBackend(
  path: string,
  options: {
    requireOpsAuth: boolean;
    timeoutMs?: number;
    fetchFn?: BackendFetchFn;
  },
): Promise<Response | NextResponse<ProxyErrorPayload>> {
  let config: BackendServerConfig;
  try {
    config = getBackendServerConfig();
  } catch (error) {
    const message =
      error instanceof Error
        ? "Service configuration is invalid. Please contact your system administrator."
        : "Service configuration is invalid. Please contact your system administrator.";
    return buildNoStoreJsonResponse<ProxyErrorPayload>(
      {
        error: message,
        code: "BACKEND_CONFIG_INVALID",
        statusCode: 503,
      },
      { status: 503 },
    );
  }

  if (options.requireOpsAuth && !config.opsApiKey) {
    return buildNoStoreJsonResponse<ProxyErrorPayload>(
      {
        error:
          "We couldn't load your operational data. Please contact your system administrator.",
        code: "OPS_CONFIG_MISSING",
        statusCode: 503,
      },
      { status: 503 },
    );
  }

  const headers = new Headers({
    Accept: "application/json",
  });
  if (options.requireOpsAuth && config.opsApiKey) {
    headers.set("X-Ops-API-Key", config.opsApiKey);
  }
  if (options.requireOpsAuth && config.tmsApiKey) {
    headers.set("X-TMS-API-Key", config.tmsApiKey);
  }

  const fetchImpl = options.fetchFn ?? fetch;

  try {
    return await fetchImpl(`${config.baseUrl}${path}`, {
      method: "GET",
      headers,
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(options.timeoutMs ?? DEFAULT_TIMEOUT_MS),
    });
  } catch (error) {
    const isTimeout =
      error instanceof Error &&
      (error.name === "TimeoutError" || error.name === "AbortError");
    return buildNoStoreJsonResponse<ProxyErrorPayload>(
      {
        error: isTimeout
          ? "Operational data took too long to load. Please try again."
          : "Operational data is temporarily unavailable. Please try again.",
        code: isTimeout ? "BACKEND_TIMEOUT" : "BACKEND_UNREACHABLE",
        statusCode: isTimeout ? 504 : 502,
      },
      { status: isTimeout ? 504 : 502 },
    );
  }
}

export function mapUpstreamErrorResponse(
  status: number,
  retryAfter?: string | null,
): NextResponse<ProxyErrorPayload> {
  if (status === 401) {
    return buildNoStoreJsonResponse<ProxyErrorPayload>(
      {
        error:
          "We couldn't load your operational data. Please contact your system administrator.",
        code: "BACKEND_UNAUTHORIZED",
        statusCode: 401,
      },
      { status: 401 },
    );
  }

  if (status === 403) {
    return buildNoStoreJsonResponse<ProxyErrorPayload>(
      {
        error:
          "We couldn't load your operational data. Please contact your system administrator.",
        code: "BACKEND_FORBIDDEN",
        statusCode: 403,
      },
      { status: 403 },
    );
  }

  if (status === 404) {
    return buildNoStoreJsonResponse<ProxyErrorPayload>(
      {
        error: "This delivery case could not be found.",
        code: "BACKEND_NOT_FOUND",
        statusCode: 404,
      },
      { status: 404 },
    );
  }

  if (status === 422) {
    return buildNoStoreJsonResponse<ProxyErrorPayload>(
      {
        error: "Please check the selected filters or case details and try again.",
        code: "VALIDATION_ERROR",
        statusCode: 422,
      },
      { status: 422 },
    );
  }

  if (status === 429) {
    const retryAfterSeconds = parseRetryAfterSeconds(retryAfter);
    const extraHeaders: Record<string, string> = {};
    if (retryAfterSeconds !== undefined) {
      extraHeaders["Retry-After"] = String(retryAfterSeconds);
    }
    return buildNoStoreJsonResponse<ProxyErrorPayload>(
      {
        error: "Too many requests. Please wait a moment before refreshing.",
        code: "BACKEND_RATE_LIMITED",
        statusCode: 429,
        ...(retryAfterSeconds !== undefined ? { retryAfterSeconds } : {}),
      },
      { status: 429, headers: extraHeaders },
    );
  }

  if (status === 503) {
    return buildNoStoreJsonResponse<ProxyErrorPayload>(
      {
        error: "Operational data is temporarily unavailable. Please try again.",
        code: "BACKEND_SERVICE_UNAVAILABLE",
        statusCode: 503,
      },
      { status: 503 },
    );
  }

  if (status >= 500) {
    const mappedStatus = status >= 500 && status <= 599 ? status : 502;
    return buildNoStoreJsonResponse<ProxyErrorPayload>(
      {
        error: "Operational data is temporarily unavailable. Please try again.",
        code: "BACKEND_SERVER_ERROR",
        statusCode: mappedStatus,
      },
      { status: mappedStatus },
    );
  }

  return buildNoStoreJsonResponse<ProxyErrorPayload>(
    {
      error: "Operational data is temporarily unavailable. Please try again.",
      code: "BACKEND_UPSTREAM_ERROR",
      statusCode: status,
    },
    { status },
  );
}

async function forwardAuthenticatedJsonGet<T>(options: {
  path: string;
  resourceLabel: string;
  validateAndTransform: (data: unknown) => T | null;
  fetchFn?: BackendFetchFn;
}): Promise<NextResponse> {
  const result = await fetchFromBackend(options.path, {
    requireOpsAuth: true,
    fetchFn: options.fetchFn,
  });

  if (result instanceof NextResponse) {
    return result;
  }

  if (!result.ok) {
    return mapUpstreamErrorResponse(
      result.status,
      result.headers.get("retry-after"),
    );
  }

  let data: unknown;
  try {
    data = await result.json();
  } catch {
    return buildNoStoreJsonResponse<ProxyErrorPayload>(
      {
        error: "Operational data is temporarily unavailable. Please try again.",
        code: "INVALID_UPSTREAM_PAYLOAD",
        statusCode: 502,
      },
      { status: 502 },
    );
  }

  const transformed = options.validateAndTransform(data);
  if (transformed === null) {
    return buildNoStoreJsonResponse<ProxyErrorPayload>(
      {
        error: `Unable to load complete ${options.resourceLabel}. Please try again.`,
        code: "INVALID_UPSTREAM_SCHEMA",
        statusCode: 502,
      },
      { status: 502 },
    );
  }

  return buildNoStoreJsonResponse(transformed, { status: 200 });
}

export async function handleDashboardSummaryProxy(
  request: NextRequest | Request,
  options: { fetchFn?: BackendFetchFn } = {},
): Promise<NextResponse> {
  const url =
    "nextUrl" in request && request.nextUrl
      ? request.nextUrl
      : new URL(request.url);

  const rawLimit = url.searchParams.get("recent_limit");
  let recentLimit = 8;
  if (rawLimit !== null) {
    if (!/^\d+$/.test(rawLimit.trim())) {
      return buildNoStoreJsonResponse<ProxyErrorPayload>(
        {
          error:
            "Invalid recent_limit parameter; expected an integer between 1 and 20.",
          code: "INVALID_QUERY_PARAM",
          statusCode: 400,
        },
        { status: 400 },
      );
    }
    const parsed = Number.parseInt(rawLimit.trim(), 10);
    recentLimit = Math.min(20, Math.max(1, parsed));
  }

  return forwardAuthenticatedJsonGet({
    path: `/api/dashboard/summary?recent_limit=${recentLimit}`,
    resourceLabel: "dashboard summary",
    validateAndTransform: (data) =>
      isValidDashboardSummary(data) ? data : null,
    fetchFn: options.fetchFn,
  });
}

function parseBoundedPositiveInt(
  rawValue: string | null,
  fieldName: string,
  defaultValue: number,
  minValue: number,
  maxValue: number,
): number | NextResponse<ProxyErrorPayload> {
  if (rawValue === null) {
    return defaultValue;
  }
  const trimmed = rawValue.trim();
  if (!/^\d+$/.test(trimmed)) {
    return buildNoStoreJsonResponse<ProxyErrorPayload>(
      {
        error: `Invalid ${fieldName} parameter; expected an integer between ${minValue} and ${maxValue}.`,
        code: "INVALID_QUERY_PARAM",
        statusCode: 400,
      },
      { status: 400 },
    );
  }
  const parsed = Number.parseInt(trimmed, 10);
  if (parsed < minValue || parsed > maxValue) {
    return buildNoStoreJsonResponse<ProxyErrorPayload>(
      {
        error: `${fieldName} must be between ${minValue} and ${maxValue}.`,
        code: "INVALID_QUERY_PARAM",
        statusCode: 400,
      },
      { status: 400 },
    );
  }
  return parsed;
}

export async function handleNdrListProxy(
  request: NextRequest | Request,
  options: { fetchFn?: BackendFetchFn } = {},
): Promise<NextResponse> {
  const url =
    "nextUrl" in request && request.nextUrl
      ? request.nextUrl
      : new URL(request.url);

  const page = parseBoundedPositiveInt(
    url.searchParams.get("page"),
    "page",
    1,
    1,
    10_000,
  );
  if (page instanceof NextResponse) {
    return page;
  }

  const perPage = parseBoundedPositiveInt(
    url.searchParams.get("per_page"),
    "per_page",
    20,
    1,
    100,
  );
  if (perPage instanceof NextResponse) {
    return perPage;
  }

  const query = new URLSearchParams({
    page: String(page),
    per_page: String(perPage),
  });

  const optionalFilters: Array<[string, string | null]> = [
    ["status", url.searchParams.get("status")],
    ["reason_code", url.searchParams.get("reason_code")],
    ["language", url.searchParams.get("language")],
    ["awb", url.searchParams.get("awb")],
    ["eligibility", url.searchParams.get("eligibility")],
    ["recovery_status", url.searchParams.get("recovery_status")],
    ["date_from", url.searchParams.get("date_from")],
    ["date_to", url.searchParams.get("date_to")],
  ];

  for (const [key, raw] of optionalFilters) {
    const trimmed = raw?.trim();
    if (trimmed) {
      if (trimmed.length > 64) {
        return buildNoStoreJsonResponse<ProxyErrorPayload>(
          {
            error: `${key} filter exceeds maximum allowed length (64 characters).`,
            code: "INVALID_QUERY_PARAM",
            statusCode: 400,
          },
          { status: 400 },
        );
      }
      query.set(key, trimmed);
    }
  }

  return forwardAuthenticatedJsonGet({
    path: `/api/ndr?${query.toString()}`,
    resourceLabel: "NDR list",
    validateAndTransform: (data) =>
      isValidNdrListResponse(data) ? data : null,
    fetchFn: options.fetchFn,
  });
}

export async function handleNdrDetailProxy(
  caseId: string,
  options: { fetchFn?: BackendFetchFn } = {},
): Promise<NextResponse> {
  const trimmedId = caseId.trim();
  if (!UUID_PATTERN.test(trimmedId)) {
    return buildNoStoreJsonResponse<ProxyErrorPayload>(
      {
        error: "Invalid delivery case selection.",
        code: "INVALID_CASE_ID",
        statusCode: 400,
      },
      { status: 400 },
    );
  }

  return forwardAuthenticatedJsonGet({
    path: `/api/ndr/${encodeURIComponent(trimmedId)}`,
    resourceLabel: "delivery case details",
    validateAndTransform: sanitizeNdrDetailForBrowser,
    fetchFn: options.fetchFn,
  });
}

export async function handleBackendHealthProxy(
  options: { fetchFn?: BackendFetchFn } = {},
): Promise<NextResponse<BackendHealthStatus>> {
  const checkedAt = new Date().toISOString();

  const result = await fetchFromBackend("/api/health", {
    requireOpsAuth: false,
    timeoutMs: HEALTH_TIMEOUT_MS,
    fetchFn: options.fetchFn,
  });

  if (result instanceof NextResponse) {
    return buildNoStoreJsonResponse<BackendHealthStatus>(
      {
        ok: false,
        status: "unavailable",
        backendReachable: false,
        checkedAt,
        detail: "ParcelResQ core services could not be reached.",
      },
      { status: 503 },
    );
  }

  if (!result.ok) {
    return buildNoStoreJsonResponse<BackendHealthStatus>(
      {
        ok: false,
        status: "degraded",
        backendReachable: true,
        checkedAt,
        detail: "ParcelResQ core services reported a temporary delay.",
      },
      { status: 503 },
    );
  }

  let body: unknown = null;
  try {
    body = await result.json();
  } catch {
    body = null;
  }

  const upstreamStatus =
    typeof body === "object" &&
    body !== null &&
    "status" in body &&
    typeof (body as { status: unknown }).status === "string"
      ? (body as { status: string }).status
      : null;

  const isResponding = upstreamStatus === "ok";
  return buildNoStoreJsonResponse<BackendHealthStatus>(
    {
      ok: isResponding,
      status: isResponding ? "ok" : "degraded",
      backendReachable: true,
      checkedAt,
      detail: isResponding
        ? "ParcelResQ services are responding. Delivery updates may occasionally be delayed."
        : "ParcelResQ services reported a partial delay.",
    },
    { status: isResponding ? 200 : 503 },
  );
}

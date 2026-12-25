import {
  type BackendHealthStatus,
  type DashboardSummary,
  isValidDashboardSummary,
} from "@/features/dashboard/types";

const CLIENT_REQUEST_TIMEOUT_MS = 12_000;

export interface ApiErrorBannerState {
  title: string;
  message: string;
  code: string;
  retryAfterSeconds?: number;
}

export class DashboardApiError extends Error {
  readonly code: string;
  readonly statusCode: number;
  readonly retryAfterSeconds?: number;

  constructor(
    message: string,
    code: string,
    statusCode: number,
    retryAfterSeconds?: number,
  ) {
    super(message);
    this.name = "DashboardApiError";
    this.code = code;
    this.statusCode = statusCode;
    this.retryAfterSeconds = retryAfterSeconds;
  }
}

export function describeApiError(
  reason: unknown,
  defaultTitle = "Operational data unavailable",
): ApiErrorBannerState {
  if (reason instanceof DashboardApiError) {
    switch (reason.code) {
      case "BACKEND_UNAUTHORIZED":
      case "BACKEND_FORBIDDEN":
      case "OPS_CONFIG_MISSING":
      case "BACKEND_CONFIG_INVALID":
        return {
          title: "Unable to access operational data",
          message:
            "We couldn't load your operational data. Please contact your system administrator.",
          code: reason.code,
        };
      case "BACKEND_NOT_FOUND":
        return {
          title: "Delivery case not found",
          message:
            "This delivery case could not be found or is no longer available in your workspace.",
          code: reason.code,
        };
      case "INVALID_CASE_ID":
      case "INVALID_QUERY_PARAM":
      case "VALIDATION_ERROR":
        return {
          title: "Invalid selection",
          message:
            "Please check the search details or filters and try again.",
          code: reason.code,
        };
      case "BACKEND_RATE_LIMITED":
        return {
          title: "Too many requests",
          message: "Please wait a moment before refreshing.",
          code: reason.code,
          retryAfterSeconds: reason.retryAfterSeconds,
        };
      case "REQUEST_TIMEOUT":
      case "BACKEND_TIMEOUT":
        return {
          title: "Request timed out",
          message:
            "Operational data took too long to load. Please try again.",
          code: reason.code,
        };
      default:
        return {
          title: defaultTitle,
          message: "Operational data is temporarily unavailable. Please try again.",
          code: reason.code,
        };
    }
  }

  return {
    title: defaultTitle,
    message: "Operational data is temporarily unavailable. Please try again.",
    code: "UNKNOWN_ERROR",
  };
}

function parseErrorPayload(
  payload: unknown,
  fallbackStatus: number,
  retryAfterHeader?: string | null,
): DashboardApiError {
  const headerSeconds =
    retryAfterHeader && /^\d+$/.test(retryAfterHeader.trim())
      ? Number.parseInt(retryAfterHeader.trim(), 10)
      : undefined;

  if (
    typeof payload === "object" &&
    payload !== null &&
    "error" in payload &&
    typeof (payload as { error: unknown }).error === "string"
  ) {
    const record = payload as {
      error: string;
      code?: unknown;
      statusCode?: unknown;
      retryAfterSeconds?: unknown;
    };
    const retryAfterSeconds =
      typeof record.retryAfterSeconds === "number" &&
      Number.isFinite(record.retryAfterSeconds)
        ? record.retryAfterSeconds
        : headerSeconds;

    return new DashboardApiError(
      record.error,
      typeof record.code === "string" ? record.code : "API_ERROR",
      typeof record.statusCode === "number" ? record.statusCode : fallbackStatus,
      retryAfterSeconds,
    );
  }

  if (fallbackStatus === 401) {
    return new DashboardApiError(
      "We couldn't load your operational data. Please contact your system administrator.",
      "BACKEND_UNAUTHORIZED",
      401,
    );
  }
  if (fallbackStatus === 403) {
    return new DashboardApiError(
      "We couldn't load your operational data. Please contact your system administrator.",
      "BACKEND_FORBIDDEN",
      403,
    );
  }
  if (fallbackStatus === 404) {
    return new DashboardApiError(
      "This delivery case could not be found.",
      "BACKEND_NOT_FOUND",
      404,
    );
  }
  if (fallbackStatus === 429) {
    return new DashboardApiError(
      "Too many requests. Please wait a moment before refreshing.",
      "BACKEND_RATE_LIMITED",
      429,
      headerSeconds,
    );
  }
  if (fallbackStatus >= 500) {
    return new DashboardApiError(
      "Operational data is temporarily unavailable. Please try again.",
      "BACKEND_SERVER_ERROR",
      fallbackStatus,
    );
  }

  return new DashboardApiError(
    "Operational data is temporarily unavailable. Please try again.",
    "API_ERROR",
    fallbackStatus,
  );
}

function createCombinedSignal(
  timeoutMs: number,
  externalSignal?: AbortSignal,
): { signal: AbortSignal; cleanup: () => void; wasTimeout: () => boolean } {
  const controller = new AbortController();
  let timedOut = false;

  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort(new DOMException("Request timed out", "TimeoutError"));
  }, timeoutMs);

  const onExternalAbort = () => {
    controller.abort(externalSignal?.reason);
  };

  if (externalSignal) {
    if (externalSignal.aborted) {
      clearTimeout(timer);
      controller.abort(externalSignal.reason);
    } else {
      externalSignal.addEventListener("abort", onExternalAbort, { once: true });
    }
  }

  return {
    signal: controller.signal,
    wasTimeout: () => timedOut,
    cleanup: () => {
      clearTimeout(timer);
      externalSignal?.removeEventListener("abort", onExternalAbort);
    },
  };
}

export async function requestJsonWithTimeout<T>(options: {
  url: string;
  resourceName: string;
  validate: (payload: unknown) => payload is T;
  externalSignal?: AbortSignal;
}): Promise<T> {
  const { signal, cleanup, wasTimeout } = createCombinedSignal(
    CLIENT_REQUEST_TIMEOUT_MS,
    options.externalSignal,
  );

  let response: Response;
  try {
    response = await fetch(options.url, {
      method: "GET",
      cache: "no-store",
      signal,
    });
  } catch (error) {
    if (options.externalSignal?.aborted) {
      throw error;
    }
    if (wasTimeout()) {
      throw new DashboardApiError(
        "The service took too long to respond. Please try again.",
        "REQUEST_TIMEOUT",
        504,
      );
    }
    throw new DashboardApiError(
      "Operational data is temporarily unavailable. Please try again.",
      "NETWORK_ERROR",
      502,
    );
  } finally {
    cleanup();
  }

  let payload: unknown = null;
  try {
    payload = await response.json();
  } catch {
    if (!response.ok) {
      throw parseErrorPayload(
        null,
        response.status,
        response.headers.get("retry-after"),
      );
    }
    throw new DashboardApiError(
      `Unable to read ${options.resourceName}. Please try again.`,
      "INVALID_PAYLOAD",
      502,
    );
  }

  if (!response.ok) {
    throw parseErrorPayload(
      payload,
      response.status,
      response.headers.get("retry-after"),
    );
  }

  if (!options.validate(payload)) {
    throw new DashboardApiError(
      `Unable to display ${options.resourceName} cleanly. Please try again.`,
      "INVALID_PAYLOAD",
      502,
    );
  }

  return payload;
}

export async function fetchDashboardSummary(
  recentLimit = 8,
  externalSignal?: AbortSignal,
): Promise<DashboardSummary> {
  return requestJsonWithTimeout({
    url: `/api/dashboard/summary?recent_limit=${encodeURIComponent(String(recentLimit))}`,
    resourceName: "dashboard summary",
    validate: isValidDashboardSummary,
    externalSignal,
  });
}

export async function fetchBackendHealth(
  externalSignal?: AbortSignal,
): Promise<BackendHealthStatus> {
  let response: Response;
  try {
    response = await fetch("/api/health", {
      method: "GET",
      cache: "no-store",
      signal: externalSignal,
    });
  } catch (error) {
    if (
      error instanceof Error &&
      error.name === "AbortError" &&
      externalSignal?.aborted
    ) {
      throw error;
    }
    return {
      ok: false,
      status: "unavailable",
      backendReachable: false,
      checkedAt: new Date().toISOString(),
      detail: "ParcelResQ services are currently unreachable.",
    };
  }

  let payload: Partial<BackendHealthStatus> | null = null;
  try {
    payload = (await response.json()) as Partial<BackendHealthStatus>;
  } catch {
    payload = null;
  }

  if (
    payload &&
    typeof payload.ok === "boolean" &&
    typeof payload.status === "string" &&
    typeof payload.detail === "string"
  ) {
    return {
      ok: payload.ok,
      status:
        payload.status === "ok" || payload.status === "degraded"
          ? payload.status
          : "unavailable",
      backendReachable: Boolean(payload.backendReachable),
      checkedAt:
        typeof payload.checkedAt === "string"
          ? payload.checkedAt
          : new Date().toISOString(),
      detail: payload.detail,
    };
  }

  return {
    ok: false,
    status: "degraded",
    backendReachable: response.status !== 502 && response.status !== 504,
    checkedAt: new Date().toISOString(),
    detail: "ParcelResQ services reported a partial delay.",
  };
}

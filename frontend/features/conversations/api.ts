import { UUID_PATTERN } from "@/features/ndr/types";
import { buildConversationBackendQueryString } from "./filters";
import {
  type ConversationDetail,
  type ConversationFilterState,
  type ConversationInternalNote,
  type ConversationListResponse,
  type ConversationMessageListResponse,
  type ConversationNoteListResponse,
  type ConversationSummary,
  type CreateConversationPayload,
  type CreateConversationResponse,
  type CreateInternalNotePayload,
  type CreateOperatorMessagePayload,
  type OperatorMessageResponse,
  isValidConversationDetail,
  isValidConversationListResponse,
  isValidConversationMessageListResponse,
  isValidConversationNote,
  isValidConversationNoteListResponse,
  isValidConversationSummary,
  isValidCreateConversationResponse,
  isValidOperatorMessageResponse,
} from "./types";

const CLIENT_CONVERSATIONS_TIMEOUT_MS = 12_000;

export type ConversationErrorCategory =
  | "unauthorized"
  | "forbidden"
  | "not_found"
  | "conflict"
  | "validation"
  | "unavailable"
  | "timeout"
  | "invalid_response"
  | "unknown";

export interface ConversationErrorBannerState {
  title: string;
  message: string;
  category: ConversationErrorCategory;
  requiresSignIn: boolean;
}

export class ConversationApiError extends Error {
  readonly category: ConversationErrorCategory;
  readonly statusCode: number;
  readonly code: string;

  constructor(
    message: string,
    category: ConversationErrorCategory,
    statusCode: number,
    code: string,
  ) {
    super(message);
    this.name = "ConversationApiError";
    this.category = category;
    this.statusCode = statusCode;
    this.code = code;
  }
}

export function describeConversationError(
  reason: unknown,
  defaultTitle = "Conversation data unavailable",
): ConversationErrorBannerState {
  if (reason instanceof ConversationApiError) {
    switch (reason.category) {
      case "unauthorized":
        return {
          title: "Session expired",
          message:
            reason.message ||
            "Your operator session has expired. Please sign in again.",
          category: reason.category,
          requiresSignIn: true,
        };
      case "forbidden":
        return {
          title: "Access restricted",
          message:
            reason.message ||
            "You do not have permission to access this conversation.",
          category: reason.category,
          requiresSignIn: false,
        };
      case "not_found":
        return {
          title: "Conversation not found",
          message:
            reason.message ||
            "This conversation or delivery case could not be found.",
          category: reason.category,
          requiresSignIn: false,
        };
      case "conflict":
        return {
          title: "Action conflict",
          message:
            reason.message ||
            "This message or conversation action conflicts with a previous request.",
          category: reason.category,
          requiresSignIn: false,
        };
      case "validation":
        return {
          title: "Unable to complete action",
          message:
            reason.message ||
            "Please check your entry or refresh the conversation state.",
          category: reason.category,
          requiresSignIn: false,
        };
      case "timeout":
        return {
          title: "Request timed out",
          message:
            reason.message ||
            "Conversation service took too long to respond. Please try again.",
          category: reason.category,
          requiresSignIn: false,
        };
      case "unavailable":
      case "invalid_response":
        return {
          title: defaultTitle,
          message:
            reason.message ||
            "Conversation service is temporarily unavailable. Please try again.",
          category: reason.category,
          requiresSignIn: false,
        };
      default:
        break;
    }
  }

  return {
    title: defaultTitle,
    message: "Conversation data is temporarily unavailable. Please try again.",
    category: "unknown",
    requiresSignIn: false,
  };
}

function mapStatusToCategory(
  statusCode: number,
  code?: string,
): ConversationErrorCategory {
  if (statusCode === 401 || code === "OPERATOR_UNAUTHORIZED") {
    return "unauthorized";
  }
  if (statusCode === 403) {
    return "forbidden";
  }
  if (statusCode === 404) {
    return "not_found";
  }
  if (statusCode === 409) {
    return "conflict";
  }
  if (statusCode === 400 || statusCode === 422) {
    return "validation";
  }
  if (statusCode === 504 || code === "REQUEST_TIMEOUT" || code === "BACKEND_TIMEOUT") {
    return "timeout";
  }
  if (
    code === "INVALID_UPSTREAM_PAYLOAD" ||
    code === "INVALID_UPSTREAM_SCHEMA" ||
    code === "INVALID_PAYLOAD"
  ) {
    return "invalid_response";
  }
  if (statusCode === 502 || statusCode === 503) {
    return "unavailable";
  }
  return "unknown";
}

function fallbackErrorMessage(category: ConversationErrorCategory): string {
  switch (category) {
    case "unauthorized":
      return "Your operator session has expired or is missing. Please sign in again.";
    case "forbidden":
      return "You do not have permission to perform this action.";
    case "not_found":
      return "This conversation or delivery case could not be found.";
    case "conflict":
      return "This action conflicts with an existing conversation update. Please refresh.";
    case "validation":
      return "The request could not be completed. Please review your details and try again.";
    case "timeout":
      return "Conversation service took too long to respond. Please try again.";
    case "unavailable":
    case "invalid_response":
    default:
      return "Conversation service is temporarily unavailable. Please try again.";
  }
}

function parseApiErrorResponse(
  payload: unknown,
  fallbackStatus: number,
): ConversationApiError {
  if (
    typeof payload === "object" &&
    payload !== null &&
    "error" in payload &&
    typeof (payload as { error: unknown }).error === "string"
  ) {
    const rec = payload as {
      error: string;
      code?: unknown;
      statusCode?: unknown;
    };
    const statusCode =
      typeof rec.statusCode === "number" ? rec.statusCode : fallbackStatus;
    const code = typeof rec.code === "string" ? rec.code : "API_ERROR";
    const category = mapStatusToCategory(statusCode, code);
    return new ConversationApiError(
      rec.error.trim() || fallbackErrorMessage(category),
      category,
      statusCode,
      code,
    );
  }

  const category = mapStatusToCategory(fallbackStatus);
  return new ConversationApiError(
    fallbackErrorMessage(category),
    category,
    fallbackStatus,
    "API_ERROR",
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

function assertValidConversationUuid(conversationId: string): string {
  const trimmed = conversationId.trim();
  if (!UUID_PATTERN.test(trimmed)) {
    throw new ConversationApiError(
      "Invalid conversation selection.",
      "validation",
      400,
      "INVALID_CONVERSATION_ID",
    );
  }
  return trimmed;
}

function clampPaginationParams(
  pagination?: { limit?: number; offset?: number },
): { limit: number; offset: number } {
  const rawLimit = pagination?.limit ?? 100;
  const rawOffset = pagination?.offset ?? 0;
  const limit =
    Number.isInteger(rawLimit) && rawLimit >= 1 && rawLimit <= 200
      ? rawLimit
      : 100;
  const offset =
    Number.isInteger(rawOffset) && rawOffset >= 0 ? rawOffset : 0;
  return { limit, offset };
}

async function requestConversationBff<T>(options: {
  path: string;
  method: "GET" | "POST";
  resourceName: string;
  validate: (payload: unknown) => payload is T;
  body?: unknown;
  idempotencyKey?: string;
  externalSignal?: AbortSignal;
  timeoutMs?: number;
}): Promise<T> {
  const { signal, cleanup, wasTimeout } = createCombinedSignal(
    options.timeoutMs ?? CLIENT_CONVERSATIONS_TIMEOUT_MS,
    options.externalSignal,
  );

  const headers = new Headers({
    Accept: "application/json",
  });
  if (options.method === "POST" && options.body !== undefined) {
    headers.set("Content-Type", "application/json");
  }
  if (options.idempotencyKey && options.idempotencyKey.trim()) {
    headers.set("Idempotency-Key", options.idempotencyKey.trim());
  }

  let response: Response;
  try {
    response = await fetch(options.path, {
      method: options.method,
      headers,
      credentials: "same-origin",
      cache: "no-store",
      ...(options.method === "POST" && options.body !== undefined
        ? { body: JSON.stringify(options.body) }
        : {}),
      signal,
    });
  } catch (error) {
    if (options.externalSignal?.aborted && !wasTimeout()) {
      throw error;
    }
    if (wasTimeout()) {
      throw new ConversationApiError(
        "Conversation service took too long to respond. Please try again.",
        "timeout",
        504,
        "REQUEST_TIMEOUT",
      );
    }
    throw new ConversationApiError(
      "Conversation service is temporarily unavailable. Please try again.",
      "unavailable",
      502,
      "NETWORK_ERROR",
    );
  } finally {
    cleanup();
  }

  let payload: unknown;
  try {
    payload = await response.json();
  } catch {
    if (!response.ok) {
      throw parseApiErrorResponse(null, response.status);
    }
    throw new ConversationApiError(
      `Unable to read ${options.resourceName}. Please try again.`,
      "invalid_response",
      502,
      "INVALID_PAYLOAD",
    );
  }

  if (!response.ok) {
    throw parseApiErrorResponse(payload, response.status);
  }

  if (!options.validate(payload)) {
    throw new ConversationApiError(
      `Unable to display ${options.resourceName} cleanly. Please try again.`,
      "invalid_response",
      502,
      "INVALID_PAYLOAD",
    );
  }

  return payload;
}

export interface RequestOptions {
  signal?: AbortSignal;
  timeoutMs?: number;
}

export interface SendMessageOptions extends RequestOptions {
  /** Caller-owned key preserved verbatim across retries. */
  idempotencyKey?: string;
}

export async function fetchConversations(
  filters: ConversationFilterState,
  options?: RequestOptions,
): Promise<ConversationListResponse> {
  const qs = buildConversationBackendQueryString(filters);
  return requestConversationBff({
    path: `/api/conversations?${qs}`,
    method: "GET",
    resourceName: "conversations",
    validate: isValidConversationListResponse,
    externalSignal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export async function createConversation(
  payload: CreateConversationPayload,
  options?: RequestOptions,
): Promise<CreateConversationResponse> {
  return requestConversationBff({
    path: "/api/conversations",
    method: "POST",
    resourceName: "conversation",
    body: payload,
    validate: isValidCreateConversationResponse,
    externalSignal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export async function fetchConversationDetail(
  conversationId: string,
  options?: RequestOptions,
): Promise<ConversationDetail> {
  const validId = assertValidConversationUuid(conversationId);
  return requestConversationBff({
    path: `/api/conversations/${encodeURIComponent(validId)}`,
    method: "GET",
    resourceName: "conversation details",
    validate: isValidConversationDetail,
    externalSignal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export async function fetchConversationMessages(
  conversationId: string,
  pagination?: { limit?: number; offset?: number },
  options?: RequestOptions,
): Promise<ConversationMessageListResponse> {
  const validId = assertValidConversationUuid(conversationId);
  const { limit, offset } = clampPaginationParams(pagination);
  return requestConversationBff({
    path: `/api/conversations/${encodeURIComponent(validId)}/messages?limit=${limit}&offset=${offset}`,
    method: "GET",
    resourceName: "messages",
    validate: isValidConversationMessageListResponse,
    externalSignal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export async function sendOperatorMessage(
  conversationId: string,
  payload: CreateOperatorMessagePayload,
  options?: SendMessageOptions,
): Promise<OperatorMessageResponse> {
  const validId = assertValidConversationUuid(conversationId);
  return requestConversationBff({
    path: `/api/conversations/${encodeURIComponent(validId)}/messages`,
    method: "POST",
    resourceName: "message reply",
    body: payload,
    idempotencyKey: options?.idempotencyKey,
    validate: isValidOperatorMessageResponse,
    externalSignal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export async function fetchConversationNotes(
  conversationId: string,
  pagination?: { limit?: number; offset?: number },
  options?: RequestOptions,
): Promise<ConversationNoteListResponse> {
  const validId = assertValidConversationUuid(conversationId);
  const { limit, offset } = clampPaginationParams(pagination);
  return requestConversationBff({
    path: `/api/conversations/${encodeURIComponent(validId)}/notes?limit=${limit}&offset=${offset}`,
    method: "GET",
    resourceName: "internal notes",
    validate: isValidConversationNoteListResponse,
    externalSignal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export async function createConversationNote(
  conversationId: string,
  payload: CreateInternalNotePayload,
  options?: RequestOptions,
): Promise<ConversationInternalNote> {
  const validId = assertValidConversationUuid(conversationId);
  return requestConversationBff({
    path: `/api/conversations/${encodeURIComponent(validId)}/notes`,
    method: "POST",
    resourceName: "internal note",
    body: payload,
    validate: isValidConversationNote,
    externalSignal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export async function takeOverConversation(
  conversationId: string,
  options?: RequestOptions,
): Promise<ConversationSummary> {
  const validId = assertValidConversationUuid(conversationId);
  return requestConversationBff({
    path: `/api/conversations/${encodeURIComponent(validId)}/takeover`,
    method: "POST",
    resourceName: "conversation takeover",
    body: {},
    validate: isValidConversationSummary,
    externalSignal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export async function releaseConversationTakeover(
  conversationId: string,
  options?: RequestOptions,
): Promise<ConversationSummary> {
  const validId = assertValidConversationUuid(conversationId);
  return requestConversationBff({
    path: `/api/conversations/${encodeURIComponent(validId)}/release`,
    method: "POST",
    resourceName: "conversation release",
    body: {},
    validate: isValidConversationSummary,
    externalSignal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export async function resolveConversation(
  conversationId: string,
  options?: RequestOptions,
): Promise<ConversationSummary> {
  const validId = assertValidConversationUuid(conversationId);
  return requestConversationBff({
    path: `/api/conversations/${encodeURIComponent(validId)}/resolve`,
    method: "POST",
    resourceName: "conversation resolution",
    body: {},
    validate: isValidConversationSummary,
    externalSignal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

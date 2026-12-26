import { NextResponse, type NextRequest } from "next/server";
import type { AuthErrorPayload } from "@/features/auth/types";
import { UUID_PATTERN } from "@/features/ndr/types";
import {
  clearOperatorSessionCookies,
  readOperatorTokenFromRequest,
  validateSameOriginPostRequest,
} from "@/lib/auth-server";
import {
  buildNoStoreJsonResponse,
  getBackendServerConfig,
  type BackendFetchFn,
} from "@/lib/backend-proxy";

const CONVERSATIONS_TIMEOUT_MS = 10_000;
const MAX_AWB_LENGTH = 64;
const MAX_MESSAGE_CONTENT_LENGTH = 2000;
const MAX_NOTE_LENGTH = 2000;
const MAX_IDEMPOTENCY_KEY_LENGTH = 128;

const ALLOWED_CONVERSATION_STATUSES = new Set([
  "active",
  "awaiting_customer",
  "awaiting_operator",
  "resolved",
]);
const ALLOWED_CONVERSATION_LANGUAGES = new Set(["en", "hi", "hinglish", "ta"]);
const ALLOWED_LIST_QUERY_KEYS = new Set([
  "status",
  "human_takeover",
  "awb",
  "page",
  "per_page",
]);
const ALLOWED_PAGE_QUERY_KEYS = new Set(["limit", "offset"]);

export interface ConversationServerOptions {
  fetchFn?: BackendFetchFn;
  timeoutMs?: number;
}

export interface ConversationSummaryDto {
  id: string;
  ndr_case_id: string | null;
  shipment_id: string;
  awb: string;
  status: string;
  human_takeover: boolean;
  assigned_operator: string | null;
  taken_over_at: string | null;
  preferred_language: string;
  unread_operator_count: number;
  last_message_preview: string | null;
  last_message_at: string | null;
  resolved_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ConversationCreateDto extends ConversationSummaryDto {
  created: boolean;
}

export interface ConversationShipmentContextDto {
  awb: string;
  delivery_status: string;
  ndr_reason_code: string | null;
  attempt_no: number | null;
  payment_mode: string;
  cod_amount: number;
  customer_display_name: string;
  customer_phone_masked: string;
  address_city: string;
  address_pincode: string;
  opted_out: boolean;
}

export interface ConversationDetailDto extends ConversationSummaryDto {
  shipment_context: ConversationShipmentContextDto | null;
}

export interface ConversationListDto {
  items: ConversationSummaryDto[];
  total: number;
  page: number;
  per_page: number;
  total_pages: number;
}

export interface ConversationMessageDto {
  id: string;
  conversation_id: string;
  sender_role: string;
  content: string;
  language: string | null;
  delivery_state: string;
  idempotency_key: string | null;
  created_at: string;
  updated_at: string;
}

export interface ConversationMessageListDto {
  items: ConversationMessageDto[];
  limit: number;
  offset: number;
  total: number;
  has_more: boolean;
}

export interface OperatorMessageCreateDto extends ConversationMessageDto {
  created: boolean;
  attributed_operator_id: string;
  attributed_operator_name: string;
}

export interface ConversationNoteDto {
  id: string;
  conversation_id: string;
  note: string;
  author_label: string | null;
  created_at: string;
  updated_at: string;
}

export interface ConversationNoteListDto {
  items: ConversationNoteDto[];
  limit: number;
  offset: number;
  total: number;
  has_more: boolean;
}

function isObjectRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isNonNegativeInt(value: unknown): value is number {
  return (
    typeof value === "number" &&
    Number.isInteger(value) &&
    Number.isFinite(value) &&
    value >= 0
  );
}

function isNullableString(value: unknown): value is string | null {
  return value === null || typeof value === "string";
}

function hasForbiddenKeys(obj: Record<string, unknown>): boolean {
  return (
    "access_token" in obj ||
    "customer_token_hash" in obj ||
    "tms_key_hash" in obj ||
    "ops_api_key" in obj
  );
}

function isValidConversationSummaryDto(
  value: unknown,
): value is ConversationSummaryDto {
  if (!isObjectRecord(value) || hasForbiddenKeys(value)) {
    return false;
  }
  return (
    typeof value.id === "string" &&
    isNullableString(value.ndr_case_id) &&
    typeof value.shipment_id === "string" &&
    typeof value.awb === "string" &&
    typeof value.status === "string" &&
    typeof value.human_takeover === "boolean" &&
    isNullableString(value.assigned_operator) &&
    isNullableString(value.taken_over_at) &&
    typeof value.preferred_language === "string" &&
    isNonNegativeInt(value.unread_operator_count) &&
    isNullableString(value.last_message_preview) &&
    isNullableString(value.last_message_at) &&
    isNullableString(value.resolved_at) &&
    typeof value.created_at === "string" &&
    typeof value.updated_at === "string"
  );
}

function isValidConversationCreateDto(
  value: unknown,
): value is ConversationCreateDto {
  return (
    isValidConversationSummaryDto(value) &&
    "created" in value &&
    typeof (value as { created: unknown }).created === "boolean"
  );
}

function isValidShipmentContextDto(
  value: unknown,
): value is ConversationShipmentContextDto {
  if (!isObjectRecord(value) || hasForbiddenKeys(value)) {
    return false;
  }
  return (
    typeof value.awb === "string" &&
    typeof value.delivery_status === "string" &&
    isNullableString(value.ndr_reason_code) &&
    (value.attempt_no === null ||
      (typeof value.attempt_no === "number" &&
        Number.isInteger(value.attempt_no))) &&
    typeof value.payment_mode === "string" &&
    typeof value.cod_amount === "number" &&
    Number.isFinite(value.cod_amount) &&
    typeof value.customer_display_name === "string" &&
    typeof value.customer_phone_masked === "string" &&
    typeof value.address_city === "string" &&
    typeof value.address_pincode === "string" &&
    typeof value.opted_out === "boolean"
  );
}

function isValidConversationDetailDto(
  value: unknown,
): value is ConversationDetailDto {
  if (!isValidConversationSummaryDto(value)) {
    return false;
  }
  const rawContext = (value as { shipment_context?: unknown }).shipment_context;
  return rawContext === null || isValidShipmentContextDto(rawContext);
}

function isValidConversationListDto(
  value: unknown,
): value is ConversationListDto {
  if (!isObjectRecord(value) || hasForbiddenKeys(value)) {
    return false;
  }
  return (
    Array.isArray(value.items) &&
    value.items.every(isValidConversationSummaryDto) &&
    isNonNegativeInt(value.total) &&
    isNonNegativeInt(value.page) &&
    value.page >= 1 &&
    isNonNegativeInt(value.per_page) &&
    value.per_page >= 1 &&
    isNonNegativeInt(value.total_pages)
  );
}

function isValidConversationMessageDto(
  value: unknown,
): value is ConversationMessageDto {
  if (!isObjectRecord(value) || hasForbiddenKeys(value)) {
    return false;
  }
  return (
    typeof value.id === "string" &&
    typeof value.conversation_id === "string" &&
    typeof value.sender_role === "string" &&
    typeof value.content === "string" &&
    isNullableString(value.language) &&
    typeof value.delivery_state === "string" &&
    isNullableString(value.idempotency_key) &&
    typeof value.created_at === "string" &&
    typeof value.updated_at === "string"
  );
}

function isValidConversationMessageListDto(
  value: unknown,
): value is ConversationMessageListDto {
  if (!isObjectRecord(value) || hasForbiddenKeys(value)) {
    return false;
  }
  return (
    Array.isArray(value.items) &&
    value.items.every(isValidConversationMessageDto) &&
    isNonNegativeInt(value.limit) &&
    value.limit >= 1 &&
    isNonNegativeInt(value.offset) &&
    isNonNegativeInt(value.total) &&
    typeof value.has_more === "boolean"
  );
}

function isValidOperatorMessageCreateDto(
  value: unknown,
): value is OperatorMessageCreateDto {
  if (!isValidConversationMessageDto(value)) {
    return false;
  }
  const rec = value as unknown as Record<string, unknown>;
  return (
    typeof rec.created === "boolean" &&
    typeof rec.attributed_operator_id === "string" &&
    typeof rec.attributed_operator_name === "string"
  );
}

function isValidConversationNoteDto(
  value: unknown,
): value is ConversationNoteDto {
  if (!isObjectRecord(value) || hasForbiddenKeys(value)) {
    return false;
  }
  return (
    typeof value.id === "string" &&
    typeof value.conversation_id === "string" &&
    typeof value.note === "string" &&
    isNullableString(value.author_label) &&
    typeof value.created_at === "string" &&
    typeof value.updated_at === "string"
  );
}

function isValidConversationNoteListDto(
  value: unknown,
): value is ConversationNoteListDto {
  if (!isObjectRecord(value) || hasForbiddenKeys(value)) {
    return false;
  }
  return (
    Array.isArray(value.items) &&
    value.items.every(isValidConversationNoteDto) &&
    isNonNegativeInt(value.limit) &&
    value.limit >= 1 &&
    isNonNegativeInt(value.offset) &&
    isNonNegativeInt(value.total) &&
    typeof value.has_more === "boolean"
  );
}

function errorResponse(
  status: number,
  code: string,
  error: string,
): NextResponse<AuthErrorPayload> {
  return buildNoStoreJsonResponse<AuthErrorPayload>(
    {
      error,
      code,
      statusCode: status,
    },
    { status },
  );
}

function validateConversationId(conversationId: string): string | NextResponse<AuthErrorPayload> {
  const trimmed = conversationId.trim();
  if (!UUID_PATTERN.test(trimmed)) {
    return errorResponse(
      400,
      "INVALID_CONVERSATION_ID",
      "Invalid conversation identifier.",
    );
  }
  return trimmed;
}

function getSearchParams(request: NextRequest | Request): URLSearchParams {
  if ("nextUrl" in request && request.nextUrl) {
    return request.nextUrl.searchParams;
  }
  return new URL(request.url).searchParams;
}

function parseBoundedIntParam(
  rawValue: string | null,
  fieldName: string,
  defaultValue: number,
  minValue: number,
  maxValue: number,
): number | NextResponse<AuthErrorPayload> {
  if (rawValue === null) {
    return defaultValue;
  }
  const trimmed = rawValue.trim();
  if (!/^\d+$/.test(trimmed)) {
    return errorResponse(
      400,
      "INVALID_QUERY_PARAM",
      `Invalid ${fieldName} parameter; expected an integer between ${minValue} and ${maxValue}.`,
    );
  }
  const parsed = Number.parseInt(trimmed, 10);
  if (parsed < minValue || parsed > maxValue) {
    return errorResponse(
      400,
      "INVALID_QUERY_PARAM",
      `${fieldName} must be between ${minValue} and ${maxValue}.`,
    );
  }
  return parsed;
}

function assertOnlyAllowedQueryKeys(
  searchParams: URLSearchParams,
  allowedKeys: ReadonlySet<string>,
): NextResponse<AuthErrorPayload> | null {
  for (const key of searchParams.keys()) {
    if (!allowedKeys.has(key)) {
      return errorResponse(
        400,
        "INVALID_QUERY_PARAM",
        "Unsupported query parameter supplied.",
      );
    }
  }
  return null;
}

function assertNoUnexpectedObjectKeys(
  obj: Record<string, unknown>,
  allowedKeys: ReadonlySet<string>,
): NextResponse<AuthErrorPayload> | null {
  for (const key of Object.keys(obj)) {
    if (!allowedKeys.has(key)) {
      return errorResponse(
        422,
        "VALIDATION_ERROR",
        "Request contains unsupported fields.",
      );
    }
  }
  return null;
}

async function parseStrictJsonObject(
  request: Request,
): Promise<Record<string, unknown> | NextResponse<AuthErrorPayload>> {
  let rawText: string;
  try {
    rawText = await request.text();
  } catch {
    return errorResponse(
      400,
      "INVALID_REQUEST_BODY",
      "Unable to read request payload.",
    );
  }

  if (!rawText.trim()) {
    return errorResponse(
      400,
      "INVALID_REQUEST_BODY",
      "Request body must be valid JSON.",
    );
  }

  let parsed: unknown;
  try {
    parsed = JSON.parse(rawText);
  } catch {
    return errorResponse(
      400,
      "INVALID_REQUEST_BODY",
      "Malformed JSON request body.",
    );
  }

  if (!isObjectRecord(parsed)) {
    return errorResponse(
      422,
      "VALIDATION_ERROR",
      "Request body must be a JSON object.",
    );
  }

  return parsed;
}

async function parseOptionalEmptyStrictBody(
  request: Request,
): Promise<Record<string, never> | undefined | NextResponse<AuthErrorPayload>> {
  let rawText: string;
  try {
    rawText = await request.text();
  } catch {
    return errorResponse(
      400,
      "INVALID_REQUEST_BODY",
      "Unable to read request payload.",
    );
  }

  if (!rawText.trim()) {
    return undefined;
  }

  let parsed: unknown;
  try {
    parsed = JSON.parse(rawText);
  } catch {
    return errorResponse(
      400,
      "INVALID_REQUEST_BODY",
      "Malformed JSON request body.",
    );
  }

  if (!isObjectRecord(parsed) || Object.keys(parsed).length > 0) {
    return errorResponse(
      422,
      "VALIDATION_ERROR",
      "This action does not accept request body parameters.",
    );
  }

  return {};
}

function mapUpstreamConversationError(status: number): NextResponse<AuthErrorPayload> {
  if (status === 401) {
    const resp = errorResponse(
      401,
      "OPERATOR_UNAUTHORIZED",
      "Your operator session has expired or is invalid. Please sign in again.",
    );
    clearOperatorSessionCookies(resp);
    return resp;
  }
  if (status === 403) {
    return errorResponse(
      403,
      "WORKSPACE_FORBIDDEN",
      "You do not have access to this workspace resource.",
    );
  }
  if (status === 404) {
    return errorResponse(
      404,
      "CONVERSATION_NOT_FOUND",
      "The requested conversation or delivery case could not be found.",
    );
  }
  if (status === 409) {
    return errorResponse(
      409,
      "CONVERSATION_CONFLICT",
      "This request conflicts with an existing conversation record or duplicate message key.",
    );
  }
  if (status === 400) {
    return errorResponse(
      400,
      "CONVERSATION_BAD_REQUEST",
      "The conversation request is invalid or not permitted in its current state.",
    );
  }
  if (status === 422) {
    return errorResponse(
      422,
      "VALIDATION_ERROR",
      "Please check the submitted conversation fields and try again.",
    );
  }
  if (status === 503) {
    return errorResponse(
      503,
      "BACKEND_SERVICE_UNAVAILABLE",
      "Conversation service is temporarily unavailable. Please try again later.",
    );
  }
  if (status === 504) {
    return errorResponse(
      504,
      "BACKEND_TIMEOUT",
      "Conversation service timed out. Please try again.",
    );
  }
  return errorResponse(
    502,
    "BACKEND_UPSTREAM_ERROR",
    "Conversation service returned an unexpected error. Please try again.",
  );
}

async function forwardOperatorConversationRequest<T>(options: {
  request: Request;
  method: "GET" | "POST";
  path: string;
  bodyJson?: unknown;
  includeBody?: boolean;
  idempotencyKey?: string | null;
  validateResponse: (payload: unknown) => payload is T;
  serverOptions?: ConversationServerOptions;
}): Promise<NextResponse> {
  if (options.method === "POST") {
    const csrfError = validateSameOriginPostRequest(options.request);
    if (csrfError) {
      return csrfError;
    }
  }

  const token = readOperatorTokenFromRequest(options.request);
  if (!token) {
    return errorResponse(
      401,
      "OPERATOR_UNAUTHORIZED",
      "Your operator session has expired or is missing. Please sign in.",
    );
  }

  let baseUrl: string;
  try {
    baseUrl = getBackendServerConfig().baseUrl;
  } catch {
    return errorResponse(
      503,
      "BACKEND_CONFIG_INVALID",
      "Conversation service configuration is invalid.",
    );
  }

  const headers = new Headers({
    Accept: "application/json",
    Authorization: `Bearer ${token.trim()}`,
  });

  if (options.idempotencyKey) {
    headers.set("Idempotency-Key", options.idempotencyKey);
  }

  let bodyString: string | undefined;
  if (options.method === "POST" && options.includeBody) {
    headers.set("Content-Type", "application/json");
    bodyString = JSON.stringify(options.bodyJson);
  }

  const fetchImpl = options.serverOptions?.fetchFn ?? fetch;

  let upstream: Response;
  try {
    upstream = await fetchImpl(`${baseUrl}${options.path}`, {
      method: options.method,
      headers,
      ...(bodyString !== undefined ? { body: bodyString } : {}),
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(
        options.serverOptions?.timeoutMs ?? CONVERSATIONS_TIMEOUT_MS,
      ),
    });
  } catch (error) {
    const isTimeout =
      error instanceof Error &&
      (error.name === "TimeoutError" || error.name === "AbortError");
    return isTimeout
      ? errorResponse(
          504,
          "BACKEND_TIMEOUT",
          "Conversation service took too long to respond. Please try again.",
        )
      : errorResponse(
          502,
          "BACKEND_UNREACHABLE",
          "Conversation service is temporarily unavailable. Please try again.",
        );
  }

  if (!upstream.ok) {
    return mapUpstreamConversationError(upstream.status);
  }

  let payload: unknown;
  try {
    payload = await upstream.json();
  } catch {
    return errorResponse(
      502,
      "INVALID_UPSTREAM_PAYLOAD",
      "Received unexpected response from conversation service.",
    );
  }

  if (!options.validateResponse(payload)) {
    return errorResponse(
      502,
      "INVALID_UPSTREAM_SCHEMA",
      "Conversation service returned an incomplete or unexpected payload.",
    );
  }

  const okStatus = upstream.status === 201 ? 201 : 200;
  return buildNoStoreJsonResponse<T>(payload, { status: okStatus });
}

export async function handleConversationsListRoute(
  request: NextRequest | Request,
  options?: ConversationServerOptions,
): Promise<NextResponse> {
  const params = getSearchParams(request);
  const keyError = assertOnlyAllowedQueryKeys(params, ALLOWED_LIST_QUERY_KEYS);
  if (keyError) {
    return keyError;
  }

  const page = parseBoundedIntParam(params.get("page"), "page", 1, 1, 100_000);
  if (page instanceof NextResponse) {
    return page;
  }

  const perPage = parseBoundedIntParam(
    params.get("per_page"),
    "per_page",
    20,
    1,
    100,
  );
  if (perPage instanceof NextResponse) {
    return perPage;
  }

  const forwardedParams = new URLSearchParams({
    page: String(page),
    per_page: String(perPage),
  });

  const rawStatus = params.get("status");
  if (rawStatus !== null) {
    const normalizedStatus = rawStatus.trim();
    if (!ALLOWED_CONVERSATION_STATUSES.has(normalizedStatus)) {
      return errorResponse(
        400,
        "INVALID_QUERY_PARAM",
        "Invalid conversation status filter.",
      );
    }
    forwardedParams.set("status", normalizedStatus);
  }

  const rawTakeover = params.get("human_takeover");
  if (rawTakeover !== null) {
    const normalizedTakeover = rawTakeover.trim().toLowerCase();
    if (normalizedTakeover !== "true" && normalizedTakeover !== "false") {
      return errorResponse(
        400,
        "INVALID_QUERY_PARAM",
        "Invalid human_takeover filter; expected true or false.",
      );
    }
    forwardedParams.set("human_takeover", normalizedTakeover);
  }

  const rawAwb = params.get("awb");
  if (rawAwb !== null) {
    const trimmedAwb = rawAwb.trim();
    if (
      trimmedAwb.length === 0 ||
      trimmedAwb.length > MAX_AWB_LENGTH ||
      /\s/.test(trimmedAwb)
    ) {
      return errorResponse(
        400,
        "INVALID_QUERY_PARAM",
        "Invalid awb filter.",
      );
    }
    forwardedParams.set("awb", trimmedAwb);
  }

  return forwardOperatorConversationRequest({
    request,
    method: "GET",
    path: `/api/conversations?${forwardedParams.toString()}`,
    validateResponse: isValidConversationListDto,
    serverOptions: options,
  });
}

export async function handleConversationCreateRoute(
  request: Request,
  options?: ConversationServerOptions,
): Promise<NextResponse> {
  const csrfError = validateSameOriginPostRequest(request);
  if (csrfError) {
    return csrfError;
  }

  if (!readOperatorTokenFromRequest(request)) {
    return errorResponse(
      401,
      "OPERATOR_UNAUTHORIZED",
      "Your operator session has expired or is missing. Please sign in.",
    );
  }

  const parsed = await parseStrictJsonObject(request);
  if (parsed instanceof NextResponse) {
    return parsed;
  }

  const extraKeyError = assertNoUnexpectedObjectKeys(
    parsed,
    new Set(["ndr_case_id", "preferred_language"]),
  );
  if (extraKeyError) {
    return extraKeyError;
  }

  const rawNdrCaseId =
    typeof parsed.ndr_case_id === "string" ? parsed.ndr_case_id.trim() : "";
  if (!UUID_PATTERN.test(rawNdrCaseId)) {
    return errorResponse(
      422,
      "VALIDATION_ERROR",
      "A valid NDR case identifier is required.",
    );
  }

  const forwardPayload: Record<string, unknown> = {
    ndr_case_id: rawNdrCaseId,
  };

  if ("preferred_language" in parsed) {
    const rawLang = parsed.preferred_language;
    if (rawLang === null) {
      forwardPayload.preferred_language = null;
    } else if (typeof rawLang === "string") {
      const normalizedLang = rawLang.trim().toLowerCase();
      if (!ALLOWED_CONVERSATION_LANGUAGES.has(normalizedLang)) {
        return errorResponse(
          400,
          "CONVERSATION_BAD_REQUEST",
          "Unsupported conversation language.",
        );
      }
      forwardPayload.preferred_language = normalizedLang;
    } else {
      return errorResponse(
        422,
        "VALIDATION_ERROR",
        "preferred_language must be a supported language code.",
      );
    }
  }

  return forwardOperatorConversationRequest({
    request,
    method: "POST",
    path: "/api/conversations",
    bodyJson: forwardPayload,
    includeBody: true,
    validateResponse: isValidConversationCreateDto,
    serverOptions: options,
  });
}

export async function handleConversationDetailRoute(
  conversationId: string,
  request: Request,
  options?: ConversationServerOptions,
): Promise<NextResponse> {
  const validId = validateConversationId(conversationId);
  if (validId instanceof NextResponse) {
    return validId;
  }

  return forwardOperatorConversationRequest({
    request,
    method: "GET",
    path: `/api/conversations/${encodeURIComponent(validId)}`,
    validateResponse: isValidConversationDetailDto,
    serverOptions: options,
  });
}

async function handlePagedConversationChildListRoute<T>(options: {
  conversationId: string;
  request: NextRequest | Request;
  suffix: "messages" | "notes";
  validateResponse: (payload: unknown) => payload is T;
  serverOptions?: ConversationServerOptions;
}): Promise<NextResponse> {
  const validId = validateConversationId(options.conversationId);
  if (validId instanceof NextResponse) {
    return validId;
  }

  const params = getSearchParams(options.request);
  const keyError = assertOnlyAllowedQueryKeys(params, ALLOWED_PAGE_QUERY_KEYS);
  if (keyError) {
    return keyError;
  }

  const limit = parseBoundedIntParam(params.get("limit"), "limit", 100, 1, 200);
  if (limit instanceof NextResponse) {
    return limit;
  }

  const offset = parseBoundedIntParam(
    params.get("offset"),
    "offset",
    0,
    0,
    1_000_000,
  );
  if (offset instanceof NextResponse) {
    return offset;
  }

  return forwardOperatorConversationRequest({
    request: options.request,
    method: "GET",
    path: `/api/conversations/${encodeURIComponent(validId)}/${options.suffix}?limit=${limit}&offset=${offset}`,
    validateResponse: options.validateResponse,
    serverOptions: options.serverOptions,
  });
}

export async function handleConversationMessagesListRoute(
  conversationId: string,
  request: NextRequest | Request,
  options?: ConversationServerOptions,
): Promise<NextResponse> {
  return handlePagedConversationChildListRoute({
    conversationId,
    request,
    suffix: "messages",
    validateResponse: isValidConversationMessageListDto,
    serverOptions: options,
  });
}

export async function handleConversationMessageCreateRoute(
  conversationId: string,
  request: Request,
  options?: ConversationServerOptions,
): Promise<NextResponse> {
  const csrfError = validateSameOriginPostRequest(request);
  if (csrfError) {
    return csrfError;
  }

  if (!readOperatorTokenFromRequest(request)) {
    return errorResponse(
      401,
      "OPERATOR_UNAUTHORIZED",
      "Your operator session has expired or is missing. Please sign in.",
    );
  }

  const validId = validateConversationId(conversationId);
  if (validId instanceof NextResponse) {
    return validId;
  }

  const rawHeaderKey = request.headers.get("idempotency-key");
  let headerIdempotencyKey: string | null = null;
  if (rawHeaderKey !== null) {
    const trimmed = rawHeaderKey.trim();
    if (!trimmed || trimmed.length > MAX_IDEMPOTENCY_KEY_LENGTH) {
      return errorResponse(
        400,
        "CONVERSATION_BAD_REQUEST",
        "Invalid Idempotency-Key header.",
      );
    }
    headerIdempotencyKey = trimmed;
  }

  const parsed = await parseStrictJsonObject(request);
  if (parsed instanceof NextResponse) {
    return parsed;
  }

  const extraKeyError = assertNoUnexpectedObjectKeys(
    parsed,
    new Set(["content", "language", "idempotency_key"]),
  );
  if (extraKeyError) {
    return extraKeyError;
  }

  if (typeof parsed.content !== "string") {
    return errorResponse(
      422,
      "VALIDATION_ERROR",
      "Message content must be a text string.",
    );
  }
  if (
    parsed.content.length < 1 ||
    parsed.content.length > MAX_MESSAGE_CONTENT_LENGTH
  ) {
    return errorResponse(
      422,
      "VALIDATION_ERROR",
      `Message content must be between 1 and ${MAX_MESSAGE_CONTENT_LENGTH} characters.`,
    );
  }
  if (!parsed.content.trim()) {
    return errorResponse(
      400,
      "CONVERSATION_BAD_REQUEST",
      "Message content cannot be empty.",
    );
  }

  const forwardPayload: Record<string, unknown> = {
    content: parsed.content,
  };

  if ("language" in parsed) {
    const rawLang = parsed.language;
    if (rawLang === null) {
      forwardPayload.language = null;
    } else if (typeof rawLang === "string") {
      if (rawLang.length < 2 || rawLang.length > 16) {
        return errorResponse(
          422,
          "VALIDATION_ERROR",
          "language must be between 2 and 16 characters.",
        );
      }
      const normalizedLang = rawLang.trim().toLowerCase();
      if (!ALLOWED_CONVERSATION_LANGUAGES.has(normalizedLang)) {
        return errorResponse(
          400,
          "CONVERSATION_BAD_REQUEST",
          "Unsupported conversation language.",
        );
      }
      forwardPayload.language = normalizedLang;
    } else {
      return errorResponse(
        422,
        "VALIDATION_ERROR",
        "language must be a string or null.",
      );
    }
  }

  let bodyIdempotencyKey: string | null = null;
  if ("idempotency_key" in parsed) {
    const rawBodyKey = parsed.idempotency_key;
    if (rawBodyKey === null) {
      forwardPayload.idempotency_key = null;
    } else if (typeof rawBodyKey === "string") {
      if (
        rawBodyKey.length < 1 ||
        rawBodyKey.length > MAX_IDEMPOTENCY_KEY_LENGTH
      ) {
        return errorResponse(
          422,
          "VALIDATION_ERROR",
          `idempotency_key must be between 1 and ${MAX_IDEMPOTENCY_KEY_LENGTH} characters.`,
        );
      }
      const trimmedBodyKey = rawBodyKey.trim();
      if (!trimmedBodyKey) {
        return errorResponse(
          400,
          "CONVERSATION_BAD_REQUEST",
          "idempotency_key cannot be blank.",
        );
      }
      bodyIdempotencyKey = trimmedBodyKey;
      forwardPayload.idempotency_key = rawBodyKey;
    } else {
      return errorResponse(
        422,
        "VALIDATION_ERROR",
        "idempotency_key must be a string or null.",
      );
    }
  }

  if (
    headerIdempotencyKey &&
    bodyIdempotencyKey &&
    headerIdempotencyKey !== bodyIdempotencyKey
  ) {
    return errorResponse(
      400,
      "IDEMPOTENCY_KEY_MISMATCH",
      "Idempotency-Key header disagrees with request body idempotency_key.",
    );
  }

  return forwardOperatorConversationRequest({
    request,
    method: "POST",
    path: `/api/conversations/${encodeURIComponent(validId)}/messages`,
    bodyJson: forwardPayload,
    includeBody: true,
    idempotencyKey: headerIdempotencyKey,
    validateResponse: isValidOperatorMessageCreateDto,
    serverOptions: options,
  });
}

export async function handleConversationNotesListRoute(
  conversationId: string,
  request: NextRequest | Request,
  options?: ConversationServerOptions,
): Promise<NextResponse> {
  return handlePagedConversationChildListRoute({
    conversationId,
    request,
    suffix: "notes",
    validateResponse: isValidConversationNoteListDto,
    serverOptions: options,
  });
}

export async function handleConversationNoteCreateRoute(
  conversationId: string,
  request: Request,
  options?: ConversationServerOptions,
): Promise<NextResponse> {
  const csrfError = validateSameOriginPostRequest(request);
  if (csrfError) {
    return csrfError;
  }

  if (!readOperatorTokenFromRequest(request)) {
    return errorResponse(
      401,
      "OPERATOR_UNAUTHORIZED",
      "Your operator session has expired or is missing. Please sign in.",
    );
  }

  const validId = validateConversationId(conversationId);
  if (validId instanceof NextResponse) {
    return validId;
  }

  const parsed = await parseStrictJsonObject(request);
  if (parsed instanceof NextResponse) {
    return parsed;
  }

  const extraKeyError = assertNoUnexpectedObjectKeys(parsed, new Set(["note"]));
  if (extraKeyError) {
    return extraKeyError;
  }

  if (typeof parsed.note !== "string") {
    return errorResponse(
      422,
      "VALIDATION_ERROR",
      "Internal note must be a text string.",
    );
  }
  if (parsed.note.length < 1 || parsed.note.length > MAX_NOTE_LENGTH) {
    return errorResponse(
      422,
      "VALIDATION_ERROR",
      `Internal note must be between 1 and ${MAX_NOTE_LENGTH} characters.`,
    );
  }
  if (!parsed.note.trim()) {
    return errorResponse(
      400,
      "CONVERSATION_BAD_REQUEST",
      "Internal note cannot be empty.",
    );
  }

  return forwardOperatorConversationRequest({
    request,
    method: "POST",
    path: `/api/conversations/${encodeURIComponent(validId)}/notes`,
    bodyJson: { note: parsed.note },
    includeBody: true,
    validateResponse: isValidConversationNoteDto,
    serverOptions: options,
  });
}

async function handleConversationActionRoute(
  conversationId: string,
  action: "takeover" | "release" | "resolve",
  request: Request,
  options?: ConversationServerOptions,
): Promise<NextResponse> {
  const csrfError = validateSameOriginPostRequest(request);
  if (csrfError) {
    return csrfError;
  }

  if (!readOperatorTokenFromRequest(request)) {
    return errorResponse(
      401,
      "OPERATOR_UNAUTHORIZED",
      "Your operator session has expired or is missing. Please sign in.",
    );
  }

  const validId = validateConversationId(conversationId);
  if (validId instanceof NextResponse) {
    return validId;
  }

  const parsedBody = await parseOptionalEmptyStrictBody(request);
  if (parsedBody instanceof NextResponse) {
    return parsedBody;
  }

  return forwardOperatorConversationRequest({
    request,
    method: "POST",
    path: `/api/conversations/${encodeURIComponent(validId)}/${action}`,
    bodyJson: parsedBody,
    includeBody: parsedBody !== undefined,
    validateResponse: isValidConversationSummaryDto,
    serverOptions: options,
  });
}

export async function handleConversationTakeoverRoute(
  conversationId: string,
  request: Request,
  options?: ConversationServerOptions,
): Promise<NextResponse> {
  return handleConversationActionRoute(
    conversationId,
    "takeover",
    request,
    options,
  );
}

export async function handleConversationReleaseRoute(
  conversationId: string,
  request: Request,
  options?: ConversationServerOptions,
): Promise<NextResponse> {
  return handleConversationActionRoute(
    conversationId,
    "release",
    request,
    options,
  );
}

export async function handleConversationResolveRoute(
  conversationId: string,
  request: Request,
  options?: ConversationServerOptions,
): Promise<NextResponse> {
  return handleConversationActionRoute(
    conversationId,
    "resolve",
    request,
    options,
  );
}

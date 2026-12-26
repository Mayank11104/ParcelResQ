/**
 * Operator Conversations type contracts strictly aligned with FastAPI schemas
 * and Phase 1 authenticated BFF responses.
 *
 * Security boundary:
 * - Contains ONLY operator-safe masked summary, message, note, and shipment types.
 * - `ConversationInternalNote` is strictly separated from customer-visible
 *   `ConversationMessage` items and is NEVER exported to customer-facing chat views.
 * - Excludes secrets, JWT tokens, customer token hashes, and raw phone/street PII.
 */

export const CONVERSATION_STATUSES = [
  "active",
  "awaiting_customer",
  "awaiting_operator",
  "resolved",
] as const;

export type ConversationStatus = (typeof CONVERSATION_STATUSES)[number];

export const CONVERSATION_LANGUAGES = ["en", "hi", "hinglish", "ta"] as const;

export type ConversationLanguageCode = (typeof CONVERSATION_LANGUAGES)[number];

export const MESSAGE_SENDER_ROLES = [
  "customer",
  "assistant",
  "operator",
  "system",
] as const;

export type MessageSenderRole = (typeof MESSAGE_SENDER_ROLES)[number];

/**
 * Honest outbound/inbound message state.
 * Outbound operator messages initialize as `sending`; never fabricated as `sent`
 * or marked with read receipts before real external channel confirmation exists.
 */
export const MESSAGE_DELIVERY_STATES = [
  "received",
  "sending",
  "sent",
  "failed",
] as const;

export type MessageDeliveryState = (typeof MESSAGE_DELIVERY_STATES)[number];

export type ConversationFilterKey =
  | "all"
  | "active"
  | "awaiting_operator"
  | "awaiting_customer"
  | "human_takeover"
  | "resolved";

/**
 * Matches FastAPI `ConversationSummaryRecord`.
 * Note: list endpoints do NOT include `customer_display_name` or `shipment_context`.
 */
export interface ConversationSummary {
  id: string;
  ndr_case_id: string | null;
  shipment_id: string;
  awb: string;
  status: ConversationStatus;
  human_takeover: boolean;
  assigned_operator: string | null;
  taken_over_at: string | null;
  preferred_language: ConversationLanguageCode;
  unread_operator_count: number;
  last_message_preview: string | null;
  last_message_at: string | null;
  resolved_at: string | null;
  created_at: string;
  updated_at: string;
}

/** Matches FastAPI `ConversationCreateApiResponse`. */
export interface CreateConversationResponse extends ConversationSummary {
  created: boolean;
}

/** Matches FastAPI `ConversationShipmentContextRecord`. */
export interface ConversationShipmentContext {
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

/** Matches FastAPI `ConversationDetailApiResponse`. */
export interface ConversationDetail extends ConversationSummary {
  shipment_context: ConversationShipmentContext | null;
}

/** Matches FastAPI `ConversationMessageRecord`. */
export interface ConversationMessage {
  id: string;
  conversation_id: string;
  sender_role: MessageSenderRole;
  content: string;
  language: ConversationLanguageCode | null;
  delivery_state: MessageDeliveryState;
  idempotency_key: string | null;
  created_at: string;
  updated_at: string;
}

/** Matches FastAPI `OperatorMessageCreateApiResponse`. */
export interface OperatorMessageResponse extends ConversationMessage {
  created: boolean;
  attributed_operator_id: string;
  attributed_operator_name: string;
}

/** Matches FastAPI `ConversationNoteRecord`. */
export interface ConversationInternalNote {
  id: string;
  conversation_id: string;
  note: string;
  author_label: string | null;
  created_at: string;
  updated_at: string;
}

export interface ConversationPaginationMeta {
  total: number;
  page: number;
  per_page: number;
  total_pages: number;
}

/** Matches FastAPI `ConversationListApiResponse`. */
export interface ConversationListResponse extends ConversationPaginationMeta {
  items: ConversationSummary[];
}

export interface ConversationSlicePaginationMeta {
  limit: number;
  offset: number;
  total: number;
  has_more: boolean;
}

/** Matches FastAPI `ConversationMessageListApiResponse`. */
export interface ConversationMessageListResponse
  extends ConversationSlicePaginationMeta {
  items: ConversationMessage[];
}

/** Matches FastAPI `ConversationNoteListApiResponse`. */
export interface ConversationNoteListResponse
  extends ConversationSlicePaginationMeta {
  items: ConversationInternalNote[];
}

export interface CreateConversationPayload {
  ndr_case_id: string;
  preferred_language?: ConversationLanguageCode | null;
}

export interface CreateOperatorMessagePayload {
  content: string;
  language?: ConversationLanguageCode | null;
  idempotency_key?: string | null;
}

export interface CreateInternalNotePayload {
  note: string;
}

export type ConversationsViewStatus =
  | "loading"
  | "unavailable"
  | "empty"
  | "ready";

export interface ConversationFilterState {
  filter: ConversationFilterKey;
  awb: string;
  page: number;
  perPage: number;
}

/**
 * UI aggregate container pairing a loaded conversation detail record with
 * separately fetched message history and internal team notes.
 */
export interface ConversationThreadBundle {
  detail: ConversationDetail;
  messages: ConversationMessage[];
  internal_notes: ConversationInternalNote[];
}

export interface ConversationsInboxData {
  status: ConversationsViewStatus;
  conversations: ConversationSummary[];
  selectedConversation: ConversationThreadBundle | null;
  statusMessage?: string;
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

function hasForbiddenSecretFields(record: Record<string, unknown>): boolean {
  return (
    "access_token" in record ||
    "customer_token_hash" in record ||
    "tms_key_hash" in record ||
    "ops_api_key" in record
  );
}

export function isValidConversationStatus(
  value: unknown,
): value is ConversationStatus {
  return (
    typeof value === "string" &&
    (CONVERSATION_STATUSES as readonly string[]).includes(value)
  );
}

export function isValidConversationLanguage(
  value: unknown,
): value is ConversationLanguageCode {
  return (
    typeof value === "string" &&
    (CONVERSATION_LANGUAGES as readonly string[]).includes(value)
  );
}

export function isValidMessageSenderRole(
  value: unknown,
): value is MessageSenderRole {
  return (
    typeof value === "string" &&
    (MESSAGE_SENDER_ROLES as readonly string[]).includes(value)
  );
}

export function isValidMessageDeliveryState(
  value: unknown,
): value is MessageDeliveryState {
  return (
    typeof value === "string" &&
    (MESSAGE_DELIVERY_STATES as readonly string[]).includes(value)
  );
}

export function isValidConversationSummary(
  value: unknown,
): value is ConversationSummary {
  if (!isObjectRecord(value) || hasForbiddenSecretFields(value)) {
    return false;
  }
  return (
    typeof value.id === "string" &&
    value.id.length > 0 &&
    isNullableString(value.ndr_case_id) &&
    typeof value.shipment_id === "string" &&
    value.shipment_id.length > 0 &&
    typeof value.awb === "string" &&
    value.awb.length > 0 &&
    isValidConversationStatus(value.status) &&
    typeof value.human_takeover === "boolean" &&
    isNullableString(value.assigned_operator) &&
    isNullableString(value.taken_over_at) &&
    isValidConversationLanguage(value.preferred_language) &&
    isNonNegativeInt(value.unread_operator_count) &&
    isNullableString(value.last_message_preview) &&
    isNullableString(value.last_message_at) &&
    isNullableString(value.resolved_at) &&
    typeof value.created_at === "string" &&
    typeof value.updated_at === "string"
  );
}

export function isValidCreateConversationResponse(
  value: unknown,
): value is CreateConversationResponse {
  if (!isValidConversationSummary(value)) {
    return false;
  }
  return (
    "created" in value &&
    typeof (value as { created: unknown }).created === "boolean"
  );
}

export function isValidConversationShipmentContext(
  value: unknown,
): value is ConversationShipmentContext {
  if (!isObjectRecord(value) || hasForbiddenSecretFields(value)) {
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

export function isValidConversationDetail(
  value: unknown,
): value is ConversationDetail {
  if (!isValidConversationSummary(value)) {
    return false;
  }
  const rec = value as unknown as Record<string, unknown>;
  if (!("shipment_context" in rec)) {
    return false;
  }
  return (
    rec.shipment_context === null ||
    isValidConversationShipmentContext(rec.shipment_context)
  );
}

export function isValidConversationListResponse(
  value: unknown,
): value is ConversationListResponse {
  if (!isObjectRecord(value) || hasForbiddenSecretFields(value)) {
    return false;
  }
  return (
    Array.isArray(value.items) &&
    value.items.every(isValidConversationSummary) &&
    isNonNegativeInt(value.total) &&
    isNonNegativeInt(value.page) &&
    value.page >= 1 &&
    isNonNegativeInt(value.per_page) &&
    value.per_page >= 1 &&
    isNonNegativeInt(value.total_pages)
  );
}

export function isValidConversationMessage(
  value: unknown,
): value is ConversationMessage {
  if (!isObjectRecord(value) || hasForbiddenSecretFields(value)) {
    return false;
  }
  return (
    typeof value.id === "string" &&
    value.id.length > 0 &&
    typeof value.conversation_id === "string" &&
    value.conversation_id.length > 0 &&
    isValidMessageSenderRole(value.sender_role) &&
    typeof value.content === "string" &&
    (value.language === null || isValidConversationLanguage(value.language)) &&
    isValidMessageDeliveryState(value.delivery_state) &&
    isNullableString(value.idempotency_key) &&
    typeof value.created_at === "string" &&
    typeof value.updated_at === "string"
  );
}

export function isValidOperatorMessageResponse(
  value: unknown,
): value is OperatorMessageResponse {
  if (!isValidConversationMessage(value)) {
    return false;
  }
  const rec = value as unknown as Record<string, unknown>;
  return (
    typeof rec.created === "boolean" &&
    typeof rec.attributed_operator_id === "string" &&
    typeof rec.attributed_operator_name === "string"
  );
}

export function isValidConversationMessageListResponse(
  value: unknown,
): value is ConversationMessageListResponse {
  if (!isObjectRecord(value) || hasForbiddenSecretFields(value)) {
    return false;
  }
  return (
    Array.isArray(value.items) &&
    value.items.every(isValidConversationMessage) &&
    isNonNegativeInt(value.limit) &&
    value.limit >= 1 &&
    isNonNegativeInt(value.offset) &&
    isNonNegativeInt(value.total) &&
    typeof value.has_more === "boolean"
  );
}

export function isValidConversationNote(
  value: unknown,
): value is ConversationInternalNote {
  if (!isObjectRecord(value) || hasForbiddenSecretFields(value)) {
    return false;
  }
  return (
    typeof value.id === "string" &&
    value.id.length > 0 &&
    typeof value.conversation_id === "string" &&
    value.conversation_id.length > 0 &&
    typeof value.note === "string" &&
    isNullableString(value.author_label) &&
    typeof value.created_at === "string" &&
    typeof value.updated_at === "string"
  );
}

export function isValidConversationNoteListResponse(
  value: unknown,
): value is ConversationNoteListResponse {
  if (!isObjectRecord(value) || hasForbiddenSecretFields(value)) {
    return false;
  }
  return (
    Array.isArray(value.items) &&
    value.items.every(isValidConversationNote) &&
    isNonNegativeInt(value.limit) &&
    value.limit >= 1 &&
    isNonNegativeInt(value.offset) &&
    isNonNegativeInt(value.total) &&
    typeof value.has_more === "boolean"
  );
}

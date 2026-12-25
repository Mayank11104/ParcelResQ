/**
 * Operator Conversations Inbox type contracts.
 *
 * Security boundary:
 * - Contains ONLY operator-safe masked summary and thread types.
 * - `ConversationInternalNote` lives strictly in this operator module and is NEVER
 *   exported to or rendered inside customer-facing chat views.
 * - Customer PII (full phone numbers, raw house addresses) is excluded from list
 *   and context types; only masked strings are modeled.
 */

export type ConversationStatus =
  | "awaiting_customer"
  | "needs_attention"
  | "active"
  | "resolved"
  | "human_takeover";

export type ConversationFilterKey = "all" | ConversationStatus;

export type MessageSenderRole =
  | "customer"
  | "assistant"
  | "operator"
  | "system";

/**
 * Honest outbound/inbound message state.
 * Never includes fabricated read receipts until real provider read events exist.
 */
export type MessageDeliveryState =
  | "sending"
  | "sent"
  | "failed"
  | "received";

export type ConversationLanguageCode = "en" | "hi" | "hinglish" | "ta";

export interface ConversationSummary {
  id: string;
  awb: string;
  /** Masked display name, e.g. "A*** S***" */
  customerDisplayName: string;
  latestMessagePreview: string;
  status: ConversationStatus;
  language: ConversationLanguageCode;
  lastActivityAt: string | null;
  unreadCount: number;
  needsHumanReview: boolean;
}

export interface ConversationMessage {
  id: string;
  senderRole: MessageSenderRole;
  senderLabel: string;
  body: string;
  timestamp: string;
  deliveryState: MessageDeliveryState;
}

/**
 * Operator-only internal team note.
 * Kept structurally separate from customer-visible `ConversationMessage` items.
 */
export interface ConversationInternalNote {
  id: string;
  authorLabel: string;
  body: string;
  createdAt: string;
}

export interface ConversationShipmentContext {
  awb: string;
  deliveryStatus: string;
  ndrReasonCode: string;
  attemptNumber: number;
  paymentMode: string;
  codAmount: number;
  city: string;
  pincode: string;
  recoveryStatus: string;
  /** Masked contact string, e.g. "+91 ******4321" */
  customerContactMasked: string;
  /** Masked locality/street summary without raw apartment/house line */
  addressSummaryMasked: string;
  ndrCaseId?: string;
}

export interface ConversationDetail {
  summary: ConversationSummary;
  messages: ConversationMessage[];
  internalNotes: ConversationInternalNote[];
  shipmentContext: ConversationShipmentContext;
  automationPaused: boolean;
}

export type ConversationsViewStatus = "loading" | "unavailable" | "empty" | "ready";

export interface ConversationFilterState {
  status: ConversationFilterKey;
  searchQuery: string;
}

export interface ConversationsInboxData {
  status: ConversationsViewStatus;
  conversations: ConversationSummary[];
  selectedConversation: ConversationDetail | null;
  statusMessage?: string;
}

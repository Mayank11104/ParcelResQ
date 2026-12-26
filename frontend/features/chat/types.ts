/**
 * Customer-facing chat types.
 *
 * Security & privacy invariants:
 * - Strictly isolated from Operator Inbox models and private staff notes.
 * - Never includes customer phone numbers, full street addresses, or staff keys.
 * - Never includes fake "read" receipts.
 */

export type ChatLanguageCode = "en" | "hi" | "hinglish" | "ta";

export type CustomerJourneyId =
  | "confirm_delivery"
  | "reschedule_date"
  | "correct_address"
  | "cod_not_ready"
  | "opt_out"
  | "never_ordered"
  | "human_assistance";

export type ChatSenderRole = "customer" | "assistant" | "operator" | "system";

export type ChatMessageState =
  | "sending"
  | "sent"
  | "failed"
  | "received"
  | "persisted"
  | "accepted"
  | "delivered"
  | "read";

export interface CustomerPendingConfirmation {
  action_type: "reattempt" | "address" | "prepaid" | "rto";
  action_version: number;
  state_version: number;
  action_fingerprint: string;
  expires_at: string;
  summary_label: string;
  payload_summary: Record<string, unknown>;
}

export interface CustomerApiConversationContext {
  status: string;
  workflow_stage: string;
  preferred_language: ChatLanguageCode;
  human_takeover: boolean;
  expires_at: string;
  shipment: {
    reference_code: string;
    city_and_pincode: string;
    payment_summary: string;
    delivery_summary: string;
    next_attempt_summary?: string | null;
  } | null;
  pending_confirmation: CustomerPendingConfirmation | null;
}

export interface CustomerApiMessage {
  id: string;
  sender_role: ChatSenderRole;
  content: string;
  language: string | null;
  delivery_state: ChatMessageState;
  created_at: string;
}

export interface CustomerApiConfirmResult {
  outcome: "confirmed" | "pending_reconciliation" | "failed_escalated";
  message: string;
  workflow_stage: string;
  payment_link: string | null;
}

export interface CustomerChatMessage {
  id: string;
  senderRole: ChatSenderRole;
  senderLabel: string;
  body: string;
  timestamp: string;
  state: ChatMessageState;
}

export interface CustomerShipmentSummary {
  /** Shortened or reference shipment code safe for verified customer session */
  referenceCode: string;
  cityAndPincode: string;
  paymentSummary: string;
  deliverySummary: string;
}

export type CustomerChatViewStatus = "unavailable" | "loading" | "empty" | "ready";

export interface CustomerChatData {
  status: CustomerChatViewStatus;
  language: ChatLanguageCode;
  shipment?: CustomerShipmentSummary | null;
  messages: CustomerChatMessage[];
  statusMessage?: string;
}

export interface CustomerJourneyConfig {
  id: CustomerJourneyId;
  quickReplyLabel: string;
  title: string;
  guidanceText: string;
  sampleReplyText: string;
}

export interface CustomerChatLocaleCopy {
  code: ChatLanguageCode;
  nativeLabel: string;
  englishName: string;
  brandSubtitle: string;
  languageSelectorLabel: string;
  shipmentContextHeading: string;
  shipmentNotLinkedLabel: string;
  unavailableTitle: string;
  unavailableDescription: string;
  emptyThreadMessage: string;
  quickRepliesHeading: string;
  quickRepliesSubheading: string;
  quickRepliesDisabledNotice: string;
  journeyDetailsToggleLabel: string;
  composerLabel: string;
  composerPlaceholder: string;
  composerDisabledNotice: string;
  sendButtonLabel: string;
  roleLabels: Record<ChatSenderRole, string>;
  stateLabels: Record<ChatMessageState, string>;
  privacyNotice: string;
  journeys: readonly CustomerJourneyConfig[];
}

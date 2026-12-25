import {
  formatIstDateTime,
  formatLanguageLabel,
  formatNumber,
  formatReasonLabel,
  getBadgeToneClasses,
  type StatusTone,
} from "@/features/dashboard/formatters";
import {
  formatCodAmount,
  formatDeliveryStatus,
} from "@/features/ndr/formatters";
import type {
  ConversationStatus,
  MessageDeliveryState,
  MessageSenderRole,
} from "./types";

export {
  formatCodAmount,
  formatDeliveryStatus,
  formatIstDateTime,
  formatLanguageLabel,
  formatNumber,
  formatReasonLabel,
  getBadgeToneClasses,
};

export function getConversationStatusMeta(status: ConversationStatus): {
  label: string;
  tone: StatusTone;
} {
  switch (status) {
    case "awaiting_customer":
      return { label: "Awaiting Customer", tone: "butter" };
    case "needs_attention":
      return { label: "Needs Attention", tone: "coral" };
    case "active":
      return { label: "Active", tone: "lilac" };
    case "resolved":
      return { label: "Resolved", tone: "mint" };
    case "human_takeover":
      return { label: "Human Takeover", tone: "neutral" };
    default:
      return { label: "Active", tone: "neutral" };
  }
}

export function getRecoveryStatusLabel(status: string): string {
  const normalized = status.trim().toLowerCase();
  if (!normalized || normalized === "none" || normalized === "open") {
    return "No Recovery Action Yet";
  }
  switch (normalized) {
    case "reattempt_scheduled":
      return "Reattempt Scheduled";
    case "prepaid_pending":
      return "Prepaid Payment Pending";
    case "address_updated":
      return "Address Updated";
    case "closed":
    case "recovered":
      return "Closed";
    case "rto_confirmed":
      return "Return to Origin Confirmed";
    case "opted_out":
      return "Customer Opted Out";
    case "succeeded":
      return "Action Confirmed";
    case "failed":
      return "Action Failed";
    case "unknown_pending_reconciliation":
      return "Awaiting Confirmation";
    default:
      return formatReasonLabel(status);
  }
}

export function getMessageRoleLabel(role: MessageSenderRole): string {
  switch (role) {
    case "customer":
      return "Customer";
    case "assistant":
      return "Automated Assistant";
    case "operator":
      return "Support Agent";
    case "system":
      return "System Activity";
    default:
      return "Message";
  }
}

/**
 * Only return verified, non-fabricated delivery states for outbound messages.
 * Never returns "Read" or synthetic read receipts.
 */
export function getMessageDeliveryStateLabel(
  state: MessageDeliveryState,
): string | null {
  switch (state) {
    case "sending":
      return "Sending";
    case "sent":
      return "Sent";
    case "failed":
      return "Not Sent";
    case "received":
      return null;
    default:
      return null;
  }
}

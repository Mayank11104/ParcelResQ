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
    case "awaiting_operator":
      return { label: "Needs Attention", tone: "coral" };
    case "active":
      return { label: "Active", tone: "lilac" };
    case "resolved":
      return { label: "Resolved", tone: "mint" };
    default:
      return { label: "Active", tone: "neutral" };
  }
}

export function getTakeoverStatusMeta(
  humanTakeover: boolean,
  assignedOperator: string | null = null,
): {
  label: string;
  detailLabel: string;
  tone: StatusTone;
} {
  if (humanTakeover) {
    const cleanOperator = assignedOperator?.trim() || null;
    return {
      label: "Human Takeover",
      detailLabel: cleanOperator
        ? `Assigned to ${cleanOperator}`
        : "Automated Replies Paused",
      tone: "coral",
    };
  }

  return {
    label: "Automated Assistant",
    detailLabel: "Automated Assistant Active",
    tone: "neutral",
  };
}

export function formatConversationLanguage(
  language: string | null | undefined,
): string {
  if (!language || !language.trim()) {
    return "Not specified";
  }
  return formatLanguageLabel(language.trim());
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
 * Only returns honest, verified delivery state labels.
 * Never claims a persisted `sending` message is `Sent` or fabricates read receipts.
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

export function formatLastMessageTimestamp(
  isoTimestamp: string | null | undefined,
): string {
  if (!isoTimestamp || !isoTimestamp.trim()) {
    return "No messages yet";
  }
  return formatIstDateTime(isoTimestamp);
}

export function formatMaskedPhone(
  maskedPhone: string | null | undefined,
): string {
  const trimmed = maskedPhone?.trim() ?? "";
  return trimmed || "Not available";
}

export function formatAttemptNumber(
  attemptNo: number | null | undefined,
): string {
  if (typeof attemptNo === "number" && Number.isInteger(attemptNo) && attemptNo > 0) {
    return `Attempt #${attemptNo}`;
  }
  return "Attempt not recorded";
}

export function formatNullableReasonLabel(
  reasonCode: string | null | undefined,
): string {
  const trimmed = reasonCode?.trim() ?? "";
  return trimmed ? formatReasonLabel(trimmed) : "Reason not available";
}

export function formatShipmentLocation(
  city: string | null | undefined,
  pincode: string | null | undefined,
): string {
  const cleanCity = city?.trim() ?? "";
  const cleanPincode = pincode?.trim() ?? "";
  if (cleanCity && cleanPincode) {
    return `${cleanCity}, ${cleanPincode}`;
  }
  return cleanCity || cleanPincode || "Location unavailable";
}

export function getOptOutStatusMeta(optedOut: boolean): {
  label: string;
  tone: StatusTone;
} {
  if (optedOut) {
    return { label: "Opted Out of Outreach", tone: "coral" };
  }
  return { label: "Reachable for Updates", tone: "mint" };
}

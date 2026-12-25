export {
  formatIstDateTime,
  formatLanguageLabel,
  formatNumber,
  formatReasonLabel,
  getBadgeToneClasses,
  getNdrStatusMeta,
} from "@/features/dashboard/formatters";
import { formatNumber } from "@/features/dashboard/formatters";

export function formatCodAmount(
  paymentMode: string,
  codAmount: number,
  includeFullLabel = false,
): string {
  const normalizedMode = paymentMode.trim().toUpperCase();
  if (normalizedMode === "COD" || codAmount > 0) {
    const modeLabel =
      normalizedMode === "COD" && includeFullLabel
        ? "Cash on Delivery (COD)"
        : normalizedMode || (includeFullLabel ? "Cash on Delivery (COD)" : "COD");
    return `${modeLabel} · ₹${formatNumber(codAmount)}`;
  }
  return normalizedMode === "PREPAID" ? "Prepaid" : paymentMode || "Prepaid";
}

export function formatDeliveryStatus(status: string): string {
  const normalized = status.trim().toUpperCase();
  if (!normalized) {
    return "Unknown";
  }
  if (normalized === "NDR") {
    return "Failed Delivery";
  }
  if (normalized === "PREPAID_PENDING") {
    return "Prepaid Pending";
  }
  if (normalized === "REATTEMPT_SCHEDULED") {
    return "Reattempt Scheduled";
  }
  if (normalized === "RTO_CONFIRMED") {
    return "Return to Origin Confirmed";
  }
  return normalized
    .split("_")
    .filter(Boolean)
    .map((part) => part.charAt(0) + part.slice(1).toLowerCase())
    .join(" ");
}

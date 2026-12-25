export type StatusTone =
  | "neutral"
  | "mint"
  | "butter"
  | "lilac"
  | "coral"
  | "danger";

const REASON_LABELS: Record<string, string> = {
  CUSTOMER_NOT_REACHABLE: "Customer Not Reachable",
  ADDRESS_ISSUE: "Address Issue",
  FUTURE_DELIVERY_REQUESTED: "Future Delivery Requested",
  CUSTOMER_REFUSED: "Customer Refused",
  COD_NOT_READY: "Cash on Delivery (COD) Not Ready",
};

const OPERATION_TYPE_LABELS: Record<string, string> = {
  reattempt: "Reattempt Schedule",
  address: "Address Update",
  payment_mode: "Cash on Delivery (COD) to Prepaid",
  rto: "Return to Origin (RTO)",
  opt_out: "Customer Opt-Out",
};

const LANGUAGE_LABELS: Record<string, string> = {
  en: "English",
  hi: "Hindi",
  hinglish: "Hinglish",
  mr: "Marathi",
  ta: "Tamil",
  te: "Telugu",
  kn: "Kannada",
  bn: "Bengali",
  gu: "Gujarati",
  pa: "Punjabi",
};

export function formatNumber(value: number): string {
  return new Intl.NumberFormat("en-IN").format(value);
}

export function formatPercent(part: number, total: number): string {
  if (total <= 0) {
    return "0%";
  }
  const pct = (part / total) * 100;
  return pct >= 10 || pct === 0 ? `${pct.toFixed(0)}%` : `${pct.toFixed(1)}%`;
}

export function formatReasonLabel(code: string): string {
  if (REASON_LABELS[code]) {
    return REASON_LABELS[code];
  }
  return code
    .toLowerCase()
    .split("_")
    .filter(Boolean)
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(" ");
}

export function formatOperationTypeLabel(opType: string): string {
  if (OPERATION_TYPE_LABELS[opType]) {
    return OPERATION_TYPE_LABELS[opType];
  }
  return opType
    .toLowerCase()
    .split("_")
    .filter(Boolean)
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(" ");
}

export function formatLanguageLabel(language: string | null): string {
  if (!language) {
    return "Not Specified";
  }
  const normalized = language.trim().toLowerCase();
  if (!normalized) {
    return "Not Specified";
  }
  return LANGUAGE_LABELS[normalized] ?? language.toUpperCase();
}

export function getNdrStatusMeta(status: string): {
  label: string;
  tone: StatusTone;
} {
  switch (status.toLowerCase()) {
    case "open":
      return { label: "Open", tone: "butter" };
    case "reattempt_scheduled":
      return { label: "Reattempt Scheduled", tone: "lilac" };
    case "prepaid_pending":
      return { label: "Prepaid Pending", tone: "lilac" };
    case "closed":
      return { label: "Closed", tone: "mint" };
    case "rto_confirmed":
      return { label: "Return to Origin Confirmed", tone: "danger" };
    case "opted_out":
      return { label: "Opted Out", tone: "coral" };
    default:
      return {
        label: formatReasonLabel(status),
        tone: "neutral",
      };
  }
}

export function getOperationStatusMeta(status: string): {
  label: string;
  tone: StatusTone;
} {
  switch (status) {
    case "SUCCEEDED":
      return { label: "Confirmed", tone: "mint" };
    case "FAILED":
      return { label: "Failed", tone: "danger" };
    case "UNKNOWN_PENDING_RECONCILIATION":
      return { label: "Awaiting Confirmation", tone: "coral" };
    case "RECONCILING":
      return { label: "Checking Status", tone: "butter" };
    case "IN_PROGRESS":
      return { label: "In Progress", tone: "lilac" };
    case "PENDING":
      return { label: "Queued", tone: "neutral" };
    case "CANCELLED":
      return { label: "Cancelled", tone: "neutral" };
    default:
      return { label: formatReasonLabel(status), tone: "neutral" };
  }
}

export function getBadgeToneClasses(tone: StatusTone): string {
  switch (tone) {
    case "mint":
      return "border-text-accent/25 bg-mint/35 text-text-accent";
    case "butter":
      return "border-[#D9A726]/40 bg-butter/75 text-text-primary";
    case "lilac":
      return "border-[#8A70DB]/35 bg-lilac/40 text-text-primary";
    case "coral":
      return "border-[#D96846]/40 bg-coral/30 text-text-primary";
    case "danger":
      return "border-[#D64545]/40 bg-error/25 text-text-primary";
    case "neutral":
    default:
      return "border-border-default bg-bg-chip text-text-primary";
  }
}

export function formatIstDateTime(iso: string | null | undefined): string {
  if (!iso) {
    return "Unavailable";
  }
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) {
    return iso;
  }
  return `${new Intl.DateTimeFormat("en-IN", {
    timeZone: "Asia/Kolkata",
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    hour12: true,
  }).format(parsed)} IST`;
}

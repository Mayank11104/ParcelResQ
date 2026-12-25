import type { NdrFilterState } from "@/features/ndr/types";

export interface FilterOption {
  value: string;
  label: string;
}

export const NDR_STATUS_OPTIONS: FilterOption[] = [
  { value: "", label: "All Statuses" },
  { value: "open", label: "Open" },
  { value: "reattempt_scheduled", label: "Reattempt Scheduled" },
  { value: "prepaid_pending", label: "Prepaid Pending" },
  { value: "closed", label: "Closed" },
  { value: "rto_confirmed", label: "Return to Origin Confirmed" },
  { value: "opted_out", label: "Opted Out" },
];

export const NDR_REASON_OPTIONS: FilterOption[] = [
  { value: "", label: "All Reasons" },
  { value: "CUSTOMER_NOT_REACHABLE", label: "Customer Not Reachable" },
  { value: "ADDRESS_ISSUE", label: "Address Issue" },
  { value: "FUTURE_DELIVERY_REQUESTED", label: "Future Delivery Requested" },
  { value: "CUSTOMER_REFUSED", label: "Customer Refused" },
  { value: "COD_NOT_READY", label: "Cash on Delivery (COD) Not Ready" },
];

export const NDR_LANGUAGE_OPTIONS: FilterOption[] = [
  { value: "", label: "All Languages" },
  { value: "hi", label: "Hindi" },
  { value: "en", label: "English" },
  { value: "ta", label: "Tamil" },
  { value: "hinglish", label: "Hinglish" },
  { value: "null", label: "Not Specified" },
];

export const NDR_PER_PAGE_OPTIONS: number[] = [10, 20, 50];

export const DEFAULT_NDR_FILTERS: NdrFilterState = {
  awb: "",
  status: "",
  reasonCode: "",
  language: "",
  page: 1,
  perPage: 20,
};

export function parseNdrFiltersFromSearchParams(params: {
  get(name: string): string | null;
}): NdrFilterState {
  const rawPage = params.get("page")?.trim() ?? "";
  const page = /^\d+$/.test(rawPage)
    ? Math.max(1, Number.parseInt(rawPage, 10))
    : 1;

  const rawPerPage = params.get("per_page")?.trim() ?? "";
  const parsedPerPage = /^\d+$/.test(rawPerPage)
    ? Number.parseInt(rawPerPage, 10)
    : 20;
  const perPage = NDR_PER_PAGE_OPTIONS.includes(parsedPerPage)
    ? parsedPerPage
    : 20;

  return {
    awb: (params.get("awb") ?? "").trim(),
    status: (params.get("status") ?? "").trim(),
    reasonCode: (params.get("reason_code") ?? "").trim(),
    language: (params.get("language") ?? "").trim(),
    page,
    perPage,
  };
}

export function buildNdrQueryString(filters: NdrFilterState): string {
  const params = new URLSearchParams();
  if (filters.awb.trim()) {
    params.set("awb", filters.awb.trim());
  }
  if (filters.status.trim()) {
    params.set("status", filters.status.trim());
  }
  if (filters.reasonCode.trim()) {
    params.set("reason_code", filters.reasonCode.trim());
  }
  if (filters.language.trim()) {
    params.set("language", filters.language.trim());
  }
  params.set("page", String(Math.max(1, filters.page)));
  params.set("per_page", String(filters.perPage));
  return params.toString();
}

export function hasActiveNdrFilters(filters: NdrFilterState): boolean {
  return Boolean(
    filters.awb.trim() ||
      filters.status.trim() ||
      filters.reasonCode.trim() ||
      filters.language.trim(),
  );
}

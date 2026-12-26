import type {
  ConversationFilterKey,
  ConversationFilterState,
  ConversationSummary,
} from "./types";

export interface ConversationFilterOption {
  key: ConversationFilterKey;
  label: string;
}

export const CONVERSATION_FILTER_OPTIONS: readonly ConversationFilterOption[] = [
  { key: "all", label: "All Conversations" },
  { key: "active", label: "Active" },
  { key: "awaiting_operator", label: "Needs Attention" },
  { key: "awaiting_customer", label: "Awaiting Customer" },
  { key: "human_takeover", label: "Human Takeover" },
  { key: "resolved", label: "Resolved" },
] as const;

export const CONVERSATION_PER_PAGE_OPTIONS: readonly number[] = [
  10, 20, 50, 100,
] as const;

export const DEFAULT_PER_PAGE = 20;
export const MAX_PER_PAGE = 100;
export const MAX_AWB_FILTER_LENGTH = 64;

export const DEFAULT_CONVERSATION_FILTER_STATE: ConversationFilterState = {
  filter: "all",
  awb: "",
  page: 1,
  perPage: DEFAULT_PER_PAGE,
};

const VALID_FILTER_KEYS = new Set<string>(
  CONVERSATION_FILTER_OPTIONS.map((option) => option.key),
);

function clampPage(page: number): number {
  if (!Number.isFinite(page) || !Number.isInteger(page) || page < 1) {
    return 1;
  }
  return page;
}

function clampPerPage(perPage: number): number {
  if (!Number.isFinite(perPage) || !Number.isInteger(perPage)) {
    return DEFAULT_PER_PAGE;
  }
  return Math.min(MAX_PER_PAGE, Math.max(1, perPage));
}

export function normalizeAwbFilter(rawAwb: string): string {
  return rawAwb.trim();
}

export function isValidConversationFilterKey(
  value: string,
): value is ConversationFilterKey {
  return VALID_FILTER_KEYS.has(value);
}

/**
 * Serializes frontend filter state into exact FastAPI / BFF backend query parameters:
 * - all -> no status filter
 * - active -> status=active
 * - awaiting_operator -> status=awaiting_operator (UI: Needs Attention)
 * - awaiting_customer -> status=awaiting_customer
 * - human_takeover -> human_takeover=true
 * - resolved -> status=resolved
 */
export function buildConversationBackendQueryString(
  filters: ConversationFilterState,
): string {
  const params = new URLSearchParams();

  switch (filters.filter) {
    case "active":
    case "awaiting_operator":
    case "awaiting_customer":
    case "resolved":
      params.set("status", filters.filter);
      break;
    case "human_takeover":
      params.set("human_takeover", "true");
      break;
    case "all":
    default:
      break;
  }

  const trimmedAwb = normalizeAwbFilter(filters.awb);
  if (trimmedAwb.length > 0) {
    params.set("awb", trimmedAwb.slice(0, MAX_AWB_FILTER_LENGTH));
  }

  params.set("page", String(clampPage(filters.page)));
  params.set("per_page", String(clampPerPage(filters.perPage)));
  return params.toString();
}

/**
 * Serializes frontend filter state into stable URL search parameters for `/conversations`.
 */
export function buildConversationUrlQueryString(
  filters: ConversationFilterState,
): string {
  const params = new URLSearchParams();
  if (filters.filter !== "all") {
    params.set("filter", filters.filter);
  }
  const trimmedAwb = normalizeAwbFilter(filters.awb);
  if (trimmedAwb) {
    params.set("awb", trimmedAwb);
  }
  const safePage = clampPage(filters.page);
  if (safePage > 1) {
    params.set("page", String(safePage));
  }
  const safePerPage = clampPerPage(filters.perPage);
  if (safePerPage !== DEFAULT_PER_PAGE) {
    params.set("per_page", String(safePerPage));
  }
  return params.toString();
}

/**
 * Parses URL search parameters cleanly (supporting both UI `?filter=...` keys
 * and direct backend `?status=...` / `?human_takeover=true` params).
 */
export function parseConversationFiltersFromSearchParams(params: {
  get(name: string): string | null;
}): ConversationFilterState {
  const rawFilter = params.get("filter")?.trim() ?? "";
  const rawStatus = params.get("status")?.trim() ?? "";
  const rawTakeover = params.get("human_takeover")?.trim().toLowerCase() ?? "";

  let filter: ConversationFilterKey = "all";
  if (isValidConversationFilterKey(rawFilter)) {
    filter = rawFilter;
  } else if (rawTakeover === "true") {
    filter = "human_takeover";
  } else if (
    rawStatus !== "human_takeover" &&
    isValidConversationFilterKey(rawStatus)
  ) {
    filter = rawStatus;
  }

  const rawAwb = normalizeAwbFilter(params.get("awb") ?? "");
  const awb = rawAwb.slice(0, MAX_AWB_FILTER_LENGTH);

  const rawPage = params.get("page")?.trim() ?? "";
  const page = /^\d+$/.test(rawPage)
    ? clampPage(Number.parseInt(rawPage, 10))
    : 1;

  const rawPerPage = params.get("per_page")?.trim() ?? "";
  const parsedPerPage = /^\d+$/.test(rawPerPage)
    ? Number.parseInt(rawPerPage, 10)
    : DEFAULT_PER_PAGE;
  const perPage = clampPerPage(parsedPerPage);

  return {
    filter,
    awb,
    page,
    perPage,
  };
}

export function clearConversationFilters(
  perPage: number = DEFAULT_PER_PAGE,
): ConversationFilterState {
  return {
    filter: "all",
    awb: "",
    page: 1,
    perPage: clampPerPage(perPage),
  };
}

export function hasActiveConversationFilters(
  filters: ConversationFilterState,
): boolean {
  return (
    filters.filter !== "all" || normalizeAwbFilter(filters.awb).length > 0
  );
}

/**
 * Pure local filter helper for isolated UI fixture rendering only.
 * Mirrors backend semantics: exact AWB match (no fuzzy or partial matching)
 * and separate `human_takeover` boolean evaluation.
 */
export function filterConversationsExact(
  items: readonly ConversationSummary[],
  filters: Pick<ConversationFilterState, "filter" | "awb">,
): ConversationSummary[] {
  const exactAwb = normalizeAwbFilter(filters.awb).toLowerCase();

  return items.filter((item) => {
    if (filters.filter === "human_takeover") {
      if (!item.human_takeover) {
        return false;
      }
    } else if (filters.filter !== "all" && item.status !== filters.filter) {
      return false;
    }

    if (!exactAwb) {
      return true;
    }

    return item.awb.trim().toLowerCase() === exactAwb;
  });
}

export function countConversationsByFilter(
  items: readonly ConversationSummary[],
  key: ConversationFilterKey,
): number {
  if (key === "all") {
    return items.length;
  }
  if (key === "human_takeover") {
    return items.filter((item) => item.human_takeover).length;
  }
  return items.filter((item) => item.status === key).length;
}

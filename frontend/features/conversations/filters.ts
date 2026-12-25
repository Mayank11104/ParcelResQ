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
  { key: "awaiting_customer", label: "Awaiting Customer" },
  { key: "needs_attention", label: "Needs Attention" },
  { key: "active", label: "Active" },
  { key: "resolved", label: "Resolved" },
  { key: "human_takeover", label: "Human Takeover" },
] as const;

export const DEFAULT_CONVERSATION_FILTER_STATE: ConversationFilterState = {
  status: "all",
  searchQuery: "",
};

/**
 * Pure client filter helper used both for filtered fixture tests and future
 * loaded conversation collections. Matches AWB or masked customer display name
 * case-insensitively without modifying source items.
 */
export function filterConversations(
  items: readonly ConversationSummary[],
  filters: ConversationFilterState,
): ConversationSummary[] {
  const normalizedQuery = filters.searchQuery.trim().toLowerCase();

  return items.filter((item) => {
    if (filters.status !== "all" && item.status !== filters.status) {
      return false;
    }

    if (!normalizedQuery) {
      return true;
    }

    return (
      item.awb.toLowerCase().includes(normalizedQuery) ||
      item.customerDisplayName.toLowerCase().includes(normalizedQuery)
    );
  });
}

export function countConversationsByFilter(
  items: readonly ConversationSummary[],
  key: ConversationFilterKey,
): number {
  if (key === "all") {
    return items.length;
  }
  return items.filter((item) => item.status === key).length;
}

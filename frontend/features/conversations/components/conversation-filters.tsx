"use client";

import { Search, X } from "lucide-react";
import {
  CONVERSATION_FILTER_OPTIONS,
  countConversationsByFilter,
} from "../filters";
import type {
  ConversationFilterKey,
  ConversationFilterState,
  ConversationSummary,
} from "../types";

interface ConversationFiltersProps {
  filters: ConversationFilterState;
  conversations: readonly ConversationSummary[];
  hasLoadedConversations: boolean;
  onStatusChange: (status: ConversationFilterKey) => void;
  onSearchChange: (searchQuery: string) => void;
  onReset: () => void;
}

export function ConversationFilters({
  filters,
  conversations,
  hasLoadedConversations,
  onStatusChange,
  onSearchChange,
  onReset,
}: ConversationFiltersProps) {
  const hasActiveFilters =
    filters.status !== "all" || filters.searchQuery.trim().length > 0;

  return (
    <section
      aria-label="Conversation filters"
      className="rounded-lg border border-border-subtle bg-bg-card p-11 sm:p-13"
    >
      <div className="flex flex-col gap-9">
        <div className="flex flex-col gap-6 sm:flex-row sm:items-center sm:justify-between">
          <div className="relative min-w-0 flex-1 sm:max-w-[380px]">
            <label htmlFor="conversation-search" className="sr-only">
              Search by AWB number or customer name
            </label>
            <Search
              aria-hidden="true"
              className="pointer-events-none absolute left-9 top-1/2 h-11 w-11 -translate-y-1/2 text-text-tertiary"
            />
            <input
              id="conversation-search"
              type="search"
              value={filters.searchQuery}
              onChange={(event) => onSearchChange(event.target.value)}
              placeholder="Search by AWB or customer name"
              className="min-h-[44px] w-full rounded-md border border-border-default bg-bg-page pl-16 pr-16 text-sm text-text-primary placeholder:text-text-tertiary focus-visible:border-border-focus focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-border-focus"
            />
            {filters.searchQuery.length > 0 ? (
              <button
                type="button"
                onClick={() => onSearchChange("")}
                aria-label="Clear search query"
                className="absolute right-2 top-1/2 inline-flex min-h-[40px] min-w-[40px] -translate-y-1/2 items-center justify-center rounded-md text-text-secondary transition-colors hover:bg-bg-chip hover:text-text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-border-focus"
              >
                <X aria-hidden="true" className="h-9 w-9" />
              </button>
            ) : null}
          </div>

          {hasActiveFilters ? (
            <button
              type="button"
              onClick={onReset}
              className="inline-flex min-h-[44px] shrink-0 items-center justify-center gap-4 self-start rounded-md border border-border-default bg-bg-page px-9 text-xs font-medium text-text-primary transition-colors hover:bg-bg-chip focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-border-focus sm:self-auto"
            >
              <X aria-hidden="true" className="h-8 w-8 text-text-secondary" />
              <span>Clear Filters</span>
            </button>
          ) : null}
        </div>

        <div
          role="group"
          aria-label="Filter conversations by status"
          className="flex flex-wrap gap-4"
        >
          {CONVERSATION_FILTER_OPTIONS.map((option) => {
            const isSelected = filters.status === option.key;
            const count = countConversationsByFilter(conversations, option.key);

            return (
              <button
                key={option.key}
                type="button"
                aria-pressed={isSelected}
                onClick={() => onStatusChange(option.key)}
                className={`inline-flex min-h-[44px] items-center gap-4 rounded-pill border px-9 py-4 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-border-focus ${
                  isSelected
                    ? "border-text-accent/35 bg-mint/45 text-text-accent"
                    : "border-border-default bg-bg-panel/70 text-text-secondary hover:bg-bg-chip hover:text-text-primary"
                }`}
              >
                <span>{option.label}</span>
                {hasLoadedConversations ? (
                  <span
                    className={`rounded-pill px-4 py-1 text-[11px] font-semibold ${
                      isSelected
                        ? "bg-bg-card/85 text-text-accent"
                        : "bg-bg-card text-text-secondary"
                    }`}
                  >
                    {count}
                  </span>
                ) : null}
              </button>
            );
          })}
        </div>
      </div>
    </section>
  );
}

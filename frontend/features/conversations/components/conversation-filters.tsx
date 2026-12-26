"use client";

import { useState, type FormEvent } from "react";
import { RotateCcw, Search, X } from "lucide-react";
import {
  CONVERSATION_FILTER_OPTIONS,
  CONVERSATION_PER_PAGE_OPTIONS,
  MAX_AWB_FILTER_LENGTH,
  countConversationsByFilter,
  hasActiveConversationFilters,
  normalizeAwbFilter,
} from "../filters";
import type {
  ConversationFilterKey,
  ConversationFilterState,
  ConversationSummary,
} from "../types";

interface ConversationFiltersProps {
  filters: ConversationFilterState;
  conversations?: readonly ConversationSummary[];
  showFilterCounts?: boolean;
  disabled?: boolean;
  onApplyFilters: (next: ConversationFilterState) => void;
  onResetFilters: () => void;
}

export function ConversationFilters({
  filters,
  conversations = [],
  showFilterCounts = false,
  disabled = false,
  onApplyFilters,
  onResetFilters,
}: ConversationFiltersProps) {
  const [awbInput, setAwbInput] = useState(filters.awb);
  const activeFilters = hasActiveConversationFilters(filters);

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    onApplyFilters({
      ...filters,
      awb: normalizeAwbFilter(awbInput),
      page: 1,
    });
  }

  function handleSelectFilter(key: ConversationFilterKey) {
    onApplyFilters({
      ...filters,
      awb: normalizeAwbFilter(awbInput),
      filter: key,
      page: 1,
    });
  }

  function handleClearAwb() {
    setAwbInput("");
    if (filters.awb) {
      onApplyFilters({
        ...filters,
        awb: "",
        page: 1,
      });
    }
  }

  return (
    <section
      aria-label="Conversation filters"
      className="rounded-lg border border-border-subtle bg-bg-card p-11 sm:p-13"
    >
      <form onSubmit={handleSubmit} className="flex flex-col gap-9">
        <div className="flex flex-col gap-6 lg:flex-row lg:items-end lg:justify-between">
          <div className="min-w-0 flex-1 space-y-3 lg:max-w-[540px]">
            <label
              htmlFor="conversation-awb-search"
              className="block text-xs font-semibold uppercase tracking-wide text-text-secondary"
            >
              Exact AWB Search
            </label>
            <div className="flex flex-col gap-4 sm:flex-row">
              <div className="relative min-w-0 flex-1">
                <Search
                  aria-hidden="true"
                  className="pointer-events-none absolute left-9 top-1/2 h-11 w-11 -translate-y-1/2 text-text-tertiary"
                />
                <input
                  id="conversation-awb-search"
                  name="awb"
                  type="text"
                  value={awbInput}
                  onChange={(event) => setAwbInput(event.target.value)}
                  autoComplete="off"
                  spellCheck={false}
                  maxLength={MAX_AWB_FILTER_LENGTH}
                  disabled={disabled}
                  placeholder="Enter complete AWB number"
                  aria-describedby="conversation-awb-help"
                  className="min-h-[44px] w-full rounded-md border border-border-default bg-bg-page pl-16 pr-16 font-mono text-sm text-text-primary placeholder:font-sans placeholder:text-text-tertiary focus-visible:border-border-focus focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-border-focus disabled:cursor-not-allowed disabled:opacity-60"
                />
                {awbInput.length > 0 ? (
                  <button
                    type="button"
                    onClick={handleClearAwb}
                    disabled={disabled}
                    aria-label="Clear search query"
                    className="absolute right-0 top-1/2 inline-flex min-h-[44px] min-w-[44px] -translate-y-1/2 items-center justify-center rounded-md text-text-secondary transition-colors hover:bg-bg-chip hover:text-text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-border-focus disabled:opacity-50"
                  >
                    <X aria-hidden="true" className="h-9 w-9" />
                  </button>
                ) : null}
              </div>

              <button
                type="submit"
                disabled={disabled}
                className="inline-flex min-h-[44px] min-w-[44px] shrink-0 items-center justify-center rounded-md border border-border-strong bg-bg-card px-11 text-sm font-semibold text-text-primary transition-colors hover:bg-bg-strong focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-border-focus disabled:cursor-not-allowed disabled:opacity-60"
              >
                Search
              </button>
            </div>
            <p
              id="conversation-awb-help"
              className="text-xs text-text-secondary"
            >
              Exact AWB match only (partial or fuzzy matches are not supported).
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-6">
            <div className="flex items-center gap-4">
              <label
                htmlFor="conversation-per-page"
                className="text-xs font-semibold uppercase tracking-wide text-text-secondary"
              >
                Rows per Page
              </label>
              <select
                id="conversation-per-page"
                name="per_page"
                value={String(filters.perPage)}
                disabled={disabled}
                onChange={(event) =>
                  onApplyFilters({
                    ...filters,
                    awb: normalizeAwbFilter(awbInput),
                    perPage: Number.parseInt(event.target.value, 10) || 20,
                    page: 1,
                  })
                }
                className="min-h-[44px] rounded-md border border-border-default bg-bg-page px-7 text-sm text-text-primary focus-visible:border-border-focus focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-border-focus disabled:opacity-60"
              >
                {CONVERSATION_PER_PAGE_OPTIONS.map((size) => (
                  <option key={size} value={size}>
                    {size} per page
                  </option>
                ))}
              </select>
            </div>

            {activeFilters || awbInput.trim().length > 0 ? (
              <button
                type="button"
                onClick={() => {
                  setAwbInput("");
                  onResetFilters();
                }}
                disabled={disabled}
                className="inline-flex min-h-[44px] min-w-[44px] shrink-0 items-center justify-center gap-3 rounded-md border border-border-default bg-bg-page px-10 text-xs font-medium text-text-primary transition-colors hover:bg-bg-chip focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-border-focus disabled:opacity-60"
              >
                <RotateCcw aria-hidden="true" className="h-8 w-8 text-text-secondary" />
                <span>Clear Filters</span>
              </button>
            ) : null}
          </div>
        </div>

        <div
          role="group"
          aria-label="Filter conversations by status"
          className="flex flex-wrap gap-4 border-t border-border-subtle pt-9"
        >
          {CONVERSATION_FILTER_OPTIONS.map((option) => {
            const isSelected = filters.filter === option.key;
            const count = showFilterCounts
              ? countConversationsByFilter(conversations, option.key)
              : null;

            return (
              <button
                key={option.key}
                type="button"
                disabled={disabled}
                aria-pressed={isSelected}
                onClick={() => handleSelectFilter(option.key)}
                className={`inline-flex min-h-[44px] items-center gap-4 rounded-pill border px-9 py-4 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-border-focus disabled:cursor-not-allowed disabled:opacity-60 ${
                  isSelected
                    ? "border-text-accent/35 bg-mint/45 text-text-accent"
                    : "border-border-default bg-bg-panel/70 text-text-secondary hover:bg-bg-chip hover:text-text-primary"
                }`}
              >
                <span>{option.label}</span>
                {count !== null ? (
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
      </form>
    </section>
  );
}

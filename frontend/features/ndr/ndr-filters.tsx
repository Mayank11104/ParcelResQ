"use client";

import { useState, type FormEvent } from "react";
import { RotateCcw, Search } from "lucide-react";
import {
  NDR_LANGUAGE_OPTIONS,
  NDR_PER_PAGE_OPTIONS,
  NDR_REASON_OPTIONS,
  NDR_STATUS_OPTIONS,
  hasActiveNdrFilters,
} from "@/features/ndr/filters";
import type { NdrFilterState } from "@/features/ndr/types";

interface NdrFiltersProps {
  filters: NdrFilterState;
  disabled?: boolean;
  onApplyFilters: (next: NdrFilterState) => void;
  onResetFilters: () => void;
}

export function NdrFilters({
  filters,
  disabled = false,
  onApplyFilters,
  onResetFilters,
}: NdrFiltersProps) {
  const [awbInput, setAwbInput] = useState(filters.awb);

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    onApplyFilters({
      ...filters,
      awb: awbInput.trim(),
      page: 1,
    });
  };

  const activeFilters = hasActiveNdrFilters(filters);

  return (
    <section
      aria-label="Filter failed delivery cases"
      className="rounded-lg border border-border-subtle bg-bg-card p-11 sm:p-13"
    >
      <form onSubmit={handleSubmit} className="space-y-9">
        <div className="grid grid-cols-1 gap-7 sm:grid-cols-2 lg:grid-cols-5">
          {/* Exact-Match AWB Search */}
          <div className="space-y-3 sm:col-span-2 lg:col-span-2">
            <label
              htmlFor="ndr-awb-search"
              className="block text-xs font-semibold uppercase tracking-wide text-text-secondary"
            >
              Search by AWB Number
            </label>
            <div className="flex flex-col gap-4 sm:flex-row">
              <div className="relative min-w-0 flex-1">
                <Search
                  className="pointer-events-none absolute left-7 top-1/2 h-[15px] w-[15px] -translate-y-1/2 text-text-secondary"
                  aria-hidden="true"
                />
                <input
                  id="ndr-awb-search"
                  name="awb"
                  type="text"
                  value={awbInput}
                  onChange={(e) => setAwbInput(e.target.value)}
                  autoComplete="off"
                  spellCheck={false}
                  placeholder="Enter complete AWB number"
                  maxLength={64}
                  disabled={disabled}
                  className="min-h-[44px] w-full rounded-md border border-border-default bg-bg-page pl-15 pr-7 font-mono text-sm text-text-primary placeholder:font-sans placeholder:text-text-tertiary focus:border-border-focus focus:outline-none disabled:opacity-60"
                />
              </div>
              <button
                type="submit"
                disabled={disabled}
                className="inline-flex min-h-[44px] min-w-[44px] shrink-0 items-center justify-center rounded-md border border-border-strong bg-bg-card px-11 text-sm font-semibold text-text-primary transition-colors duration-instant hover:bg-bg-strong disabled:cursor-not-allowed disabled:opacity-60"
              >
                Search
              </button>
            </div>
            <p className="text-xs text-text-secondary">
              Enter the full AWB number to search (partial matches are not supported).
            </p>
          </div>

          {/* Status Filter */}
          <div className="space-y-3">
            <label
              htmlFor="ndr-status-filter"
              className="block text-xs font-semibold uppercase tracking-wide text-text-secondary"
            >
              Case Status
            </label>
            <select
              id="ndr-status-filter"
              name="status"
              value={filters.status}
              disabled={disabled}
              onChange={(e) =>
                onApplyFilters({
                  ...filters,
                  awb: awbInput.trim(),
                  status: e.target.value,
                  page: 1,
                })
              }
              className="min-h-[44px] w-full rounded-md border border-border-default bg-bg-page px-7 text-sm text-text-primary focus:border-border-focus focus:outline-none disabled:opacity-60"
            >
              {NDR_STATUS_OPTIONS.map((opt) => (
                <option key={opt.value || "all"} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </div>

          {/* Reason Filter */}
          <div className="space-y-3">
            <label
              htmlFor="ndr-reason-filter"
              className="block text-xs font-semibold uppercase tracking-wide text-text-secondary"
            >
              Failure Reason
            </label>
            <select
              id="ndr-reason-filter"
              name="reason_code"
              value={filters.reasonCode}
              disabled={disabled}
              onChange={(e) =>
                onApplyFilters({
                  ...filters,
                  awb: awbInput.trim(),
                  reasonCode: e.target.value,
                  page: 1,
                })
              }
              className="min-h-[44px] w-full rounded-md border border-border-default bg-bg-page px-7 text-sm text-text-primary focus:border-border-focus focus:outline-none disabled:opacity-60"
            >
              {NDR_REASON_OPTIONS.map((opt) => (
                <option key={opt.value || "all"} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </div>

          {/* Language Filter */}
          <div className="space-y-3">
            <label
              htmlFor="ndr-language-filter"
              className="block text-xs font-semibold uppercase tracking-wide text-text-secondary"
            >
              Customer Language
            </label>
            <select
              id="ndr-language-filter"
              name="language"
              value={filters.language}
              disabled={disabled}
              onChange={(e) =>
                onApplyFilters({
                  ...filters,
                  awb: awbInput.trim(),
                  language: e.target.value,
                  page: 1,
                })
              }
              className="min-h-[44px] w-full rounded-md border border-border-default bg-bg-page px-7 text-sm text-text-primary focus:border-border-focus focus:outline-none disabled:opacity-60"
            >
              {NDR_LANGUAGE_OPTIONS.map((opt) => (
                <option key={opt.value || "all"} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-6 border-t border-border-subtle pt-9">
          <div className="flex items-center gap-6">
            <label
              htmlFor="ndr-per-page"
              className="text-xs font-semibold uppercase tracking-wide text-text-secondary"
            >
              Rows per Page
            </label>
            <select
              id="ndr-per-page"
              name="per_page"
              value={String(filters.perPage)}
              disabled={disabled}
              onChange={(e) =>
                onApplyFilters({
                  ...filters,
                  awb: awbInput.trim(),
                  perPage: Number.parseInt(e.target.value, 10) || 20,
                  page: 1,
                })
              }
              className="min-h-[44px] rounded-md border border-border-default bg-bg-page px-7 text-sm text-text-primary focus:border-border-focus focus:outline-none disabled:opacity-60"
            >
              {NDR_PER_PAGE_OPTIONS.map((size) => (
                <option key={size} value={size}>
                  {size} per page
                </option>
              ))}
            </select>
          </div>

          <button
            type="button"
            onClick={onResetFilters}
            disabled={disabled || (!activeFilters && !awbInput.trim())}
            className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center gap-3 rounded-md border border-border-default bg-bg-page px-11 text-sm font-medium text-text-primary transition-colors duration-instant hover:bg-bg-strong disabled:cursor-not-allowed disabled:opacity-50"
          >
            <RotateCcw className="h-[14px] w-[14px]" aria-hidden="true" />
            <span>Clear Filters</span>
          </button>
        </div>
      </form>
    </section>
  );
}

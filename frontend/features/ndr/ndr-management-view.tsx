"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AlertCircle, PackageX, RefreshCw } from "lucide-react";
import {
  type ApiErrorBannerState,
  describeApiError,
} from "@/features/dashboard/api";
import type { DashboardPanelStatus } from "@/features/dashboard/types";
import { fetchNdrList } from "@/features/ndr/api";
import {
  DEFAULT_NDR_FILTERS,
  buildNdrQueryString,
  hasActiveNdrFilters,
  parseNdrFiltersFromSearchParams,
} from "@/features/ndr/filters";
import { formatNumber } from "@/features/ndr/formatters";
import { NdrFilters } from "@/features/ndr/ndr-filters";
import { NdrPagination } from "@/features/ndr/ndr-pagination";
import { NdrTable } from "@/features/ndr/ndr-table";
import type { NdrFilterState, NdrListResponse } from "@/features/ndr/types";

export function resolveNdrListStatus(options: {
  isLoading: boolean;
  data: NdrListResponse | null;
}): DashboardPanelStatus {
  if (options.isLoading && !options.data) {
    return "loading";
  }
  if (!options.data) {
    return "unavailable";
  }
  return options.data.items.length > 0 ? "ready" : "empty";
}

export function NdrManagementView() {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();

  const searchKey = searchParams.toString();
  const filters = useMemo(
    () => parseNdrFiltersFromSearchParams(new URLSearchParams(searchKey)),
    [searchKey],
  );

  const [data, setData] = useState<NdrListResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<ApiErrorBannerState | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const loadList = useCallback(async (targetFilters: NdrFilterState) => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    setLoading(true);
    try {
      const result = await fetchNdrList(targetFilters, controller.signal);
      if (controller.signal.aborted) {
        return;
      }
      setData(result);
      setError(null);
    } catch (err) {
      if (controller.signal.aborted) {
        return;
      }
      const described = describeApiError(
        err,
        "Operational data unavailable",
      );
      setData(null);
      setError(described);
    } finally {
      if (!controller.signal.aborted) {
        setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void loadList(filters);
    }, 0);
    return () => {
      window.clearTimeout(timer);
      abortRef.current?.abort();
    };
  }, [filters, loadList]);

  const navigateWithFilters = useCallback(
    (next: NdrFilterState) => {
      const nextQs = buildNdrQueryString(next);
      router.replace(`${pathname}?${nextQs}`, { scroll: false });
    },
    [pathname, router],
  );

  const handleResetFilters = useCallback(() => {
    navigateWithFilters(DEFAULT_NDR_FILTERS);
  }, [navigateWithFilters]);

  const handlePageChange = useCallback(
    (nextPage: number) => {
      navigateWithFilters({
        ...filters,
        page: Math.max(1, nextPage),
      });
    },
    [filters, navigateWithFilters],
  );

  const handleRetry = useCallback(() => {
    void loadList(filters);
  }, [filters, loadList]);

  const listStatus = resolveNdrListStatus({ isLoading: loading, data });
  const activeFilters = hasActiveNdrFilters(filters);

  let countPillText = "Status: Loading...";
  let countPillClasses =
    "border-border-default bg-bg-chip text-text-secondary";
  if (listStatus === "unavailable") {
    countPillText = "Operational Data: Unavailable";
    countPillClasses = "border-[#D64545]/40 bg-error/25 text-text-primary";
  } else if (data !== null) {
    countPillText = `${formatNumber(data.total)} ${data.total === 1 ? "case" : "cases"}`;
    countPillClasses = "border-text-accent/25 bg-mint/35 text-text-accent";
  }

  return (
    <div className="space-y-11">
      {/* Header Banner */}
      <section className="rounded-lg border border-border-subtle bg-bg-card p-11 sm:p-13">
        <div className="flex flex-col gap-9 sm:flex-row sm:items-center sm:justify-between">
          <div className="min-w-0 space-y-3">
            <div className="flex flex-wrap items-center gap-6">
              <span
                className={`inline-flex items-center gap-3 rounded-pill border px-9 py-3 text-xs font-semibold tabular-nums ${countPillClasses}`}
              >
                <PackageX className="h-[14px] w-[14px]" aria-hidden="true" />
                <span>{countPillText}</span>
              </span>
              {filters.awb ? (
                <span className="inline-flex items-center rounded-pill border border-border-default bg-bg-panel px-9 py-3 font-mono text-xs font-medium text-text-primary">
                  AWB: {filters.awb}
                </span>
              ) : null}
            </div>

            <div className="space-y-2">
              <h2 className="text-3xl font-semibold tracking-tight text-text-primary sm:text-4xl">
                Failed Delivery Cases
              </h2>
              <p className="max-w-[70ch] text-sm leading-body text-text-secondary sm:text-md">
                Browse failed deliveries, search by exact AWB number, or filter by status, reason, and customer language.
              </p>
            </div>
          </div>

          <button
            type="button"
            onClick={handleRetry}
            disabled={loading}
            className="inline-flex min-h-[44px] min-w-[44px] shrink-0 items-center justify-center gap-4 rounded-md border border-border-default bg-bg-card px-11 text-sm font-semibold text-text-primary transition-colors duration-instant hover:bg-bg-strong disabled:cursor-not-allowed disabled:opacity-60"
          >
            <RefreshCw
              className={`h-[16px] w-[16px] text-text-accent ${loading ? "animate-spin" : ""}`}
              aria-hidden="true"
            />
            <span>{loading ? "Loading..." : "Refresh"}</span>
          </button>
        </div>
      </section>

      {/* Error Alert Banner */}
      {error ? (
        <div
          role="alert"
          className="flex flex-col gap-7 rounded-lg border border-[#D64545]/40 bg-error/15 p-11 sm:flex-row sm:items-center sm:justify-between sm:p-13"
        >
          <div className="flex min-w-0 items-start gap-6">
            <AlertCircle
              className="mt-1 h-[20px] w-[20px] shrink-0 text-[#991B1B]"
              aria-hidden="true"
            />
            <div className="min-w-0 space-y-2">
              <p className="text-md font-semibold text-text-primary">
                {error.title}
              </p>
              <p className="text-sm text-text-primary/85 break-words">
                {error.message}
              </p>
              {error.retryAfterSeconds !== undefined ? (
                <p className="text-xs font-medium text-text-primary">
                  Recommended wait: about {error.retryAfterSeconds}s before trying again.
                </p>
              ) : null}
            </div>
          </div>

          <button
            type="button"
            onClick={handleRetry}
            disabled={loading}
            className="inline-flex min-h-[44px] min-w-[44px] shrink-0 items-center justify-center rounded-md border border-border-strong bg-bg-card px-11 text-sm font-semibold text-text-primary transition-colors duration-instant hover:bg-bg-strong disabled:opacity-60"
          >
            Try Again
          </button>
        </div>
      ) : null}

      {/* Filter & Exact AWB Search Controls */}
      <NdrFilters
        key={filters.awb}
        filters={filters}
        disabled={loading}
        onApplyFilters={navigateWithFilters}
        onResetFilters={handleResetFilters}
      />

      {/* NDR Cases Table / Mobile Cards */}
      <NdrTable
        status={listStatus}
        items={data?.items ?? []}
        hasActiveFilters={activeFilters}
        onClearFilters={handleResetFilters}
        onRetry={handleRetry}
      />

      {/* Pagination */}
      {listStatus === "ready" && data ? (
        <NdrPagination
          page={data.page}
          perPage={data.per_page}
          total={data.total}
          totalPages={data.total_pages}
          disabled={loading}
          onPageChange={handlePageChange}
        />
      ) : null}
    </div>
  );
}

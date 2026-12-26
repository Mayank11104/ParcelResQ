"use client";

import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AlertCircle, MessagesSquare, RefreshCw } from "lucide-react";
import {
  type ConversationErrorBannerState,
  describeConversationError,
  fetchConversations,
} from "./api";
import { ConversationFilters } from "./components/conversation-filters";
import { ConversationList } from "./components/conversation-list";
import { ConversationPagination } from "./components/conversation-pagination";
import { ConversationThread } from "./components/conversation-thread";
import { ShipmentContextPanel } from "./components/shipment-context-panel";
import { TakeoverControls } from "./components/takeover-controls";
import {
  DEFAULT_CONVERSATION_FILTER_STATE,
  buildConversationUrlQueryString,
  clearConversationFilters,
  filterConversationsExact,
  hasActiveConversationFilters,
  parseConversationFiltersFromSearchParams,
} from "./filters";
import { formatNumber } from "./formatters";
import type {
  ConversationFilterState,
  ConversationListResponse,
  ConversationThreadBundle,
  ConversationsInboxData,
  ConversationsViewStatus,
} from "./types";

interface ConversationsInboxViewProps {
  /** Provided only in isolated component/fixture tests; live page leaves undefined. */
  initialData?: ConversationsInboxData;
  detailsById?: Readonly<Record<string, ConversationThreadBundle>>;
}

export function resolveInboxViewStatus(options: {
  isLoading: boolean;
  data: ConversationListResponse | null;
}): ConversationsViewStatus {
  if (options.isLoading && !options.data) {
    return "loading";
  }
  if (!options.data) {
    return "unavailable";
  }
  return options.data.items.length > 0 ? "ready" : "empty";
}

function FixtureConversationsInboxView({
  initialData,
  detailsById,
}: {
  initialData: ConversationsInboxData;
  detailsById?: Readonly<Record<string, ConversationThreadBundle>>;
}) {
  const [filters, setFilters] = useState<ConversationFilterState>(
    DEFAULT_CONVERSATION_FILTER_STATE,
  );
  const [selectedId, setSelectedId] = useState<string | null>(
    initialData.selectedConversation?.detail.id ??
      initialData.conversations[0]?.id ??
      null,
  );

  const filteredConversations = filterConversationsExact(
    initialData.conversations,
    filters,
  );
  const hasActiveFilters = hasActiveConversationFilters(filters);

  const activeConversation =
    selectedId && detailsById?.[selectedId]
      ? detailsById[selectedId]
      : initialData.selectedConversation &&
          (!selectedId ||
            initialData.selectedConversation.detail.id === selectedId)
        ? initialData.selectedConversation
        : null;

  return (
    <div className="space-y-10">
      <section className="rounded-lg border border-border-subtle bg-bg-card p-11 sm:p-13">
        <div className="flex flex-wrap items-start justify-between gap-6">
          <div className="flex items-start gap-6">
            <span className="inline-flex h-15 w-15 shrink-0 items-center justify-center rounded-md bg-bg-chip text-text-accent">
              <MessagesSquare aria-hidden="true" className="h-11 w-11" />
            </span>
            <div className="min-w-0 space-y-2">
              <h2 className="text-2xl font-semibold tracking-tight text-text-primary sm:text-3xl">
                Customer Conversations
              </h2>
              <p className="max-w-[65ch] text-sm leading-body text-text-secondary">
                Monitor multilingual delivery support threads, inspect parcel context, and handle escalations when human assistance is requested.
              </p>
            </div>
          </div>

          <span className="inline-flex shrink-0 items-center rounded-pill border border-border-default bg-bg-panel px-8 py-3 text-xs font-medium text-text-secondary">
            {initialData.status === "ready"
              ? `${initialData.conversations.length} Active Queue`
              : "Messaging Not Connected"}
          </span>
        </div>
      </section>

      <ConversationFilters
        key={`fixture-${filters.awb}`}
        filters={filters}
        conversations={initialData.conversations}
        showFilterCounts={initialData.status === "ready"}
        onApplyFilters={setFilters}
        onResetFilters={() => setFilters(clearConversationFilters())}
      />

      <div className="grid grid-cols-1 gap-10 lg:grid-cols-12">
        <div className="min-w-0 lg:col-span-4">
          <ConversationList
            status={initialData.status}
            conversations={filteredConversations}
            selectedId={activeConversation?.detail.id ?? selectedId}
            hasActiveFilters={hasActiveFilters}
            statusMessage={initialData.statusMessage}
            onSelectConversation={detailsById ? setSelectedId : undefined}
            onClearFilters={() => setFilters(clearConversationFilters())}
          />
        </div>

        <div className="flex min-w-0 flex-col gap-10 lg:col-span-5">
          <ConversationThread
            status={initialData.status}
            conversation={activeConversation}
            statusMessage={initialData.statusMessage}
          />
          <TakeoverControls
            internalNotes={activeConversation?.internal_notes ?? []}
            hasConversation={Boolean(activeConversation)}
          />
        </div>

        <div className="min-w-0 lg:col-span-3">
          <ShipmentContextPanel
            context={activeConversation?.detail.shipment_context ?? null}
            ndrCaseId={activeConversation?.detail.ndr_case_id ?? null}
          />
        </div>
      </div>
    </div>
  );
}

function LiveConversationsInboxView() {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();

  const searchKey = searchParams.toString();
  const filters = useMemo(
    () => parseConversationFiltersFromSearchParams(new URLSearchParams(searchKey)),
    [searchKey],
  );

  const [data, setData] = useState<ConversationListResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<ConversationErrorBannerState | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const requestSeqRef = useRef(0);

  const loadConversations = useCallback(
    async (targetFilters: ConversationFilterState) => {
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;
      const seq = ++requestSeqRef.current;

      setLoading(true);
      try {
        const result = await fetchConversations(targetFilters, {
          signal: controller.signal,
        });
        if (controller.signal.aborted || seq !== requestSeqRef.current) {
          return;
        }
        setData(result);
        setError(null);
      } catch (err) {
        if (controller.signal.aborted || seq !== requestSeqRef.current) {
          return;
        }
        const described = describeConversationError(
          err,
          "Customer conversations unavailable",
        );
        setData(null);
        setError(described);
        if (described.requiresSignIn) {
          router.replace("/login");
          router.refresh();
        }
      } finally {
        if (!controller.signal.aborted && seq === requestSeqRef.current) {
          setLoading(false);
        }
      }
    },
    [router],
  );

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void loadConversations(filters);
    }, 0);
    return () => {
      window.clearTimeout(timer);
      abortRef.current?.abort();
    };
  }, [filters, loadConversations]);

  const navigateWithFilters = useCallback(
    (next: ConversationFilterState) => {
      const qs = buildConversationUrlQueryString(next);
      router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
    },
    [pathname, router],
  );

  const handleResetFilters = useCallback(() => {
    navigateWithFilters(clearConversationFilters(filters.perPage));
  }, [filters.perPage, navigateWithFilters]);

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
    void loadConversations(filters);
  }, [filters, loadConversations]);

  const listStatus = resolveInboxViewStatus({ isLoading: loading, data });
  const activeFilters = hasActiveConversationFilters(filters);

  let statusBadgeText = "Status: Loading...";
  let statusBadgeClasses =
    "border-border-default bg-bg-chip text-text-secondary";
  if (listStatus === "unavailable") {
    statusBadgeText = error?.requiresSignIn
      ? "Session Expired"
      : "Conversations Unavailable";
    statusBadgeClasses = "border-[#D64545]/40 bg-error/25 text-text-primary";
  } else if (data !== null) {
    statusBadgeText = `${formatNumber(data.total)} ${data.total === 1 ? "conversation" : "conversations"}`;
    statusBadgeClasses = "border-text-accent/25 bg-mint/35 text-text-accent";
  }

  return (
    <div className="space-y-10">
      <section className="rounded-lg border border-border-subtle bg-bg-card p-11 sm:p-13">
        <div className="flex flex-col gap-7 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex min-w-0 items-start gap-6">
            <span className="inline-flex h-15 w-15 shrink-0 items-center justify-center rounded-md bg-bg-chip text-text-accent">
              <MessagesSquare aria-hidden="true" className="h-11 w-11" />
            </span>
            <div className="min-w-0 space-y-2">
              <div className="flex flex-wrap items-center gap-4">
                <h2 className="text-2xl font-semibold tracking-tight text-text-primary sm:text-3xl">
                  Customer Conversations
                </h2>
                <span
                  className={`inline-flex items-center rounded-pill border px-8 py-2 text-xs font-semibold tabular-nums ${statusBadgeClasses}`}
                >
                  {statusBadgeText}
                </span>
                {filters.awb ? (
                  <span className="inline-flex items-center rounded-pill border border-border-default bg-bg-panel px-7 py-2 font-mono text-xs font-medium text-text-primary break-all">
                    AWB: {filters.awb}
                  </span>
                ) : null}
              </div>
              <p className="max-w-[65ch] text-sm leading-body text-text-secondary">
                Browse tenant delivery support conversations, inspect customer threads and internal notes, and review masked parcel context.
              </p>
            </div>
          </div>

          <button
            type="button"
            onClick={handleRetry}
            disabled={loading}
            className="inline-flex min-h-[44px] min-w-[44px] shrink-0 items-center justify-center gap-4 self-start rounded-md border border-border-default bg-bg-card px-11 text-sm font-semibold text-text-primary transition-colors duration-instant hover:bg-bg-strong disabled:cursor-not-allowed disabled:opacity-60 sm:self-auto"
          >
            <RefreshCw
              className={`h-[16px] w-[16px] text-text-accent ${loading ? "animate-spin motion-reduce:animate-none" : ""}`}
              aria-hidden="true"
            />
            <span>{loading ? "Loading..." : "Refresh"}</span>
          </button>
        </div>
      </section>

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
            </div>
          </div>

          <div className="flex flex-wrap gap-4">
            {error.requiresSignIn ? (
              <Link
                href="/login"
                className="inline-flex min-h-[44px] shrink-0 items-center justify-center rounded-md bg-bg-dark px-11 text-sm font-semibold text-text-inverse transition-colors hover:bg-text-accent"
              >
                Sign in again
              </Link>
            ) : (
              <button
                type="button"
                onClick={handleRetry}
                disabled={loading}
                className="inline-flex min-h-[44px] min-w-[44px] shrink-0 items-center justify-center rounded-md border border-border-strong bg-bg-card px-11 text-sm font-semibold text-text-primary transition-colors duration-instant hover:bg-bg-strong disabled:opacity-60"
              >
                Try Again
              </button>
            )}
          </div>
        </div>
      ) : null}

      <ConversationFilters
        key={filters.awb}
        filters={filters}
        disabled={loading}
        onApplyFilters={navigateWithFilters}
        onResetFilters={handleResetFilters}
      />

      <ConversationList
        status={listStatus}
        conversations={data?.items ?? []}
        selectedId={null}
        hasActiveFilters={activeFilters}
        totalCount={data?.total ?? null}
        statusMessage={error?.message}
        requiresSignIn={error?.requiresSignIn ?? false}
        onClearFilters={handleResetFilters}
        onRetry={handleRetry}
      />

      {listStatus === "ready" && data ? (
        <ConversationPagination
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

export function ConversationsInboxView({
  initialData,
  detailsById,
}: ConversationsInboxViewProps) {
  if (initialData !== undefined) {
    return (
      <FixtureConversationsInboxView
        initialData={initialData}
        detailsById={detailsById}
      />
    );
  }
  return <LiveConversationsInboxView />;
}

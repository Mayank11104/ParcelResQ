"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { AlertCircle, ArrowLeft, RefreshCw } from "lucide-react";
import {
  type ApiErrorBannerState,
  describeApiError,
} from "@/features/dashboard/api";
import { fetchNdrDetail } from "@/features/ndr/api";
import { NdrDetailContent } from "@/features/ndr/ndr-detail-content";
import type { NdrCaseDetail } from "@/features/ndr/types";

interface NdrDetailViewProps {
  caseId: string;
}

export function NdrDetailView({ caseId }: NdrDetailViewProps) {
  const [detail, setDetail] = useState<NdrCaseDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<ApiErrorBannerState | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const loadDetail = useCallback(async () => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    setLoading(true);
    try {
      const result = await fetchNdrDetail(caseId, controller.signal);
      if (controller.signal.aborted) {
        return;
      }
      setDetail(result);
      setError(null);
    } catch (err) {
      if (controller.signal.aborted) {
        return;
      }
      setDetail(null);
      setError(
        describeApiError(err, "Operational data unavailable"),
      );
    } finally {
      if (!controller.signal.aborted) {
        setLoading(false);
      }
    }
  }, [caseId]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void loadDetail();
    }, 0);
    return () => {
      window.clearTimeout(timer);
      abortRef.current?.abort();
    };
  }, [loadDetail]);

  return (
    <div className="space-y-11">
      <div className="flex flex-wrap items-center justify-between gap-6">
        <Link
          href="/ndr"
          className="inline-flex min-h-[44px] items-center gap-3 rounded-md border border-border-default bg-bg-card px-11 text-sm font-medium text-text-primary transition-colors duration-instant hover:bg-bg-strong"
        >
          <ArrowLeft className="h-[15px] w-[15px]" aria-hidden="true" />
          <span>Back to Cases</span>
        </Link>

        <button
          type="button"
          onClick={() => void loadDetail()}
          disabled={loading}
          className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center gap-3 rounded-md border border-border-default bg-bg-card px-11 text-sm font-semibold text-text-primary transition-colors duration-instant hover:bg-bg-strong disabled:cursor-not-allowed disabled:opacity-60"
        >
          <RefreshCw
            className={`h-[15px] w-[15px] text-text-accent ${loading ? "animate-spin" : ""}`}
            aria-hidden="true"
          />
          <span>{loading ? "Refreshing..." : "Refresh"}</span>
        </button>
      </div>

      {loading && !detail ? (
        <div className="space-y-11" aria-label="Loading delivery case details">
          <div className="h-[140px] w-full animate-pulse rounded-lg border border-border-subtle bg-bg-card" />
          <div className="grid grid-cols-1 gap-11 xl:grid-cols-2">
            <div className="h-[260px] w-full animate-pulse rounded-lg border border-border-subtle bg-bg-card" />
            <div className="h-[260px] w-full animate-pulse rounded-lg border border-border-subtle bg-bg-card" />
          </div>
        </div>
      ) : error && !detail ? (
        <section
          role="alert"
          className="rounded-lg border border-[#D64545]/40 bg-error/15 p-13 text-center"
        >
          <div className="mx-auto flex max-w-[52ch] flex-col items-center gap-6">
            <AlertCircle
              className="h-[26px] w-[26px] text-[#991B1B]"
              aria-hidden="true"
            />
            <div className="space-y-3">
              <h2 className="text-2xl font-semibold text-text-primary">
                {error.title}
              </h2>
              <p className="text-sm text-text-primary/85 break-words">
                {error.message}
              </p>
              {error.retryAfterSeconds !== undefined ? (
                <p className="text-xs font-medium text-text-primary">
                  Recommended wait: about {error.retryAfterSeconds}s before trying again.
                </p>
              ) : null}
            </div>

            <div className="flex flex-wrap justify-center gap-6">
              {error.code !== "INVALID_CASE_ID" &&
              error.code !== "BACKEND_NOT_FOUND" ? (
                <button
                  type="button"
                  onClick={() => void loadDetail()}
                  className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-md border border-border-strong bg-bg-card px-11 text-sm font-semibold text-text-primary transition-colors duration-instant hover:bg-bg-strong"
                >
                  Try Again
                </button>
              ) : null}
              <Link
                href="/ndr"
                className="inline-flex min-h-[44px] items-center justify-center rounded-md border border-border-default bg-bg-card px-11 text-sm font-medium text-text-primary transition-colors duration-instant hover:bg-bg-strong"
              >
                Back to Cases
              </Link>
            </div>
          </div>
        </section>
      ) : detail ? (
        <NdrDetailContent detail={detail} />
      ) : null}
    </div>
  );
}

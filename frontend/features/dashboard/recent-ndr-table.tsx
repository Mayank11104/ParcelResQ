import Link from "next/link";
import { AlertCircle, ArrowUpRight } from "lucide-react";
import {
  formatIstDateTime,
  formatLanguageLabel,
  formatReasonLabel,
  getBadgeToneClasses,
  getNdrStatusMeta,
} from "@/features/dashboard/formatters";
import type {
  DashboardPanelStatus,
  RecentNdrActivityItem,
} from "@/features/dashboard/types";

interface RecentNdrTableProps {
  status: DashboardPanelStatus;
  items: RecentNdrActivityItem[];
  onRetry?: () => void;
}

export function RecentNdrTable({
  status,
  items,
  onRetry,
}: RecentNdrTableProps) {
  return (
    <section
      aria-labelledby="recent-ndr-heading"
      className="flex flex-col rounded-lg border border-border-subtle bg-bg-card"
    >
      <div className="flex flex-wrap items-center justify-between gap-6 border-b border-border-subtle p-11 sm:px-13 sm:py-11">
        <div className="min-w-0 space-y-2">
          <h2
            id="recent-ndr-heading"
            className="text-xl font-semibold text-text-primary sm:text-2xl"
          >
            Recent Delivery Issues
          </h2>
          <p className="text-sm text-text-secondary">
            Most recent failed delivery attempts.
          </p>
        </div>

        <Link
          href="/ndr"
          className="inline-flex min-h-[44px] items-center gap-3 rounded-md border border-border-default bg-bg-page px-9 text-sm font-medium text-text-primary transition-colors duration-instant hover:bg-bg-strong"
        >
          <span>View all cases</span>
          <ArrowUpRight className="h-[15px] w-[15px]" aria-hidden="true" />
        </Link>
      </div>

      {status === "loading" ? (
        <div className="space-y-7 p-11 sm:p-13" aria-label="Loading recent delivery issues">
          {[1, 2, 3, 4].map((row) => (
            <div
              key={row}
              className="h-[38px] w-full animate-pulse rounded-md bg-bg-panel"
            />
          ))}
        </div>
      ) : status === "unavailable" ? (
        <div className="p-13 text-center">
          <div className="mx-auto flex max-w-[44ch] flex-col items-center gap-4">
            <AlertCircle
              className="h-[20px] w-[20px] text-[#991B1B]"
              aria-hidden="true"
            />
            <p className="text-md font-semibold text-text-primary">
              Recent delivery issues unavailable
            </p>
            <p className="text-sm text-text-secondary">
              We couldn&apos;t load recent delivery issues right now. Please try refreshing.
            </p>
            {onRetry ? (
              <button
                type="button"
                onClick={onRetry}
                className="mt-4 inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-md border border-border-default bg-bg-page px-11 text-sm font-semibold text-text-primary transition-colors duration-instant hover:bg-bg-strong"
              >
                Try Again
              </button>
            ) : null}
          </div>
        </div>
      ) : status === "empty" || items.length === 0 ? (
        <div className="p-13 text-center">
          <p className="text-md font-medium text-text-primary">
            No delivery issues found
          </p>
          <p className="mt-3 text-sm text-text-secondary">
            Failed delivery attempts will appear here as soon as they are reported.
          </p>
        </div>
      ) : (
        <>
          {/* Mobile stacked view */}
          <ul className="divide-y divide-border-subtle md:hidden">
            {items.map((item) => {
              const statusMeta = getNdrStatusMeta(item.ndr_status);
              return (
                <li key={item.id} className="space-y-6 p-11">
                  <div className="flex flex-wrap items-start justify-between gap-4">
                    <div className="min-w-0">
                      <p className="font-mono text-md font-semibold text-text-primary break-all">
                        {item.awb}
                      </p>
                      <p className="text-xs text-text-secondary">
                        Case {item.ndr_id} · Attempt {item.attempt_no}
                      </p>
                    </div>
                    <span
                      className={`inline-flex shrink-0 items-center rounded-pill border px-7 py-2 text-xs font-medium ${getBadgeToneClasses(statusMeta.tone)}`}
                    >
                      {statusMeta.label}
                    </span>
                  </div>

                  <dl className="grid grid-cols-2 gap-x-6 gap-y-4 text-xs">
                    <div>
                      <dt className="text-text-tertiary">Reason</dt>
                      <dd className="font-medium text-text-primary">
                        {formatReasonLabel(item.reason_code)}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-text-tertiary">Language</dt>
                      <dd className="font-medium text-text-primary">
                        {formatLanguageLabel(item.preferred_language)}
                      </dd>
                    </div>
                    <div className="col-span-2">
                      <dt className="text-text-tertiary">Attempt Time</dt>
                      <dd className="font-medium tabular-nums text-text-primary">
                        {formatIstDateTime(item.attempted_at)}
                      </dd>
                    </div>
                  </dl>

                  <Link
                    href={`/ndr?awb=${encodeURIComponent(item.awb)}`}
                    className="inline-flex min-h-[44px] w-full items-center justify-center gap-3 rounded-md border border-border-subtle bg-bg-page px-9 text-sm font-medium text-text-accent transition-colors duration-instant hover:border-border-default hover:bg-bg-strong"
                  >
                    <span>View Case</span>
                    <ArrowUpRight className="h-[14px] w-[14px]" aria-hidden="true" />
                  </Link>
                </li>
              );
            })}
          </ul>

          {/* Tablet/desktop table view */}
          <div className="hidden overflow-x-auto md:block">
            <table className="w-full min-w-[640px] border-collapse text-left text-sm">
              <thead>
                <tr className="border-b border-border-subtle bg-bg-page text-xs font-semibold uppercase tracking-wide text-text-secondary">
                  <th scope="col" className="px-11 py-7">
                    AWB & Case Ref
                  </th>
                  <th scope="col" className="px-11 py-7">
                    Reason
                  </th>
                  <th scope="col" className="px-11 py-7">
                    Status
                  </th>
                  <th scope="col" className="px-11 py-7">
                    Language
                  </th>
                  <th scope="col" className="px-11 py-7">
                    Attempt Time
                  </th>
                  <th scope="col" className="px-11 py-7 text-right">
                    Action
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border-subtle">
                {items.map((item) => {
                  const statusMeta = getNdrStatusMeta(item.ndr_status);
                  return (
                    <tr
                      key={item.id}
                      className="transition-colors duration-instant hover:bg-bg-page/70"
                    >
                      <td className="px-11 py-8 align-top">
                        <div className="font-mono text-md font-semibold text-text-primary">
                          {item.awb}
                        </div>
                        <div className="text-xs text-text-secondary">
                          {item.ndr_id} · Attempt {item.attempt_no}
                        </div>
                      </td>
                      <td className="px-11 py-8 align-top">
                        <div className="font-medium text-text-primary">
                          {formatReasonLabel(item.reason_code)}
                        </div>
                      </td>
                      <td className="px-11 py-8 align-top">
                        <span
                          className={`inline-flex items-center rounded-pill border px-7 py-2 text-xs font-medium ${getBadgeToneClasses(statusMeta.tone)}`}
                        >
                          {statusMeta.label}
                        </span>
                      </td>
                      <td className="px-11 py-8 align-top text-text-primary">
                        {formatLanguageLabel(item.preferred_language)}
                      </td>
                      <td className="px-11 py-8 align-top tabular-nums text-text-secondary">
                        {formatIstDateTime(item.attempted_at)}
                      </td>
                      <td className="px-11 py-8 text-right align-top">
                        <Link
                          href={`/ndr?awb=${encodeURIComponent(item.awb)}`}
                          className="inline-flex min-h-[44px] items-center gap-2 rounded-md px-6 text-xs font-semibold text-text-accent hover:bg-bg-panel hover:underline"
                        >
                          <span>Open</span>
                          <ArrowUpRight className="h-[13px] w-[13px]" aria-hidden="true" />
                        </Link>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  );
}

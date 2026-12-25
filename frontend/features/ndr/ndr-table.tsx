import Link from "next/link";
import { AlertCircle, ArrowUpRight } from "lucide-react";
import type { DashboardPanelStatus } from "@/features/dashboard/types";
import {
  formatCodAmount,
  formatIstDateTime,
  formatLanguageLabel,
  formatReasonLabel,
  getBadgeToneClasses,
  getNdrStatusMeta,
} from "@/features/ndr/formatters";
import type { NdrCaseSummary } from "@/features/ndr/types";

interface NdrTableProps {
  status: DashboardPanelStatus;
  items: NdrCaseSummary[];
  hasActiveFilters: boolean;
  onClearFilters?: () => void;
  onRetry?: () => void;
}

export function NdrTable({
  status,
  items,
  hasActiveFilters,
  onClearFilters,
  onRetry,
}: NdrTableProps) {
  return (
    <section
      aria-labelledby="ndr-cases-list-heading"
      className="flex flex-col rounded-lg border border-border-subtle bg-bg-card"
    >
      <div className="flex flex-wrap items-center justify-between gap-6 border-b border-border-subtle p-11 sm:px-13 sm:py-11">
        <div className="min-w-0 space-y-2">
          <h3
            id="ndr-cases-list-heading"
            className="text-xl font-semibold text-text-primary sm:text-2xl"
          >
            Failed Delivery Cases
          </h3>
          <p className="text-sm text-text-secondary">
            Most recent failed delivery attempts are shown first.
          </p>
        </div>
      </div>

      {status === "loading" ? (
        <div className="space-y-7 p-11 sm:p-13" aria-label="Loading delivery issues">
          {[1, 2, 3, 4, 5].map((row) => (
            <div
              key={row}
              className="h-[44px] w-full animate-pulse rounded-md bg-bg-panel"
            />
          ))}
        </div>
      ) : status === "unavailable" ? (
        <div className="p-13 text-center">
          <div className="mx-auto flex max-w-[46ch] flex-col items-center gap-4">
            <AlertCircle
              className="h-[22px] w-[22px] text-[#991B1B]"
              aria-hidden="true"
            />
            <p className="text-md font-semibold text-text-primary">
              Delivery cases unavailable
            </p>
            <p className="text-sm text-text-secondary">
              Operational data is temporarily unavailable. Please try again.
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
            {hasActiveFilters
              ? "No matching delivery cases found"
              : "No delivery issues found"}
          </p>
          <p className="mx-auto mt-3 max-w-[54ch] text-sm text-text-secondary">
            {hasActiveFilters
              ? "Try adjusting or clearing your AWB search and filters to see more cases."
              : "No failed deliveries have been reported yet."}
          </p>
          {hasActiveFilters && onClearFilters ? (
            <div className="mt-9 flex justify-center">
              <button
                type="button"
                onClick={onClearFilters}
                className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-md border border-border-default bg-bg-page px-11 text-sm font-medium text-text-primary transition-colors duration-instant hover:bg-bg-strong"
              >
                Clear Filters
              </button>
            </div>
          ) : null}
        </div>
      ) : (
        <>
          {/* Mobile stacked view (< md) — strictly zero customer PII */}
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
                        Case {item.ndr_id} · {item.brand}
                      </p>
                    </div>
                    <span
                      className={`inline-flex shrink-0 items-center rounded-pill border px-7 py-2 text-xs font-medium ${getBadgeToneClasses(statusMeta.tone)}`}
                    >
                      {statusMeta.label}
                    </span>
                  </div>

                  <p className="rounded-sm bg-bg-page px-7 py-4 text-xs text-text-secondary">
                    <span className="font-semibold text-text-primary">
                      {formatReasonLabel(item.reason_code)}:
                    </span>{" "}
                    {item.courier_remark}
                  </p>

                  <dl className="grid grid-cols-2 gap-x-6 gap-y-4 text-xs">
                    <div>
                      <dt className="text-text-tertiary">Payment / COD</dt>
                      <dd className="font-medium tabular-nums text-text-primary">
                        {formatCodAmount(item.payment_mode, item.cod_amount)}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-text-tertiary">Location</dt>
                      <dd className="font-medium text-text-primary">
                        {item.address_city} · {item.address_pincode}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-text-tertiary">Language</dt>
                      <dd className="font-medium text-text-primary">
                        {formatLanguageLabel(item.preferred_language)}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-text-tertiary">Attempt</dt>
                      <dd className="font-medium tabular-nums text-text-primary">
                        #{item.attempt_no} · {formatIstDateTime(item.attempted_at)}
                      </dd>
                    </div>
                  </dl>

                  <Link
                    href={`/ndr/${encodeURIComponent(item.id)}`}
                    className="inline-flex min-h-[44px] w-full items-center justify-center gap-3 rounded-md border border-border-default bg-bg-page px-9 text-sm font-semibold text-text-accent transition-colors duration-instant hover:bg-bg-strong"
                  >
                    <span>View Case Details</span>
                    <ArrowUpRight className="h-[14px] w-[14px]" aria-hidden="true" />
                  </Link>
                </li>
              );
            })}
          </ul>

          {/* Tablet/Desktop table view (>= md) — strictly zero customer PII */}
          <div className="hidden overflow-x-auto md:block">
            <table className="w-full min-w-[820px] border-collapse text-left text-sm">
              <thead>
                <tr className="border-b border-border-subtle bg-bg-page text-xs font-semibold uppercase tracking-wide text-text-secondary">
                  <th scope="col" className="px-11 py-7">
                    AWB & Brand
                  </th>
                  <th scope="col" className="px-11 py-7">
                    Failure Reason & Courier Notes
                  </th>
                  <th scope="col" className="px-11 py-7">
                    Status
                  </th>
                  <th scope="col" className="px-11 py-7">
                    Payment & City
                  </th>
                  <th scope="col" className="px-11 py-7">
                    Language
                  </th>
                  <th scope="col" className="px-11 py-7">
                    Attempt Details
                  </th>
                  <th scope="col" className="px-11 py-7 text-right">
                    Details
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
                          {item.ndr_id} · {item.brand}
                        </div>
                      </td>
                      <td className="max-w-[280px] px-11 py-8 align-top">
                        <div className="font-medium text-text-primary">
                          {formatReasonLabel(item.reason_code)}
                        </div>
                        <div className="mt-1 line-clamp-2 text-xs text-text-secondary">
                          {item.courier_remark}
                        </div>
                      </td>
                      <td className="px-11 py-8 align-top">
                        <span
                          className={`inline-flex items-center rounded-pill border px-7 py-2 text-xs font-medium ${getBadgeToneClasses(statusMeta.tone)}`}
                        >
                          {statusMeta.label}
                        </span>
                      </td>
                      <td className="px-11 py-8 align-top">
                        <div className="font-medium tabular-nums text-text-primary">
                          {formatCodAmount(item.payment_mode, item.cod_amount)}
                        </div>
                        <div className="text-xs text-text-secondary">
                          {item.address_city} · {item.address_pincode}
                        </div>
                      </td>
                      <td className="px-11 py-8 align-top text-text-primary">
                        {formatLanguageLabel(item.preferred_language)}
                      </td>
                      <td className="px-11 py-8 align-top tabular-nums">
                        <div className="font-medium text-text-primary">
                          Attempt #{item.attempt_no}
                        </div>
                        <div className="text-xs text-text-secondary">
                          {formatIstDateTime(item.attempted_at)}
                        </div>
                      </td>
                      <td className="px-11 py-8 text-right align-top">
                        <Link
                          href={`/ndr/${encodeURIComponent(item.id)}`}
                          className="inline-flex min-h-[44px] items-center gap-2 rounded-md border border-border-subtle bg-bg-page px-7 text-xs font-semibold text-text-accent transition-colors duration-instant hover:border-border-default hover:bg-bg-strong"
                        >
                          <span>View</span>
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

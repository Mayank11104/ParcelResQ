import {
  CalendarClock,
  Info,
  Lock,
  Package,
  ShieldCheck,
} from "lucide-react";
import {
  formatCodAmount,
  formatDeliveryStatus,
  formatIstDateTime,
  formatLanguageLabel,
  formatNumber,
  formatReasonLabel,
  getBadgeToneClasses,
  getNdrStatusMeta,
} from "@/features/ndr/formatters";
import type { NdrCaseDetail } from "@/features/ndr/types";

interface NdrDetailContentProps {
  detail: NdrCaseDetail;
}

export function NdrDetailContent({ detail }: NdrDetailContentProps) {
  const statusMeta = getNdrStatusMeta(detail.ndr_status);

  return (
    <>
      {/* Case Identity Header */}
      <section className="rounded-lg border border-border-subtle bg-bg-card p-11 sm:p-13">
        <div className="flex flex-col gap-7 lg:flex-row lg:items-start lg:justify-between">
          <div className="min-w-0 space-y-3">
            <div className="flex flex-wrap items-center gap-4">
              <span
                className={`inline-flex items-center rounded-pill border px-9 py-3 text-xs font-semibold ${getBadgeToneClasses(statusMeta.tone)}`}
              >
                {statusMeta.label}
              </span>
              <span className="inline-flex items-center rounded-pill border border-border-default bg-bg-panel px-9 py-3 text-xs font-medium text-text-primary">
                Parcel Status: {formatDeliveryStatus(detail.delivery_status)}
              </span>
            </div>

            <h2 className="font-mono text-3xl font-semibold tracking-tight text-text-primary break-all sm:text-4xl">
              AWB {detail.awb}
            </h2>
            <p className="text-sm text-text-secondary">
              Case{" "}
              <span className="font-mono font-medium text-text-primary">
                {detail.ndr_id}
              </span>{" "}
              · Brand{" "}
              <span className="font-medium text-text-primary">
                {detail.brand}
              </span>
            </p>
          </div>

          <div className="rounded-md border border-border-subtle bg-bg-page px-9 py-7 text-xs text-text-secondary">
            <div>
              Case Reference:{" "}
              <span className="font-mono text-text-primary break-all">
                {detail.id}
              </span>
            </div>
            <div className="mt-2">
              View-only delivery case summary.
            </div>
          </div>
        </div>
      </section>

      <div className="grid grid-cols-1 gap-11 xl:grid-cols-2">
        {/* Section 1: Delivery Attempt Details */}
        <section
          aria-labelledby="ndr-attempt-heading"
          className="flex flex-col gap-9 rounded-lg border border-border-subtle bg-bg-card p-11 sm:p-13"
        >
          <div className="space-y-2 border-b border-border-subtle pb-7">
            <h3
              id="ndr-attempt-heading"
              className="text-xl font-semibold text-text-primary"
            >
              Delivery Attempt Details
            </h3>
            <p className="text-sm text-text-secondary">
              Information reported for the latest failed delivery attempt.
            </p>
          </div>

          <dl className="grid grid-cols-1 gap-7 sm:grid-cols-2">
            <div>
              <dt className="text-xs font-semibold uppercase tracking-wide text-text-tertiary">
                Failure Reason
              </dt>
              <dd className="mt-2 text-md font-semibold text-text-primary">
                {formatReasonLabel(detail.reason_code)}
              </dd>
            </div>

            <div>
              <dt className="text-xs font-semibold uppercase tracking-wide text-text-tertiary">
                Attempt Number
              </dt>
              <dd className="mt-2 text-md font-semibold tabular-nums text-text-primary">
                Attempt #{detail.attempt_no}
              </dd>
            </div>

            <div>
              <dt className="text-xs font-semibold uppercase tracking-wide text-text-tertiary">
                Attempt Date & Time
              </dt>
              <dd className="mt-2 text-md font-medium tabular-nums text-text-primary">
                {formatIstDateTime(detail.attempted_at)}
              </dd>
            </div>

            <div>
              <dt className="text-xs font-semibold uppercase tracking-wide text-text-tertiary">
                Customer Language
              </dt>
              <dd className="mt-2 text-md font-medium text-text-primary">
                {formatLanguageLabel(detail.preferred_language)}
              </dd>
            </div>

            <div className="sm:col-span-2">
              <dt className="text-xs font-semibold uppercase tracking-wide text-text-tertiary">
                Courier Notes
              </dt>
              <dd className="mt-2 rounded-md border border-border-subtle bg-bg-page p-7 text-md text-text-primary">
                {detail.courier_remark || "No notes provided by courier."}
              </dd>
            </div>
          </dl>
        </section>

        {/* Section 2: Shipment & Masked Customer Details */}
        <section
          aria-labelledby="shipment-context-heading"
          className="flex flex-col gap-9 rounded-lg border border-border-subtle bg-bg-card p-11 sm:p-13"
        >
          <div className="flex flex-wrap items-start justify-between gap-4 border-b border-border-subtle pb-7">
            <div className="space-y-2">
              <h3
                id="shipment-context-heading"
                className="text-xl font-semibold text-text-primary"
              >
                Shipment & Customer Details
              </h3>
              <p className="text-sm text-text-secondary">
                Customer contact details and street address are masked for privacy.
              </p>
            </div>
            <span className="inline-flex items-center gap-3 rounded-pill border border-border-default bg-bg-panel px-7 py-2 text-xs font-medium text-text-accent">
              <ShieldCheck className="h-[13px] w-[13px]" aria-hidden="true" />
              <span>Privacy Protected</span>
            </span>
          </div>

          <dl className="grid grid-cols-1 gap-7 sm:grid-cols-2">
            <div>
              <dt className="text-xs font-semibold uppercase tracking-wide text-text-tertiary">
                Customer Name (Masked)
              </dt>
              <dd className="mt-2 font-mono text-md font-medium text-text-primary">
                {detail.shipment.customer_display_name}
              </dd>
            </div>

            <div>
              <dt className="text-xs font-semibold uppercase tracking-wide text-text-tertiary">
                Contact Number (Masked)
              </dt>
              <dd className="mt-2 font-mono text-md font-medium text-text-primary">
                {detail.shipment.customer_phone_masked}
              </dd>
            </div>

            <div>
              <dt className="text-xs font-semibold uppercase tracking-wide text-text-tertiary">
                City & Pincode
              </dt>
              <dd className="mt-2 text-md font-medium text-text-primary">
                {detail.shipment.address_city} ·{" "}
                <span className="font-mono">
                  {detail.shipment.address_pincode}
                </span>
              </dd>
            </div>

            <div>
              <dt className="text-xs font-semibold uppercase tracking-wide text-text-tertiary">
                Area Landmark
              </dt>
              <dd className="mt-2 text-md text-text-primary">
                {detail.shipment.address_landmark || "Not specified"}
              </dd>
            </div>

            <div>
              <dt className="text-xs font-semibold uppercase tracking-wide text-text-tertiary">
                Payment / COD
              </dt>
              <dd className="mt-2 text-md font-semibold tabular-nums text-text-primary">
                {formatCodAmount(
                  detail.shipment.payment_mode,
                  detail.shipment.cod_amount,
                  true,
                )}
              </dd>
            </div>

            <div>
              <dt className="text-xs font-semibold uppercase tracking-wide text-text-tertiary">
                Customer Opt-Out
              </dt>
              <dd className="mt-2">
                <span
                  className={`inline-flex items-center rounded-pill border px-7 py-2 text-xs font-medium ${getBadgeToneClasses(
                    detail.shipment.opted_out ? "coral" : "neutral",
                  )}`}
                >
                  {detail.shipment.opted_out
                    ? "Opted Out"
                    : "Active"}
                </span>
              </dd>
            </div>

            {/* Read-Only, Non-Clickable Payment Link Indicator */}
            <div className="sm:col-span-2">
              <dt className="text-xs font-semibold uppercase tracking-wide text-text-tertiary">
                Prepaid Payment Link (View-Only)
              </dt>
              <dd className="mt-2 flex items-center gap-4 rounded-md border border-border-subtle bg-bg-page px-9 py-6 text-sm text-text-primary">
                <Lock
                  className="h-[15px] w-[15px] shrink-0 text-text-secondary"
                  aria-hidden="true"
                />
                <span>
                  {detail.shipment.payment_link_configured
                    ? "A prepaid payment link has been generated for this shipment (hidden for security and non-clickable)."
                    : "No prepaid payment link has been generated for this shipment."}
                </span>
              </dd>
            </div>
          </dl>

          {/* Items Summary */}
          <div className="border-t border-border-subtle pt-7">
            <div className="mb-4 flex items-center gap-3 text-xs font-semibold uppercase tracking-wide text-text-secondary">
              <Package className="h-[14px] w-[14px]" aria-hidden="true" />
              <span>Shipment Items</span>
            </div>
            {detail.shipment.items_summary.length === 0 ? (
              <p className="text-sm text-text-secondary">
                No item summary available.
              </p>
            ) : (
              <ul className="divide-y divide-border-subtle rounded-md border border-border-subtle bg-bg-page">
                {detail.shipment.items_summary.map((item, idx) => (
                  <li
                    key={`${item.sku ?? "item"}-${idx}`}
                    className="flex flex-wrap items-center justify-between gap-4 px-9 py-6 text-sm"
                  >
                    <div className="min-w-0">
                      <span className="font-medium text-text-primary">
                        {item.name || "Unnamed item"}
                      </span>
                      {item.sku ? (
                        <span className="ml-4 font-mono text-xs text-text-secondary">
                          Item Code: {item.sku}
                        </span>
                      ) : null}
                    </div>
                    {item.qty !== undefined ? (
                      <span className="font-mono text-xs font-semibold text-text-primary">
                        Qty: {formatNumber(item.qty)}
                      </span>
                    ) : null}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </section>
      </div>

      {/* Section 3: Reattempt Schedule & Record Activity Dates */}
      <section
        aria-labelledby="lifecycle-timestamps-heading"
        className="space-y-9 rounded-lg border border-border-subtle bg-bg-card p-11 sm:p-13"
      >
        <div className="space-y-2 border-b border-border-subtle pb-7">
          <div className="flex items-center gap-4">
            <CalendarClock
              className="h-[18px] w-[18px] text-text-accent"
              aria-hidden="true"
            />
            <h3
              id="lifecycle-timestamps-heading"
              className="text-xl font-semibold text-text-primary"
            >
              Reattempt Schedule & Activity Dates
            </h3>
          </div>
          <p className="text-sm text-text-secondary">
            Scheduled delivery retry details and case update dates displayed separately.
          </p>
        </div>

        <div className="grid grid-cols-1 gap-9 lg:grid-cols-2">
          <div className="space-y-6 rounded-md border border-border-subtle bg-bg-page p-9">
            <h4 className="text-sm font-semibold text-text-primary">
              Scheduled Reattempt
            </h4>
            <dl className="grid grid-cols-1 gap-6 sm:grid-cols-2">
              <div>
                <dt className="text-xs font-semibold uppercase tracking-wide text-text-tertiary">
                  Next Attempt Date
                </dt>
                <dd className="mt-2 font-mono text-md font-medium text-text-primary">
                  {detail.shipment.next_attempt_date || "Not scheduled"}
                </dd>
              </div>
              <div>
                <dt className="text-xs font-semibold uppercase tracking-wide text-text-tertiary">
                  Preferred Time Slot
                </dt>
                <dd className="mt-2 text-md font-medium capitalize text-text-primary">
                  {detail.shipment.next_attempt_slot || "Not scheduled"}
                </dd>
              </div>
            </dl>
          </div>

          <div className="space-y-6 rounded-md border border-border-subtle bg-bg-page p-9">
            <h4 className="text-sm font-semibold text-text-primary">
              Case Activity Dates
            </h4>
            <dl className="grid grid-cols-1 gap-6 sm:grid-cols-2">
              <div>
                <dt className="text-xs font-semibold uppercase tracking-wide text-text-tertiary">
                  Case Opened
                </dt>
                <dd className="mt-2 text-sm tabular-nums text-text-primary">
                  {formatIstDateTime(detail.created_at)}
                </dd>
              </div>
              <div>
                <dt className="text-xs font-semibold uppercase tracking-wide text-text-tertiary">
                  Case Last Updated
                </dt>
                <dd className="mt-2 text-sm tabular-nums text-text-primary">
                  {formatIstDateTime(detail.updated_at)}
                </dd>
              </div>
              <div>
                <dt className="text-xs font-semibold uppercase tracking-wide text-text-tertiary">
                  Partner Details Updated
                </dt>
                <dd className="mt-2 text-sm tabular-nums text-text-primary">
                  {formatIstDateTime(detail.shipment.last_synced_at)}
                </dd>
              </div>
              <div>
                <dt className="text-xs font-semibold uppercase tracking-wide text-text-tertiary">
                  Shipment Updated
                </dt>
                <dd className="mt-2 text-sm tabular-nums text-text-primary">
                  {formatIstDateTime(detail.shipment.updated_at)}
                </dd>
              </div>
            </dl>
          </div>
        </div>

        <div className="flex items-start gap-4 rounded-md border border-border-default bg-bg-panel px-9 py-7 text-xs leading-body text-text-secondary">
          <Info
            className="mt-1 h-[15px] w-[15px] shrink-0 text-text-accent"
            aria-hidden="true"
          />
          <p>
            Step-by-step live courier scan history is unavailable on this screen. Delivery attempt details, scheduled reattempts, and recent update dates are listed separately.
          </p>
        </div>
      </section>

      {/* Section 4: Recovery Eligibility & Linked History */}
      <section
        aria-labelledby="ndr-recovery-heading"
        className="flex flex-col gap-8 rounded-lg border border-border-subtle bg-bg-card p-11 sm:p-13"
      >
        <div className="flex flex-wrap items-center justify-between gap-4 border-b border-border-subtle pb-7">
          <div>
            <h3
              id="ndr-recovery-heading"
              className="text-xl font-semibold text-text-primary"
            >
              Recovery Eligibility &amp; Activity
            </h3>
            <p className="mt-1 text-sm text-text-secondary">
              Imported issues are never contacted automatically until explicitly activated.
            </p>
          </div>
          {detail.conversation_id ? (
            <span className="font-mono text-xs text-text-secondary">
              Conversation: {detail.conversation_id}
            </span>
          ) : null}
        </div>

        <dl className="grid grid-cols-1 gap-6 sm:grid-cols-2 text-xs">
          <div className="rounded-md border border-border-subtle bg-bg-page p-7">
            <dt className="font-semibold uppercase tracking-wide text-text-tertiary">
              Eligibility
            </dt>
            <dd className="mt-2 font-semibold capitalize text-text-primary">
              {detail.eligibility_status ?? "Unavailable"}
            </dd>
            {detail.eligibility_reason ? (
              <p className="mt-1 text-text-secondary">{detail.eligibility_reason}</p>
            ) : null}
          </div>
          <div className="rounded-md border border-border-subtle bg-bg-page p-7">
            <dt className="font-semibold uppercase tracking-wide text-text-tertiary">
              Latest Recovery Status
            </dt>
            <dd className="mt-2 font-semibold capitalize text-text-primary">
              {(detail.recovery_status ?? "not_started").replaceAll("_", " ")}
            </dd>
          </div>
        </dl>

        {detail.recent_operations && detail.recent_operations.length > 0 ? (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[520px] text-left text-xs">
              <thead>
                <tr className="border-b border-border-subtle text-text-secondary">
                  <th className="py-3 pr-4 font-semibold">Action</th>
                  <th className="py-3 pr-4 font-semibold">Status</th>
                  <th className="py-3 pr-4 font-semibold">Attempts</th>
                  <th className="py-3 pr-4 font-semibold">Last Check</th>
                  <th className="py-3 font-semibold">Updated</th>
                </tr>
              </thead>
              <tbody>
                {detail.recent_operations.map((op) => (
                  <tr key={op.id} className="border-b border-border-subtle/70">
                    <td className="py-4 pr-4 capitalize text-text-primary">
                      {op.operation_type.replaceAll("_", " ")}
                    </td>
                    <td className="py-4 pr-4 text-text-secondary">
                      {op.status.replaceAll("_", " ")}
                    </td>
                    <td className="py-4 pr-4 tabular-nums text-text-secondary">
                      {op.attempt_count}
                    </td>
                    <td className="py-4 pr-4 text-text-secondary">
                      {op.reconciliation_outcome ?? op.last_error_code ?? "—"}
                    </td>
                    <td className="py-4 text-text-secondary tabular-nums">
                      {formatIstDateTime(op.updated_at)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="text-xs text-text-secondary">
            No recovery actions have been recorded for this shipment yet.
          </p>
        )}
      </section>
    </>
  );
}

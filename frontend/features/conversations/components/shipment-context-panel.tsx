import Link from "next/link";
import { Package } from "lucide-react";
import {
  formatAttemptNumber,
  formatCodAmount,
  formatDeliveryStatus,
  formatMaskedPhone,
  formatNullableReasonLabel,
  formatShipmentLocation,
  getBadgeToneClasses,
  getOptOutStatusMeta,
} from "../formatters";
import type { ConversationShipmentContext, ConversationsViewStatus } from "../types";

interface ShipmentContextPanelProps {
  context: ConversationShipmentContext | null;
  ndrCaseId?: string | null;
  status?: ConversationsViewStatus;
}

export function ShipmentContextPanel({
  context,
  ndrCaseId = null,
  status = "ready",
}: ShipmentContextPanelProps) {
  const optOutMeta = context ? getOptOutStatusMeta(context.opted_out) : null;

  return (
    <aside
      aria-label="Parcel delivery context"
      className="min-w-0 rounded-lg border border-border-subtle bg-bg-card p-11 sm:p-13"
    >
      <div className="flex items-center gap-5 border-b border-border-subtle pb-8">
        <span className="inline-flex h-13 w-13 items-center justify-center rounded-md bg-bg-chip text-text-accent">
          <Package aria-hidden="true" className="h-9 w-9" />
        </span>
        <div>
          <h2 className="text-base font-semibold text-text-primary">
            Parcel Context
          </h2>
          <p className="text-xs text-text-secondary">
            Masked shipment details
          </p>
        </div>
      </div>

      {status === "loading" ? (
        <div
          aria-label="Loading parcel details"
          aria-busy="true"
          className="mt-9 space-y-6"
        >
          <div className="h-[24px] w-2/3 animate-pulse rounded-md bg-bg-panel/70 motion-reduce:animate-none" />
          <div className="h-[24px] w-full animate-pulse rounded-md bg-bg-panel/60 motion-reduce:animate-none" />
          <div className="h-[24px] w-4/5 animate-pulse rounded-md bg-bg-panel/60 motion-reduce:animate-none" />
        </div>
      ) : !context ? (
        <div className="mt-9 space-y-6">
          <p className="text-sm leading-body text-text-secondary">
            {status === "unavailable"
              ? "Parcel context cannot be loaded right now."
              : "Parcel details are unavailable for this conversation."}
          </p>
          <Link
            href="/ndr"
            className="inline-flex min-h-[44px] items-center rounded-md border border-border-default bg-bg-page px-9 text-xs font-medium text-text-primary transition-colors hover:bg-bg-chip focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-border-focus"
          >
            Open Delivery Issues
          </Link>
        </div>
      ) : (
        <dl className="mt-9 space-y-7 text-sm">
          <div className="space-y-1">
            <dt className="text-xs font-medium text-text-tertiary">AWB Number</dt>
            <dd className="break-all font-mono font-semibold text-text-primary">
              {context.awb}
            </dd>
          </div>

          <div className="grid grid-cols-2 gap-6">
            <div className="min-w-0 space-y-1">
              <dt className="text-xs font-medium text-text-tertiary">
                Delivery Status
              </dt>
              <dd className="break-words font-medium text-text-primary">
                {formatDeliveryStatus(context.delivery_status)}
              </dd>
            </div>
            <div className="min-w-0 space-y-1">
              <dt className="text-xs font-medium text-text-tertiary">Attempt</dt>
              <dd className="font-medium text-text-primary">
                {formatAttemptNumber(context.attempt_no)}
              </dd>
            </div>
          </div>

          <div className="space-y-1">
            <dt className="text-xs font-medium text-text-tertiary">
              Failure Reason
            </dt>
            <dd className="break-words font-medium text-text-primary">
              {formatNullableReasonLabel(context.ndr_reason_code)}
            </dd>
          </div>

          <div className="space-y-1">
            <dt className="text-xs font-medium text-text-tertiary">Payment</dt>
            <dd className="break-words font-medium text-text-primary">
              {formatCodAmount(context.payment_mode, context.cod_amount, true)}
            </dd>
          </div>

          <div className="space-y-1">
            <dt className="text-xs font-medium text-text-tertiary">
              Destination City &amp; Pincode
            </dt>
            <dd className="break-words font-medium text-text-primary">
              {formatShipmentLocation(
                context.address_city,
                context.address_pincode,
              )}
            </dd>
          </div>

          {optOutMeta ? (
            <div className="space-y-1">
              <dt className="text-xs font-medium text-text-tertiary">
                Communication Preference
              </dt>
              <dd>
                <span
                  className={`inline-flex items-center rounded-pill border px-6 py-1 text-xs font-medium ${getBadgeToneClasses(
                    optOutMeta.tone,
                  )}`}
                >
                  {optOutMeta.label}
                </span>
              </dd>
            </div>
          ) : null}

          <div className="space-y-1 border-t border-border-subtle pt-7">
            <dt className="text-xs font-medium text-text-tertiary">
              Customer Name
            </dt>
            <dd className="break-words text-xs font-medium text-text-primary">
              {context.customer_display_name}
            </dd>
          </div>

          <div className="space-y-1">
            <dt className="text-xs font-medium text-text-tertiary">
              Masked Customer Contact
            </dt>
            <dd className="break-all font-mono text-xs text-text-secondary">
              {formatMaskedPhone(context.customer_phone_masked)}
            </dd>
          </div>

          <div className="pt-4">
            <Link
              href={
                ndrCaseId
                  ? `/ndr/${encodeURIComponent(ndrCaseId)}`
                  : "/ndr"
              }
              className="inline-flex min-h-[44px] w-full items-center justify-center rounded-md border border-border-default bg-bg-page px-9 text-xs font-medium text-text-primary transition-colors hover:bg-bg-chip focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-border-focus"
            >
              View Delivery Case
            </Link>
          </div>
        </dl>
      )}
    </aside>
  );
}

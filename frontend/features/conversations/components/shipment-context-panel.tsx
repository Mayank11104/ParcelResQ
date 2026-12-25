import Link from "next/link";
import { Package } from "lucide-react";
import {
  formatCodAmount,
  formatDeliveryStatus,
  formatReasonLabel,
  getRecoveryStatusLabel,
} from "../formatters";
import type { ConversationShipmentContext } from "../types";

interface ShipmentContextPanelProps {
  context: ConversationShipmentContext | null;
}

export function ShipmentContextPanel({ context }: ShipmentContextPanelProps) {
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

      {!context ? (
        <div className="mt-9 space-y-6">
          <p className="text-sm leading-body text-text-secondary">
            Parcel details will appear here once a customer conversation is loaded.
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
            <div className="space-y-1">
              <dt className="text-xs font-medium text-text-tertiary">
                Delivery Status
              </dt>
              <dd className="font-medium text-text-primary">
                {formatDeliveryStatus(context.deliveryStatus)}
              </dd>
            </div>
            <div className="space-y-1">
              <dt className="text-xs font-medium text-text-tertiary">Attempt</dt>
              <dd className="font-medium text-text-primary">
                Attempt #{context.attemptNumber}
              </dd>
            </div>
          </div>

          <div className="space-y-1">
            <dt className="text-xs font-medium text-text-tertiary">
              Failure Reason
            </dt>
            <dd className="font-medium text-text-primary">
              {formatReasonLabel(context.ndrReasonCode)}
            </dd>
          </div>

          <div className="space-y-1">
            <dt className="text-xs font-medium text-text-tertiary">Payment</dt>
            <dd className="font-medium text-text-primary">
              {formatCodAmount(context.paymentMode, context.codAmount, true)}
            </dd>
          </div>

          <div className="space-y-1">
            <dt className="text-xs font-medium text-text-tertiary">
              Destination City &amp; Pincode
            </dt>
            <dd className="font-medium text-text-primary">
              {context.city}, {context.pincode}
            </dd>
          </div>

          <div className="space-y-1">
            <dt className="text-xs font-medium text-text-tertiary">
              Recovery Status
            </dt>
            <dd className="font-medium text-text-primary">
              {getRecoveryStatusLabel(context.recoveryStatus)}
            </dd>
          </div>

          <div className="space-y-1 border-t border-border-subtle pt-7">
            <dt className="text-xs font-medium text-text-tertiary">
              Masked Customer Contact
            </dt>
            <dd className="font-mono text-xs text-text-secondary">
              {context.customerContactMasked}
            </dd>
          </div>

          <div className="space-y-1">
            <dt className="text-xs font-medium text-text-tertiary">
              Locality Summary
            </dt>
            <dd className="break-words text-xs text-text-secondary">
              {context.addressSummaryMasked}
            </dd>
          </div>

          <div className="pt-4">
            <Link
              href={
                context.ndrCaseId
                  ? `/ndr/${encodeURIComponent(context.ndrCaseId)}`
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

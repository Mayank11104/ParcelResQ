import {
  CheckCircle2,
  Eye,
  MessageSquare,
  PackageX,
  RefreshCw,
} from "lucide-react";

/**
 * Custom CSS/HTML workspace composition communicating the four core workflow concepts.
 * Uses synthetic placeholder data explicitly marked as an illustrative product preview.
 */
export function HeroProductPreview() {
  return (
    <div
      aria-label="Illustrative Product Preview using synthetic sample data"
      className="min-w-0 rounded-2xl border border-border-default bg-bg-panel p-8 shadow-panel sm:p-11"
    >
      <div className="mb-7 flex flex-wrap items-center justify-between gap-4 border-b border-border-default pb-6">
        <div className="flex items-center gap-4">
          <span className="h-[10px] w-[10px] rounded-pill bg-coral" aria-hidden="true" />
          <span className="h-[10px] w-[10px] rounded-pill bg-butter" aria-hidden="true" />
          <span className="h-[10px] w-[10px] rounded-pill bg-mint" aria-hidden="true" />
          <span className="ml-2 text-xs font-semibold text-text-primary">
            ParcelResQ Recovery Workspace
          </span>
        </div>

        <span className="inline-flex items-center rounded-pill border border-border-default bg-bg-card px-6 py-2 text-[11px] font-medium text-text-accent">
          Illustrative Product Preview · Sample Data
        </span>
      </div>

      <div className="grid grid-cols-1 gap-6 sm:grid-cols-2">
        <div className="min-w-0 rounded-lg border border-border-subtle bg-bg-card p-8">
          <div className="flex items-center justify-between gap-3">
            <span className="inline-flex items-center gap-3 text-xs font-semibold text-text-primary">
              <PackageX className="h-[15px] w-[15px] text-text-accent" aria-hidden="true" />
              <span>1. Delivery Issue Detected</span>
            </span>
            <span className="rounded-pill bg-butter/85 px-5 py-1 text-[11px] font-medium text-text-primary">
              Attention Needed
            </span>
          </div>
          <div className="mt-5 space-y-2 border-t border-border-subtle pt-5 text-xs">
            <p className="font-mono font-semibold text-text-primary">
              Sample AWB #DLV-0482
            </p>
            <p className="text-text-secondary">
              Reason: Cash on Delivery not ready · Attempt #1
            </p>
            <p className="text-text-tertiary">Bengaluru · 560038</p>
          </div>
        </div>

        <div className="min-w-0 rounded-lg border border-border-subtle bg-bg-card p-8">
          <div className="flex items-center justify-between gap-3">
            <span className="inline-flex items-center gap-3 text-xs font-semibold text-text-primary">
              <MessageSquare className="h-[15px] w-[15px] text-text-accent" aria-hidden="true" />
              <span>2. Customer Conversation</span>
            </span>
            <span className="rounded-pill bg-lilac/40 px-5 py-1 text-[11px] font-medium text-text-primary">
              Workflow Design
            </span>
          </div>
          <div className="mt-5 space-y-3 border-t border-border-subtle pt-5 text-xs">
            <div className="rounded-md bg-bg-panel px-6 py-4 text-text-primary">
              &ldquo;Please deliver tomorrow in the afternoon slot.&rdquo;
            </div>
            <p className="text-text-tertiary">
              Multilingual intent capture with human supervision ready
            </p>
          </div>
        </div>

        <div className="min-w-0 rounded-lg border border-border-subtle bg-bg-card p-8">
          <div className="flex items-center justify-between gap-3">
            <span className="inline-flex items-center gap-3 text-xs font-semibold text-text-primary">
              <RefreshCw className="h-[15px] w-[15px] text-text-accent" aria-hidden="true" />
              <span>3. Recovery Action</span>
            </span>
            <span className="rounded-pill bg-mint/50 px-5 py-1 text-[11px] font-medium text-text-accent">
              Rule Validated
            </span>
          </div>
          <div className="mt-5 space-y-2 border-t border-border-subtle pt-5 text-xs">
            <p className="font-medium text-text-primary">
              Reattempt Request · Afternoon Window
            </p>
            <p className="text-text-secondary">
              Checked against serviceability, slot window, and opt-out rules
            </p>
          </div>
        </div>

        <div className="min-w-0 rounded-lg border border-border-subtle bg-bg-card p-8">
          <div className="flex items-center justify-between gap-3">
            <span className="inline-flex items-center gap-3 text-xs font-semibold text-text-primary">
              <Eye className="h-[15px] w-[15px] text-text-accent" aria-hidden="true" />
              <span>4. Operational Visibility</span>
            </span>
            <span className="inline-flex items-center gap-2 rounded-pill bg-bg-chip px-5 py-1 text-[11px] font-medium text-text-accent">
              <CheckCircle2 className="h-[12px] w-[12px]" aria-hidden="true" />
              <span>Tracked</span>
            </span>
          </div>
          <div className="mt-5 space-y-2 border-t border-border-subtle pt-5 text-xs">
            <p className="font-medium text-text-primary">
              Partner Sync State: Confirmed
            </p>
            <p className="text-text-secondary">
              Clear separation between confirmed actions and pending checks
            </p>
          </div>
        </div>
      </div>
    </div>
  );
}

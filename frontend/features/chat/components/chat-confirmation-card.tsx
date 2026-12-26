import { CheckCircle2, Clock3, ShieldCheck } from "lucide-react";
import type {
  CustomerApiConfirmResult,
  CustomerPendingConfirmation,
} from "../types";

interface ChatConfirmationCardProps {
  pending: CustomerPendingConfirmation | null;
  lastResult: CustomerApiConfirmResult | null;
  isSubmitting: boolean;
  onConfirm: () => void;
  onDismiss: () => void;
}

export function ChatConfirmationCard({
  pending,
  lastResult,
  isSubmitting,
  onConfirm,
  onDismiss,
}: ChatConfirmationCardProps) {
  if (lastResult) {
    const isPendingRecon = lastResult.outcome === "pending_reconciliation";
    const isOk = lastResult.outcome === "confirmed";
    return (
      <section
        role="status"
        aria-live="polite"
        className="mx-9 mb-6 rounded-lg border border-border-default bg-bg-card p-9 sm:mx-12"
      >
        <div className="flex items-start gap-5">
          <span className="inline-flex h-12 w-12 shrink-0 items-center justify-center rounded-md bg-bg-chip text-text-accent">
            {isOk ? (
              <CheckCircle2 aria-hidden="true" className="h-8 w-8" />
            ) : (
              <Clock3 aria-hidden="true" className="h-8 w-8" />
            )}
          </span>
          <div className="min-w-0 space-y-2">
            <p className="text-sm font-semibold text-text-primary">
              {isOk
                ? "Request confirmed"
                : isPendingRecon
                  ? "Checking with courier"
                  : "Support team notified"}
            </p>
            <p className="text-xs leading-body text-text-secondary">
              {lastResult.message}
            </p>
          </div>
        </div>
      </section>
    );
  }

  if (!pending) {
    return null;
  }

  const summaryItems = Object.entries(pending.payload_summary).filter(
    ([key]) => key !== "has_encrypted_draft",
  );

  return (
    <section
      aria-label="Confirm delivery request"
      className="mx-9 mb-6 rounded-lg border border-text-accent/30 bg-bg-card p-9 sm:mx-12"
    >
      <div className="flex items-start gap-5">
        <span className="inline-flex h-12 w-12 shrink-0 items-center justify-center rounded-md bg-bg-chip text-text-accent">
          <ShieldCheck aria-hidden="true" className="h-8 w-8" />
        </span>
        <div className="min-w-0 flex-1 space-y-4">
          <div>
            <h2 className="text-sm font-semibold text-text-primary">
              Please confirm: {pending.summary_label}
            </h2>
            <p className="mt-1 text-xs leading-body text-text-secondary">
              No change is sent to the courier until you tap Confirm below.
            </p>
          </div>

          {summaryItems.length > 0 ? (
            <dl className="grid grid-cols-1 gap-2 rounded-md border border-border-subtle bg-bg-page p-6 text-xs sm:grid-cols-2">
              {summaryItems.map(([key, value]) => (
                <div key={key} className="min-w-0">
                  <dt className="font-medium text-text-tertiary capitalize">
                    {key.replace(/_/g, " ")}
                  </dt>
                  <dd className="break-words font-medium text-text-primary">
                    {String(value)}
                  </dd>
                </div>
              ))}
            </dl>
          ) : null}

          <div className="flex flex-wrap gap-4">
            <button
              type="button"
              disabled={isSubmitting}
              onClick={onConfirm}
              className="inline-flex min-h-[44px] items-center justify-center rounded-md bg-text-accent px-10 text-xs font-semibold text-white transition-opacity disabled:opacity-60"
            >
              {isSubmitting ? "Confirming..." : "Confirm request"}
            </button>
            <button
              type="button"
              disabled={isSubmitting}
              onClick={onDismiss}
              className="inline-flex min-h-[44px] items-center justify-center rounded-md border border-border-default bg-bg-page px-10 text-xs font-semibold text-text-secondary disabled:opacity-60"
            >
              Not now
            </button>
          </div>
        </div>
      </div>
    </section>
  );
}

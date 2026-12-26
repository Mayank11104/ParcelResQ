import type { Metadata } from "next";
import Link from "next/link";

export const metadata: Metadata = {
  title: "Settings | ParcelResQ",
};

export default function SettingsPage() {
  return (
    <div className="space-y-10">
      <div>
        <h1 className="text-xl font-semibold text-text-primary">Settings</h1>
        <p className="mt-2 max-w-[68ch] text-sm text-text-secondary">
          Read-only workspace posture summary. Sensitive keys and credentials are managed strictly on the server and never exposed in the browser.
        </p>
      </div>

      <section className="grid grid-cols-1 gap-6 md:grid-cols-2">
        <div className="rounded-lg border border-border-subtle bg-bg-card p-10 space-y-3">
          <h2 className="text-base font-semibold text-text-primary">Delivery Desk Rules</h2>
          <p className="text-xs text-text-secondary">
            Time zone: <strong className="text-text-primary">Asia/Kolkata (IST)</strong>
          </p>
          <p className="text-xs text-text-secondary">
            Reattempt window: today through +3 days, excluding Sundays.
          </p>
          <p className="text-xs text-text-secondary">
            Reminder policy: one bounded follow-up during business hours before escalating to an operator.
          </p>
        </div>

        <div className="rounded-lg border border-border-subtle bg-bg-card p-10 space-y-3">
          <h2 className="text-base font-semibold text-text-primary">Safety &amp; Transport Controls</h2>
          <p className="text-xs text-text-secondary">
            Automated contact kill switches, backfill jobs, and polling checkpoints are managed in Operations Monitor.
          </p>
          <p className="text-xs text-text-secondary">
            Outbound customer messages remain stored locally until an external messaging channel is connected.
          </p>
          <div className="flex flex-wrap gap-3 pt-2">
            <Link
              href="/operations"
              className="inline-flex min-h-[40px] items-center rounded-md border border-border-default bg-bg-page px-7 text-xs font-semibold text-text-primary hover:bg-bg-chip"
            >
              Open Operations Monitor
            </Link>
            <Link
              href="/chat/session-preview"
              className="inline-flex min-h-[40px] items-center rounded-md border border-border-default bg-bg-page px-7 text-xs font-semibold text-text-primary hover:bg-bg-chip"
            >
              Open Customer Chat Preview
            </Link>
          </div>
        </div>
      </section>
    </div>
  );
}

import { Lock, Send, ShieldAlert, StickyNote } from "lucide-react";
import { formatIstDateTime } from "../formatters";
import type { ConversationInternalNote } from "../types";

interface TakeoverControlsProps {
  internalNotes: readonly ConversationInternalNote[];
  hasConversation: boolean;
}

/**
 * Operator takeover, direct reply, and separated internal notes controls.
 *
 * Actions remain strictly disabled until backend conversation support is enabled.
 * Internal notes are displayed in an isolated section clearly marked as private
 * to the operations team.
 */
export function TakeoverControls({
  internalNotes,
  hasConversation,
}: TakeoverControlsProps) {
  return (
    <div className="flex min-w-0 flex-col gap-10">
      <section
        aria-label="Conversation workflow actions"
        className="rounded-lg border border-border-subtle bg-bg-card p-11 sm:p-13"
      >
        <div className="mb-8 flex items-start justify-between gap-6">
          <div>
            <h2 className="text-base font-semibold text-text-primary">
              Conversation Actions
            </h2>
            <p className="mt-1 text-xs text-text-secondary">
              Hand off automated messaging or send a direct support reply.
            </p>
          </div>
          <span className="inline-flex shrink-0 items-center gap-3 rounded-pill border border-border-default bg-bg-chip px-6 py-2 text-[11px] font-medium text-text-secondary">
            <Lock aria-hidden="true" className="h-7 w-7" />
            <span>Preview Only</span>
          </span>
        </div>

        <div
          role="note"
          className="mb-9 flex items-start gap-5 rounded-md border border-border-subtle bg-bg-panel/80 p-8 text-xs text-text-secondary"
        >
          <ShieldAlert
            aria-hidden="true"
            className="mt-1 h-8 w-8 shrink-0 text-text-accent"
          />
          <span>
            {hasConversation
              ? "Live messaging actions are currently unavailable. Takeover, status changes, and replies are disabled until messaging is connected."
              : "Takeover, resolution, and reply actions are disabled until live customer messaging is enabled."}
          </span>
        </div>

        <div className="mb-10 flex flex-wrap gap-4">
          <button
            type="button"
            disabled
            aria-disabled="true"
            className="inline-flex min-h-[44px] items-center justify-center rounded-md border border-border-default bg-bg-strong px-9 text-xs font-medium text-text-tertiary opacity-70 cursor-not-allowed"
          >
            Take Over Conversation
          </button>
          <button
            type="button"
            disabled
            aria-disabled="true"
            className="inline-flex min-h-[44px] items-center justify-center rounded-md border border-border-default bg-bg-strong px-9 text-xs font-medium text-text-tertiary opacity-70 cursor-not-allowed"
          >
            Return to Automated Replies
          </button>
          <button
            type="button"
            disabled
            aria-disabled="true"
            className="inline-flex min-h-[44px] items-center justify-center rounded-md border border-border-default bg-bg-strong px-9 text-xs font-medium text-text-tertiary opacity-70 cursor-not-allowed"
          >
            Mark Resolved
          </button>
        </div>

        <div className="space-y-4 border-t border-border-subtle pt-9">
          <label
            htmlFor="operator-reply-composer"
            className="block text-xs font-semibold text-text-primary"
          >
            Operator Reply (Visible to Customer)
          </label>
          <textarea
            id="operator-reply-composer"
            rows={3}
            disabled
            aria-disabled="true"
            readOnly
            value=""
            placeholder="Replies are disabled until live customer messaging is connected."
            className="w-full resize-none rounded-md border border-border-default bg-bg-page p-8 text-sm text-text-tertiary placeholder:text-text-tertiary cursor-not-allowed"
          />
          <div className="flex justify-end">
            <button
              type="button"
              disabled
              aria-disabled="true"
              className="inline-flex min-h-[44px] items-center gap-4 rounded-md bg-bg-chip px-11 text-xs font-semibold text-text-tertiary opacity-75 cursor-not-allowed"
            >
              <Send aria-hidden="true" className="h-8 w-8" />
              <span>Send Operator Reply</span>
            </button>
          </div>
        </div>
      </section>

      <section
        aria-label="Internal team notes"
        className="rounded-lg border border-border-default bg-bg-panel/60 p-11 sm:p-13"
      >
        <div className="mb-7 flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-center gap-4">
            <StickyNote aria-hidden="true" className="h-9 w-9 text-text-accent" />
            <h2 className="text-base font-semibold text-text-primary">
              Internal Team Notes
            </h2>
          </div>
          <span className="rounded-pill border border-text-accent/25 bg-bg-card px-6 py-2 text-[11px] font-medium text-text-accent">
            Internal Only — Never Sent to Customer
          </span>
        </div>

        {internalNotes.length > 0 ? (
          <ul className="mb-9 space-y-5">
            {internalNotes.map((note) => (
              <li
                key={note.id}
                className="rounded-md border border-border-subtle bg-bg-card p-8"
              >
                <div className="mb-2 flex flex-wrap items-center justify-between gap-3 text-[11px] text-text-tertiary">
                  <span className="font-semibold text-text-primary">
                    {note.authorLabel}
                  </span>
                  <span>{formatIstDateTime(note.createdAt)}</span>
                </div>
                <p className="whitespace-pre-wrap break-words text-xs leading-body text-text-secondary">
                  {note.body}
                </p>
              </li>
            ))}
          </ul>
        ) : (
          <p className="mb-8 text-xs text-text-secondary">
            No internal team notes recorded for this conversation.
          </p>
        )}

        <div className="space-y-4 border-t border-border-subtle pt-8">
          <label
            htmlFor="operator-internal-note"
            className="block text-xs font-semibold text-text-primary"
          >
            Add Internal Note
          </label>
          <textarea
            id="operator-internal-note"
            rows={2}
            disabled
            aria-disabled="true"
            readOnly
            value=""
            placeholder="Adding internal notes is disabled until case messaging is enabled."
            className="w-full resize-none rounded-md border border-border-default bg-bg-card/80 p-8 text-sm text-text-tertiary placeholder:text-text-tertiary cursor-not-allowed"
          />
          <div className="flex justify-end">
            <button
              type="button"
              disabled
              aria-disabled="true"
              className="inline-flex min-h-[44px] items-center rounded-md border border-border-default bg-bg-card px-10 text-xs font-semibold text-text-tertiary opacity-75 cursor-not-allowed"
            >
              Add Internal Note
            </button>
          </div>
        </div>
      </section>
    </div>
  );
}

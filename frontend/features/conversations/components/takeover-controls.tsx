import {
  AlertCircle,
  Loader2,
  Lock,
  Send,
  ShieldAlert,
  StickyNote,
} from "lucide-react";
import { formatIstDateTime, formatNumber } from "../formatters";
import type { ConversationInternalNote } from "../types";

interface TakeoverControlsProps {
  internalNotes: readonly ConversationInternalNote[];
  hasConversation: boolean;
  notesLoading?: boolean;
  notesTotal?: number;
  hasMoreNotes?: boolean;
  loadingMoreNotes?: boolean;
  onLoadMoreNotes?: () => void;
  notesErrorMessage?: string | null;
  onRetryNotes?: () => void;
}

/**
 * Operator takeover, direct reply, and separated internal notes controls.
 *
 * Phase 3 keeps all interactive mutations strictly disabled (`Read-Only Preview`)
 * while loading real internal notes separately from customer-visible messages.
 */
export function TakeoverControls({
  internalNotes,
  hasConversation,
  notesLoading = false,
  notesTotal,
  hasMoreNotes = false,
  loadingMoreNotes = false,
  onLoadMoreNotes,
  notesErrorMessage = null,
  onRetryNotes,
}: TakeoverControlsProps) {
  const totalNotesCount =
    typeof notesTotal === "number" ? notesTotal : internalNotes.length;

  return (
    <div className="flex min-w-0 flex-col gap-10">
      <section
        aria-label="Conversation workflow actions"
        className="rounded-lg border border-border-subtle bg-bg-card p-11 sm:p-13"
      >
        <div className="mb-8 flex flex-wrap items-start justify-between gap-6">
          <div className="min-w-0">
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
              ? "Actions and replies are currently in read-only mode. Takeover, resolution, and direct replies are disabled in this view."
              : "Takeover, resolution, and reply actions are disabled in this view."}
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
            placeholder="Replies are currently disabled in read-only view."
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
        aria-label="Internal Notes — Not Visible to Customer"
        className="rounded-lg border border-border-default bg-bg-panel/60 p-11 sm:p-13"
      >
        <div className="mb-7 flex flex-wrap items-center justify-between gap-4">
          <div className="flex min-w-0 items-center gap-4">
            <StickyNote
              aria-hidden="true"
              className="h-9 w-9 shrink-0 text-text-accent"
            />
            <h2 className="text-base font-semibold text-text-primary break-words">
              Internal Notes — Not Visible to Customer
            </h2>
          </div>
          <span className="rounded-pill border border-text-accent/25 bg-bg-card px-6 py-2 text-[11px] font-medium text-text-accent">
            Internal Only — Never Sent to Customer
          </span>
        </div>

        {notesLoading ? (
          <div aria-busy="true" className="mb-8 space-y-4">
            <div className="h-[58px] w-full animate-pulse rounded-md bg-bg-card/80 motion-reduce:animate-none" />
            <div className="h-[58px] w-4/5 animate-pulse rounded-md bg-bg-card/80 motion-reduce:animate-none" />
          </div>
        ) : notesErrorMessage ? (
          <div
            role="alert"
            className="mb-8 flex flex-wrap items-center justify-between gap-4 rounded-md border border-[#D64545]/40 bg-error/15 p-8 text-xs text-text-primary"
          >
            <span className="flex min-w-0 items-center gap-4">
              <AlertCircle
                aria-hidden="true"
                className="h-9 w-9 shrink-0 text-[#991B1B]"
              />
              <span className="break-words">{notesErrorMessage}</span>
            </span>
            {onRetryNotes ? (
              <button
                type="button"
                onClick={onRetryNotes}
                className="inline-flex min-h-[44px] items-center rounded-md border border-border-strong bg-bg-card px-9 text-xs font-semibold text-text-primary hover:bg-bg-strong"
              >
                Try Again
              </button>
            ) : null}
          </div>
        ) : internalNotes.length > 0 ? (
          <div className="mb-9 space-y-6">
            <ul className="space-y-5">
              {internalNotes.map((note) => (
                <li
                  key={note.id}
                  className="rounded-md border border-border-subtle bg-bg-card p-8"
                >
                  <div className="mb-2 flex flex-wrap items-center justify-between gap-3 text-[11px] text-text-tertiary">
                    <span className="font-semibold text-text-primary">
                      {note.author_label ?? "Operations Team"}
                    </span>
                    <span>{formatIstDateTime(note.created_at)}</span>
                  </div>
                  <p className="whitespace-pre-wrap break-words text-xs leading-body text-text-secondary">
                    {note.note}
                  </p>
                </li>
              ))}
            </ul>

            {hasMoreNotes ? (
              <div className="flex flex-wrap items-center justify-between gap-4 border-t border-border-subtle pt-6">
                <span className="text-xs text-text-secondary">
                  Showing {formatNumber(internalNotes.length)} of{" "}
                  {formatNumber(totalNotesCount)} internal notes
                </span>
                {onLoadMoreNotes ? (
                  <button
                    type="button"
                    onClick={onLoadMoreNotes}
                    disabled={loadingMoreNotes}
                    className="inline-flex min-h-[44px] items-center gap-3 rounded-md border border-border-default bg-bg-card px-9 text-xs font-semibold text-text-primary transition-colors hover:bg-bg-chip disabled:cursor-not-allowed disabled:opacity-60"
                  >
                    {loadingMoreNotes ? (
                      <Loader2
                        aria-hidden="true"
                        className="h-8 w-8 animate-spin motion-reduce:animate-none"
                      />
                    ) : null}
                    <span>
                      {loadingMoreNotes ? "Loading notes..." : "Load More Notes"}
                    </span>
                  </button>
                ) : null}
              </div>
            ) : null}
          </div>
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
            placeholder="Adding internal notes is disabled in read-only view."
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

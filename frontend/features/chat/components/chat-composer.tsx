import { OctagonX, SendHorizontal } from "lucide-react";
import type { CustomerChatLocaleCopy } from "../types";

interface ChatComposerProps {
  locale: CustomerChatLocaleCopy;
  errorMessage?: string | null;
  liveEnabled?: boolean;
  value?: string;
  isSubmitting?: boolean;
  onChange?: (next: string) => void;
  onSend?: () => void;
  onStop?: () => void;
}

/**
 * Customer message composer.
 * Stays strictly disabled unless connected to a verified live customer session.
 */
export function ChatComposer({
  locale,
  errorMessage,
  liveEnabled = false,
  value = "",
  isSubmitting = false,
  onChange,
  onSend,
  onStop,
}: ChatComposerProps) {
  const canSend = liveEnabled && !isSubmitting && value.trim().length > 0 && value.length <= 2000;

  return (
    <footer className="border-t border-border-subtle bg-bg-card px-9 py-8 sm:px-12">
      <div className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <label
            htmlFor="customer-chat-input"
            className="block text-xs font-medium text-text-secondary"
          >
            {locale.composerLabel}
          </label>
          {liveEnabled && onStop ? (
            <button
              type="button"
              disabled={isSubmitting}
              onClick={onStop}
              className="inline-flex min-h-[36px] items-center gap-2 rounded-md border border-border-default bg-bg-page px-6 text-[11px] font-semibold text-text-secondary hover:text-text-primary disabled:opacity-60"
            >
              <OctagonX aria-hidden="true" className="h-6 w-6" />
              <span>STOP updates</span>
            </button>
          ) : null}
        </div>

        <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:gap-5">
          <textarea
            id="customer-chat-input"
            rows={2}
            maxLength={2000}
            disabled={!liveEnabled || isSubmitting}
            aria-disabled={!liveEnabled || isSubmitting}
            readOnly={!liveEnabled}
            value={liveEnabled ? value : ""}
            onChange={(e) => onChange?.(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey && canSend) {
                e.preventDefault();
                onSend?.();
              }
            }}
            placeholder={locale.composerPlaceholder}
            className={`min-h-[44px] w-full resize-none rounded-md border border-border-default bg-bg-page p-7 text-sm placeholder:text-text-tertiary ${
              liveEnabled
                ? "text-text-primary focus:border-text-accent focus:outline-none"
                : "text-text-tertiary cursor-not-allowed"
            }`}
          />

          <button
            type="button"
            disabled={!canSend}
            aria-disabled={!canSend}
            aria-label={locale.sendButtonLabel}
            onClick={() => {
              if (canSend) {
                onSend?.();
              }
            }}
            className={`inline-flex min-h-[44px] min-w-[44px] shrink-0 items-center justify-center gap-3 rounded-md px-9 text-xs font-semibold ${
              canSend
                ? "bg-text-accent text-white hover:opacity-95"
                : "bg-bg-chip text-text-tertiary opacity-75 cursor-not-allowed"
            }`}
          >
            <SendHorizontal aria-hidden="true" className="h-9 w-9" />
            <span>{isSubmitting ? "Sending..." : locale.sendButtonLabel}</span>
          </button>
        </div>

        <p
          role={errorMessage ? "alert" : undefined}
          className={`text-xs leading-body ${
            errorMessage ? "font-medium text-text-primary" : "text-text-tertiary"
          }`}
        >
          {errorMessage ??
            (liveEnabled
              ? `${value.length}/2000 characters`
              : locale.composerDisabledNotice)}
        </p>

        <p className="text-[11px] leading-body text-text-tertiary">
          {locale.privacyNotice}
        </p>
      </div>
    </footer>
  );
}

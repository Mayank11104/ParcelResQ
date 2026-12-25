import { SendHorizontal } from "lucide-react";
import type { CustomerChatLocaleCopy } from "../types";

interface ChatComposerProps {
  locale: CustomerChatLocaleCopy;
  errorMessage?: string | null;
}

/**
 * Customer message composer.
 * Kept strictly disabled until live customer messaging is connected.
 */
export function ChatComposer({ locale, errorMessage }: ChatComposerProps) {
  return (
    <footer className="border-t border-border-subtle bg-bg-card px-9 py-8 sm:px-12">
      <div className="space-y-4">
        <label
          htmlFor="customer-chat-input"
          className="block text-xs font-medium text-text-secondary"
        >
          {locale.composerLabel}
        </label>

        <div className="flex items-end gap-5">
          <textarea
            id="customer-chat-input"
            rows={2}
            disabled
            aria-disabled="true"
            readOnly
            value=""
            placeholder={locale.composerPlaceholder}
            className="min-h-[44px] w-full resize-none rounded-md border border-border-default bg-bg-page p-7 text-sm text-text-tertiary placeholder:text-text-tertiary cursor-not-allowed"
          />

          <button
            type="button"
            disabled
            aria-disabled="true"
            aria-label={locale.sendButtonLabel}
            className="inline-flex min-h-[44px] min-w-[44px] shrink-0 items-center justify-center gap-3 rounded-md bg-bg-chip px-9 text-xs font-semibold text-text-tertiary opacity-75 cursor-not-allowed"
          >
            <SendHorizontal aria-hidden="true" className="h-9 w-9" />
            <span>{locale.sendButtonLabel}</span>
          </button>
        </div>

        <p
          role={errorMessage ? "alert" : undefined}
          className="text-xs leading-body text-text-tertiary"
        >
          {errorMessage ?? locale.composerDisabledNotice}
        </p>

        <p className="text-[11px] leading-body text-text-tertiary">
          {locale.privacyNotice}
        </p>
      </div>
    </footer>
  );
}

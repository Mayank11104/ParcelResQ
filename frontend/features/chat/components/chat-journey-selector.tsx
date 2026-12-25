import { ChevronDown, Info } from "lucide-react";
import type { CustomerChatLocaleCopy } from "../types";

interface ChatJourneySelectorProps {
  locale: CustomerChatLocaleCopy;
  showJourneyGuidance?: boolean;
}

export function ChatJourneySelector({
  locale,
  showJourneyGuidance = true,
}: ChatJourneySelectorProps) {
  return (
    <section
      aria-label={locale.quickRepliesHeading}
      className="border-t border-border-subtle bg-bg-card px-9 py-8 sm:px-12"
    >
      <div className="space-y-2">
        <h2 className="text-sm font-semibold text-text-primary">
          {locale.quickRepliesHeading}
        </h2>
        <p className="text-xs text-text-secondary">
          {locale.quickRepliesSubheading}
        </p>
      </div>

      <div
        role="group"
        aria-label={locale.quickRepliesHeading}
        className="mt-7 flex flex-wrap gap-4"
      >
        {locale.journeys.map((journey) => (
          <button
            key={journey.id}
            type="button"
            disabled
            aria-disabled="true"
            data-journey-id={journey.id}
            title={journey.guidanceText}
            className="inline-flex min-h-[44px] items-center rounded-pill border border-border-default bg-bg-panel/80 px-8 py-3 text-left text-xs font-medium text-text-tertiary opacity-80 cursor-not-allowed"
          >
            {journey.quickReplyLabel}
          </button>
        ))}
      </div>

      <p className="mt-6 flex items-start gap-3 text-[11px] leading-body text-text-tertiary">
        <Info aria-hidden="true" className="mt-1 h-7 w-7 shrink-0" />
        <span>{locale.quickRepliesDisabledNotice}</span>
      </p>

      {showJourneyGuidance ? (
        <details className="mt-6 rounded-md border border-border-subtle bg-bg-page p-7">
          <summary className="flex min-h-[44px] cursor-pointer items-center justify-between gap-4 text-xs font-medium text-text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-border-focus">
            <span>{locale.journeyDetailsToggleLabel}</span>
            <ChevronDown aria-hidden="true" className="h-8 w-8 text-text-secondary" />
          </summary>
          <ul className="mt-5 grid grid-cols-1 gap-5 sm:grid-cols-2">
            {locale.journeys.map((journey) => (
              <li
                key={journey.id}
                className="rounded-md border border-border-subtle bg-bg-card p-6"
              >
                <p className="text-xs font-semibold text-text-primary">
                  {journey.title}
                </p>
                <p className="mt-2 text-xs leading-body text-text-secondary">
                  {journey.guidanceText}
                </p>
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </section>
  );
}

import { Bot, Headset, ShieldAlert, User } from "lucide-react";
import type {
  CustomerChatLocaleCopy,
  CustomerChatMessage,
  CustomerChatViewStatus,
} from "../types";

interface ChatMessageListProps {
  status: CustomerChatViewStatus;
  locale: CustomerChatLocaleCopy;
  messages: readonly CustomerChatMessage[];
  statusMessage?: string;
}

function formatChatTimeIst(iso: string): string {
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) {
    return iso;
  }
  return `${new Intl.DateTimeFormat("en-IN", {
    timeZone: "Asia/Kolkata",
    hour: "2-digit",
    minute: "2-digit",
    hour12: true,
  }).format(parsed)} IST`;
}

export function ChatMessageList({
  status,
  locale,
  messages,
  statusMessage,
}: ChatMessageListProps) {
  if (status === "loading") {
    return (
      <div
        aria-label="Loading messages"
        className="flex flex-1 flex-col gap-6 p-9 sm:p-12"
      >
        <div className="h-[64px] w-3/4 animate-pulse rounded-lg bg-bg-card motion-reduce:animate-none" />
        <div className="ml-auto h-[56px] w-2/3 animate-pulse rounded-lg bg-mint/25 motion-reduce:animate-none" />
      </div>
    );
  }

  if (status === "unavailable") {
    return (
      <div className="flex flex-1 flex-col items-start justify-center p-9 sm:p-12">
        <div
          role="status"
          className="w-full rounded-lg border border-border-default bg-bg-card p-11 sm:p-13"
        >
          <div className="flex items-start gap-5">
            <span className="inline-flex h-14 w-14 shrink-0 items-center justify-center rounded-md bg-bg-chip text-text-accent">
              <ShieldAlert aria-hidden="true" className="h-9 w-9" />
            </span>
            <div className="min-w-0 space-y-3">
              <h2 className="text-base font-semibold text-text-primary">
                {locale.unavailableTitle}
              </h2>
              <p className="text-sm leading-body text-text-secondary">
                {statusMessage ?? locale.unavailableDescription}
              </p>
            </div>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div
      role="log"
      aria-live="polite"
      aria-relevant="additions"
      aria-label="Delivery support messages"
      className="flex flex-1 flex-col gap-7 p-9 sm:p-12"
    >
      {messages.length === 0 ? (
        <div className="rounded-lg border border-border-subtle bg-bg-card p-9 text-sm text-text-secondary">
          {locale.emptyThreadMessage}
        </div>
      ) : (
        messages.map((message) => {
          if (message.senderRole === "system") {
            return (
              <div
                key={message.id}
                data-chat-role="system"
                className="mx-auto max-w-[92%] rounded-pill border border-border-subtle bg-bg-chip px-8 py-4 text-center text-xs text-text-secondary"
              >
                <span className="break-words font-medium text-text-primary">
                  {message.body}
                </span>
                <span className="mx-3 text-text-tertiary">•</span>
                <span className="text-text-tertiary">
                  {formatChatTimeIst(message.timestamp)}
                </span>
              </div>
            );
          }

          const isCustomer = message.senderRole === "customer";
          const isOperator = message.senderRole === "operator";
          const senderTitle =
            message.senderLabel || locale.roleLabels[message.senderRole];

          return (
            <div
              key={message.id}
              data-chat-role={message.senderRole}
              className={`flex flex-col ${isCustomer ? "items-end" : "items-start"}`}
            >
              <article
                className={`max-w-[90%] min-w-0 rounded-lg border px-10 py-8 sm:max-w-[80%] ${
                  isCustomer
                    ? "border-text-accent/25 bg-mint/25 text-text-primary"
                    : isOperator
                      ? "border-border-default bg-bg-strong text-text-primary"
                      : "border-border-default bg-bg-card text-text-primary"
                }`}
              >
                <div className="mb-3 flex items-center gap-3 text-[11px] font-medium text-text-secondary">
                  {isCustomer ? (
                    <User aria-hidden="true" className="h-7 w-7 text-text-accent" />
                  ) : isOperator ? (
                    <Headset aria-hidden="true" className="h-7 w-7 text-text-accent" />
                  ) : (
                    <Bot aria-hidden="true" className="h-7 w-7 text-text-accent" />
                  )}
                  <span>{senderTitle}</span>
                </div>

                <p className="whitespace-pre-wrap break-words text-sm leading-body text-text-primary">
                  {message.body}
                </p>

                <div className="mt-4 flex flex-wrap items-center justify-end gap-4 text-[11px] text-text-tertiary">
                  <span>{formatChatTimeIst(message.timestamp)}</span>
                  {isCustomer ? (
                    <span className="font-medium text-text-secondary">
                      • {locale.stateLabels[message.state]}
                    </span>
                  ) : null}
                </div>
              </article>
            </div>
          );
        })
      )}
    </div>
  );
}

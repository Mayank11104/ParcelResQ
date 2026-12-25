import { Bot, Headset, MessageSquare, User } from "lucide-react";
import {
  formatIstDateTime,
  getBadgeToneClasses,
  getConversationStatusMeta,
  getMessageDeliveryStateLabel,
  getMessageRoleLabel,
} from "../formatters";
import type { ConversationDetail, ConversationsViewStatus } from "../types";

interface ConversationThreadProps {
  status: ConversationsViewStatus;
  conversation: ConversationDetail | null;
  statusMessage?: string;
}

export function ConversationThread({
  status,
  conversation,
  statusMessage,
}: ConversationThreadProps) {
  if (status === "loading") {
    return (
      <section
        aria-label="Conversation transcript"
        className="flex min-w-0 flex-col rounded-lg border border-border-subtle bg-bg-card p-11"
      >
        <div className="mb-9 h-[52px] w-2/3 animate-pulse rounded-md bg-bg-panel/70 motion-reduce:animate-none" />
        <div className="space-y-6">
          <div className="h-[68px] w-3/4 animate-pulse rounded-md bg-bg-panel/60 motion-reduce:animate-none" />
          <div className="ml-auto h-[68px] w-3/4 animate-pulse rounded-md bg-bg-panel/60 motion-reduce:animate-none" />
          <div className="h-[52px] w-1/2 animate-pulse rounded-md bg-bg-panel/60 motion-reduce:animate-none" />
        </div>
      </section>
    );
  }

  if (!conversation) {
    return (
      <section
        aria-label="Conversation transcript"
        className="flex min-w-0 flex-col items-start gap-6 rounded-lg border border-border-subtle bg-bg-card p-11 sm:p-13"
      >
        <span className="inline-flex h-15 w-15 items-center justify-center rounded-md bg-bg-chip text-text-accent">
          <MessageSquare aria-hidden="true" className="h-11 w-11" />
        </span>
        <div className="space-y-3">
          <h2 className="text-base font-semibold text-text-primary">
            {status === "unavailable"
              ? "Conversation view is unavailable"
              : "No conversation selected"}
          </h2>
          <p className="max-w-[58ch] text-sm leading-body text-text-secondary">
            {statusMessage ??
              (status === "unavailable"
                ? "Customer messaging is not connected yet, so individual message history cannot be loaded."
                : "Select a conversation from the inbox once customer threads are available.")}
          </p>
        </div>
      </section>
    );
  }

  const statusMeta = getConversationStatusMeta(conversation.summary.status);

  return (
    <section
      aria-label="Conversation transcript"
      className="flex min-w-0 flex-col rounded-lg border border-border-subtle bg-bg-card"
    >
      <header className="flex flex-wrap items-center justify-between gap-6 border-b border-border-subtle px-11 py-9 sm:px-13">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-4">
            <h2 className="text-lg font-semibold text-text-primary">
              {conversation.summary.customerDisplayName}
            </h2>
            <span
              className={`inline-flex items-center rounded-pill border px-6 py-2 text-xs font-medium ${getBadgeToneClasses(
                statusMeta.tone,
              )}`}
            >
              {statusMeta.label}
            </span>
          </div>
          <p className="mt-2 font-mono text-xs text-text-secondary">
            AWB {conversation.summary.awb}
          </p>
        </div>

        <span className="rounded-pill bg-bg-panel px-7 py-3 text-xs font-medium text-text-secondary">
          {conversation.automationPaused
            ? "Automated Replies Paused"
            : "Automated Assistant Active"}
        </span>
      </header>

      <div
        role="log"
        aria-live="polite"
        aria-relevant="additions"
        aria-label="Messages in conversation"
        className="flex flex-col gap-7 p-11 sm:p-13"
      >
        {conversation.messages.length === 0 ? (
          <p className="rounded-md border border-border-subtle bg-bg-page p-9 text-sm text-text-secondary">
            No customer or assistant messages recorded in this conversation yet.
          </p>
        ) : (
          conversation.messages.map((message) => {
            if (message.senderRole === "system") {
              return (
                <div
                  key={message.id}
                  data-sender-role="system"
                  className="mx-auto max-w-[90%] rounded-pill border border-border-subtle bg-bg-chip px-9 py-4 text-center text-xs text-text-secondary"
                >
                  <span className="break-words font-medium text-text-primary">
                    {message.body}
                  </span>
                  <span className="mx-3 text-text-tertiary">•</span>
                  <span className="text-text-tertiary">
                    {formatIstDateTime(message.timestamp)}
                  </span>
                </div>
              );
            }

            const isCustomer = message.senderRole === "customer";
            const isOperator = message.senderRole === "operator";
            const deliveryLabel = isCustomer
              ? null
              : getMessageDeliveryStateLabel(message.deliveryState);

            return (
              <div
                key={message.id}
                data-sender-role={message.senderRole}
                className={`flex flex-col ${
                  isCustomer ? "items-start" : "items-end"
                }`}
              >
                <article
                  className={`max-w-[92%] min-w-0 rounded-lg border px-10 py-8 sm:max-w-[82%] ${
                    isCustomer
                      ? "border-border-default bg-bg-card text-text-primary"
                      : isOperator
                        ? "border-text-accent/25 bg-mint/20 text-text-primary"
                        : "border-border-subtle bg-bg-strong text-text-primary"
                  }`}
                >
                  <div className="mb-3 flex flex-wrap items-center gap-4 text-[11px] font-medium text-text-secondary">
                    <span className="inline-flex items-center gap-3">
                      {isCustomer ? (
                        <User aria-hidden="true" className="h-7 w-7" />
                      ) : isOperator ? (
                        <Headset aria-hidden="true" className="h-7 w-7 text-text-accent" />
                      ) : (
                        <Bot aria-hidden="true" className="h-7 w-7 text-text-accent" />
                      )}
                      <span>
                        {message.senderLabel ||
                          getMessageRoleLabel(message.senderRole)}
                      </span>
                    </span>
                  </div>

                  <p className="whitespace-pre-wrap break-words text-sm leading-body text-text-primary">
                    {message.body}
                  </p>

                  <div className="mt-4 flex flex-wrap items-center justify-end gap-4 text-[11px] text-text-tertiary">
                    <span>{formatIstDateTime(message.timestamp)}</span>
                    {deliveryLabel ? (
                      <span className="font-medium text-text-secondary">
                        • {deliveryLabel}
                      </span>
                    ) : null}
                  </div>
                </article>
              </div>
            );
          })
        )}
      </div>
    </section>
  );
}

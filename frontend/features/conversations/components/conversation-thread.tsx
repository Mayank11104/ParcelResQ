import { AlertCircle, Bot, Headset, Loader2, MessageSquare, User } from "lucide-react";
import {
  formatIstDateTime,
  formatNumber,
  getBadgeToneClasses,
  getConversationStatusMeta,
  getMessageDeliveryStateLabel,
  getMessageRoleLabel,
  getTakeoverStatusMeta,
} from "../formatters";
import type { ConversationThreadBundle, ConversationsViewStatus } from "../types";

interface ConversationThreadProps {
  status: ConversationsViewStatus;
  conversation: ConversationThreadBundle | null;
  statusMessage?: string;
  messagesTotal?: number;
  hasMoreMessages?: boolean;
  loadingMoreMessages?: boolean;
  onLoadMoreMessages?: () => void;
  messagesErrorMessage?: string | null;
  onRetryMessages?: () => void;
}

export function ConversationThread({
  status,
  conversation,
  statusMessage,
  messagesTotal,
  hasMoreMessages = false,
  loadingMoreMessages = false,
  onLoadMoreMessages,
  messagesErrorMessage = null,
  onRetryMessages,
}: ConversationThreadProps) {
  if (status === "loading") {
    return (
      <section
        aria-label="Conversation transcript"
        aria-busy="true"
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
          <p className="max-w-[58ch] text-sm leading-body text-text-secondary break-words">
            {statusMessage ??
              (status === "unavailable"
                ? "Unable to load this conversation right now."
                : "Select a conversation from the inbox once customer threads are available.")}
          </p>
        </div>
      </section>
    );
  }

  const { detail, messages } = conversation;
  const statusMeta = getConversationStatusMeta(detail.status);
  const takeoverMeta = getTakeoverStatusMeta(
    detail.human_takeover,
    detail.assigned_operator,
  );
  const customerHeading =
    detail.shipment_context?.customer_display_name || `AWB ${detail.awb}`;
  const totalCount =
    typeof messagesTotal === "number" ? messagesTotal : messages.length;

  return (
    <section
      aria-label="Conversation transcript"
      className="flex min-w-0 flex-col rounded-lg border border-border-subtle bg-bg-card"
    >
      <header className="flex flex-wrap items-center justify-between gap-6 border-b border-border-subtle px-11 py-9 sm:px-13">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-4">
            <h2 className="text-lg font-semibold text-text-primary break-words">
              {customerHeading}
            </h2>
            <span
              className={`inline-flex items-center rounded-pill border px-6 py-2 text-xs font-medium ${getBadgeToneClasses(
                statusMeta.tone,
              )}`}
            >
              {statusMeta.label}
            </span>
          </div>
          <p className="mt-2 break-all font-mono text-xs text-text-secondary">
            AWB {detail.awb}
          </p>
        </div>

        <span
          className={`rounded-pill border px-7 py-3 text-xs font-medium ${getBadgeToneClasses(
            takeoverMeta.tone,
          )}`}
        >
          {takeoverMeta.detailLabel}
        </span>
      </header>

      <div
        role="log"
        aria-live="polite"
        aria-relevant="additions"
        aria-label="Messages in conversation"
        className="flex flex-col gap-7 p-11 sm:p-13"
      >
        {messagesErrorMessage ? (
          <div
            role="alert"
            className="flex flex-wrap items-center justify-between gap-4 rounded-md border border-[#D64545]/40 bg-error/15 p-8 text-xs text-text-primary"
          >
            <span className="flex min-w-0 items-center gap-4">
              <AlertCircle
                aria-hidden="true"
                className="h-9 w-9 shrink-0 text-[#991B1B]"
              />
              <span className="break-words">{messagesErrorMessage}</span>
            </span>
            {onRetryMessages ? (
              <button
                type="button"
                onClick={onRetryMessages}
                className="inline-flex min-h-[44px] items-center rounded-md border border-border-strong bg-bg-card px-9 text-xs font-semibold text-text-primary hover:bg-bg-strong"
              >
                Try Again
              </button>
            ) : null}
          </div>
        ) : messages.length === 0 ? (
          <p className="rounded-md border border-border-subtle bg-bg-page p-9 text-sm text-text-secondary">
            No customer or assistant messages recorded in this conversation yet.
          </p>
        ) : (
          messages.map((message) => {
            if (message.sender_role === "system") {
              return (
                <div
                  key={message.id}
                  data-sender-role="system"
                  className="mx-auto max-w-[90%] rounded-pill border border-border-subtle bg-bg-chip px-9 py-4 text-center text-xs text-text-secondary"
                >
                  <span className="break-words font-medium text-text-primary">
                    {message.content}
                  </span>
                  <span className="mx-3 text-text-tertiary">•</span>
                  <span className="text-text-tertiary">
                    {formatIstDateTime(message.created_at)}
                  </span>
                </div>
              );
            }

            const isCustomer = message.sender_role === "customer";
            const isOperator = message.sender_role === "operator";
            const deliveryLabel = isCustomer
              ? null
              : getMessageDeliveryStateLabel(message.delivery_state);

            return (
              <div
                key={message.id}
                data-sender-role={message.sender_role}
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
                        <Headset
                          aria-hidden="true"
                          className="h-7 w-7 text-text-accent"
                        />
                      ) : (
                        <Bot
                          aria-hidden="true"
                          className="h-7 w-7 text-text-accent"
                        />
                      )}
                      <span>{getMessageRoleLabel(message.sender_role)}</span>
                    </span>
                  </div>

                  <p className="whitespace-pre-wrap break-words text-sm leading-body text-text-primary">
                    {message.content}
                  </p>

                  <div className="mt-4 flex flex-wrap items-center justify-end gap-4 text-[11px] text-text-tertiary">
                    <span>{formatIstDateTime(message.created_at)}</span>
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

        {hasMoreMessages ? (
          <div className="flex flex-wrap items-center justify-between gap-4 border-t border-border-subtle pt-7">
            <span className="text-xs text-text-secondary">
              Showing {formatNumber(messages.length)} of{" "}
              {formatNumber(totalCount)} messages
            </span>
            {onLoadMoreMessages ? (
              <button
                type="button"
                onClick={onLoadMoreMessages}
                disabled={loadingMoreMessages}
                className="inline-flex min-h-[44px] items-center gap-3 rounded-md border border-border-default bg-bg-page px-9 text-xs font-semibold text-text-primary transition-colors hover:bg-bg-chip disabled:cursor-not-allowed disabled:opacity-60"
              >
                {loadingMoreMessages ? (
                  <Loader2
                    aria-hidden="true"
                    className="h-8 w-8 animate-spin motion-reduce:animate-none"
                  />
                ) : null}
                <span>
                  {loadingMoreMessages
                    ? "Loading messages..."
                    : "Load More Messages"}
                </span>
              </button>
            ) : null}
          </div>
        ) : null}
      </div>
    </section>
  );
}

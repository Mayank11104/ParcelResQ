"use client";

import Link from "next/link";
import { ArrowRight, Inbox, MessageSquareOff, UserCheck } from "lucide-react";
import {
  formatConversationLanguage,
  formatLastMessageTimestamp,
  formatNumber,
  getBadgeToneClasses,
  getConversationStatusMeta,
} from "../formatters";
import type { ConversationSummary, ConversationsViewStatus } from "../types";

interface ConversationListProps {
  status: ConversationsViewStatus;
  conversations: readonly ConversationSummary[];
  selectedId: string | null;
  hasActiveFilters: boolean;
  totalCount?: number | null;
  statusMessage?: string;
  requiresSignIn?: boolean;
  onSelectConversation?: (id: string) => void;
  onClearFilters?: () => void;
  onRetry?: () => void;
}

export function ConversationList({
  status,
  conversations,
  selectedId,
  hasActiveFilters,
  totalCount = null,
  statusMessage,
  requiresSignIn = false,
  onSelectConversation,
  onClearFilters,
  onRetry,
}: ConversationListProps) {
  const effectiveTotal =
    typeof totalCount === "number" ? totalCount : conversations.length;

  return (
    <section
      aria-label="Customer conversation threads"
      className="flex min-w-0 flex-col rounded-lg border border-border-subtle bg-bg-card"
    >
      <div className="flex flex-wrap items-center justify-between gap-6 border-b border-border-subtle px-11 py-9 sm:px-13">
        <div className="min-w-0">
          <h2 className="text-base font-semibold text-text-primary">
            Inbox Threads
          </h2>
          <p className="text-xs text-text-secondary">
            {status === "loading"
              ? "Loading conversation queue..."
              : status === "unavailable"
                ? "Unable to display live conversation threads right now"
                : `${formatNumber(effectiveTotal)} ${effectiveTotal === 1 ? "conversation" : "conversations"}`}
          </p>
        </div>
      </div>

      {status === "loading" ? (
        <div
          aria-label="Loading conversations"
          aria-busy="true"
          className="space-y-6 p-11"
        >
          {[0, 1, 2].map((index) => (
            <div
              key={index}
              className="h-[88px] w-full animate-pulse rounded-md border border-border-subtle bg-bg-panel/60 motion-reduce:animate-none"
            />
          ))}
        </div>
      ) : null}

      {status === "unavailable" ? (
        <div className="flex flex-col items-start gap-6 p-11 sm:p-13">
          <span className="inline-flex h-15 w-15 items-center justify-center rounded-md bg-bg-chip text-text-accent">
            <MessageSquareOff aria-hidden="true" className="h-11 w-11" />
          </span>
          <div className="space-y-3">
            <p className="text-sm font-semibold text-text-primary">
              Customer conversations unavailable
            </p>
            <p className="text-xs leading-body text-text-secondary break-words">
              {statusMessage ??
                "Unable to load customer conversations right now. Please try again."}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-4">
            {requiresSignIn ? (
              <Link
                href="/login"
                className="inline-flex min-h-[44px] items-center rounded-md bg-bg-dark px-11 text-xs font-semibold text-text-inverse transition-colors hover:bg-text-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-border-focus"
              >
                Sign in again
              </Link>
            ) : onRetry ? (
              <button
                type="button"
                onClick={onRetry}
                className="inline-flex min-h-[44px] items-center rounded-md border border-border-strong bg-bg-page px-11 text-xs font-semibold text-text-primary transition-colors hover:bg-bg-chip focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-border-focus"
              >
                Try Again
              </button>
            ) : null}
            <Link
              href="/ndr"
              className="inline-flex min-h-[44px] items-center rounded-md border border-border-default bg-bg-page px-9 text-xs font-medium text-text-primary transition-colors hover:bg-bg-chip focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-border-focus"
            >
              Review Delivery Issues
            </Link>
          </div>
        </div>
      ) : null}

      {status === "empty" || (status === "ready" && conversations.length === 0) ? (
        <div className="flex flex-col items-start gap-6 p-11 sm:p-13">
          <span className="inline-flex h-15 w-15 items-center justify-center rounded-md bg-bg-chip text-text-accent">
            <Inbox aria-hidden="true" className="h-11 w-11" />
          </span>
          <div className="space-y-3">
            <p className="text-sm font-semibold text-text-primary">
              {hasActiveFilters
                ? "No matching conversations"
                : "No conversations yet"}
            </p>
            <p className="text-xs leading-body text-text-secondary">
              {hasActiveFilters
                ? "No conversations match the selected status filter or exact AWB search."
                : statusMessage ??
                  "Customer conversations will appear here once delivery support threads are created."}
            </p>
          </div>
          {hasActiveFilters && onClearFilters ? (
            <button
              type="button"
              onClick={onClearFilters}
              className="inline-flex min-h-[44px] items-center rounded-md border border-border-default bg-bg-page px-9 text-xs font-medium text-text-primary transition-colors hover:bg-bg-chip focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-border-focus"
            >
              Clear Filters
            </button>
          ) : (
            <Link
              href="/ndr"
              className="inline-flex min-h-[44px] items-center rounded-md border border-border-default bg-bg-page px-9 text-xs font-medium text-text-primary transition-colors hover:bg-bg-chip focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-border-focus"
            >
              View Delivery Issues
            </Link>
          )}
        </div>
      ) : null}

      {status === "ready" && conversations.length > 0 ? (
        <ul className="divide-y divide-border-subtle">
          {conversations.map((conversation) => {
            const isSelected = conversation.id === selectedId;
            const statusMeta = getConversationStatusMeta(conversation.status);
            const unreadLabel =
              conversation.unread_operator_count > 0
                ? `${formatNumber(conversation.unread_operator_count)} unread`
                : null;

            const innerContent = (
              <div className="flex w-full min-w-0 flex-col gap-5 text-left">
                <div className="flex flex-wrap items-start justify-between gap-4">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-4">
                      <span className="break-all font-mono text-sm font-semibold text-text-primary">
                        {conversation.awb}
                      </span>
                      {conversation.human_takeover ? (
                        <span
                          title="Human takeover active"
                          className="inline-flex items-center gap-2 rounded-pill bg-coral/25 px-5 py-1 text-[11px] font-medium text-text-primary"
                        >
                          <UserCheck aria-hidden="true" className="h-7 w-7" />
                          <span>
                            {conversation.assigned_operator
                              ? `Human Takeover · ${conversation.assigned_operator}`
                              : "Human Takeover"}
                          </span>
                        </span>
                      ) : null}
                    </div>
                  </div>

                  <div className="flex shrink-0 items-center gap-3">
                    {unreadLabel ? (
                      <span className="inline-flex items-center rounded-pill bg-bg-dark px-6 py-2 text-[11px] font-semibold text-text-inverse">
                        {unreadLabel}
                      </span>
                    ) : null}
                    {!onSelectConversation ? (
                      <ArrowRight
                        aria-hidden="true"
                        className="h-8 w-8 text-text-tertiary"
                      />
                    ) : null}
                  </div>
                </div>

                <p className="line-clamp-2 break-words text-xs leading-body text-text-secondary">
                  {conversation.last_message_preview ??
                    "No customer or agent messages yet."}
                </p>

                <div className="flex flex-wrap items-center justify-between gap-4">
                  <div className="flex flex-wrap items-center gap-3">
                    <span
                      className={`inline-flex items-center rounded-pill border px-6 py-1 text-[11px] font-medium ${getBadgeToneClasses(
                        statusMeta.tone,
                      )}`}
                    >
                      {statusMeta.label}
                    </span>
                    <span className="inline-flex items-center rounded-pill border border-border-subtle bg-bg-page px-5 py-1 text-[11px] text-text-secondary">
                      {formatConversationLanguage(conversation.preferred_language)}
                    </span>
                  </div>

                  <span className="text-[11px] tabular-nums text-text-tertiary">
                    {formatLastMessageTimestamp(conversation.last_message_at)}
                  </span>
                </div>
              </div>
            );

            return (
              <li key={conversation.id}>
                {onSelectConversation ? (
                  <button
                    type="button"
                    onClick={() => onSelectConversation(conversation.id)}
                    aria-current={isSelected ? "true" : undefined}
                    className={`flex min-h-[44px] w-full p-11 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-border-focus ${
                      isSelected
                        ? "bg-bg-panel"
                        : "bg-bg-card hover:bg-bg-page"
                    }`}
                  >
                    {innerContent}
                  </button>
                ) : (
                  <Link
                    href={`/conversations/${encodeURIComponent(conversation.id)}`}
                    aria-current={isSelected ? "page" : undefined}
                    className={`flex min-h-[44px] w-full p-11 transition-colors hover:bg-bg-page focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-border-focus sm:px-13 ${
                      isSelected ? "bg-bg-panel" : "bg-bg-card"
                    }`}
                  >
                    {innerContent}
                  </Link>
                )}
              </li>
            );
          })}
        </ul>
      ) : null}
    </section>
  );
}

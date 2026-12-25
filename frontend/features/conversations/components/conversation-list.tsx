"use client";

import Link from "next/link";
import { Inbox, MessageSquareOff, UserCheck } from "lucide-react";
import {
  formatIstDateTime,
  formatLanguageLabel,
  getBadgeToneClasses,
  getConversationStatusMeta,
} from "../formatters";
import type { ConversationSummary, ConversationsViewStatus } from "../types";

interface ConversationListProps {
  status: ConversationsViewStatus;
  conversations: readonly ConversationSummary[];
  selectedId: string | null;
  hasActiveFilters: boolean;
  statusMessage?: string;
  onSelectConversation?: (id: string) => void;
  onClearFilters?: () => void;
}

export function ConversationList({
  status,
  conversations,
  selectedId,
  hasActiveFilters,
  statusMessage,
  onSelectConversation,
  onClearFilters,
}: ConversationListProps) {
  return (
    <section
      aria-label="Customer conversation threads"
      className="flex min-w-0 flex-col rounded-lg border border-border-subtle bg-bg-card"
    >
      <div className="flex items-center justify-between gap-6 border-b border-border-subtle px-11 py-9">
        <div className="min-w-0">
          <h2 className="text-base font-semibold text-text-primary">
            Inbox Threads
          </h2>
          <p className="text-xs text-text-secondary">
            {status === "ready"
              ? `${conversations.length} ${conversations.length === 1 ? "conversation" : "conversations"}`
              : "Customer conversation queue"}
          </p>
        </div>
      </div>

      {status === "loading" ? (
        <div
          aria-label="Loading conversations"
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
        <div className="flex flex-col items-start gap-6 p-11">
          <span className="inline-flex h-15 w-15 items-center justify-center rounded-md bg-bg-chip text-text-accent">
            <MessageSquareOff aria-hidden="true" className="h-11 w-11" />
          </span>
          <div className="space-y-3">
            <p className="text-sm font-semibold text-text-primary">
              Customer conversations unavailable
            </p>
            <p className="text-xs leading-body text-text-secondary">
              {statusMessage ??
                "Customer messaging is not connected yet. Live conversations will appear here automatically once messaging is turned on."}
            </p>
          </div>
          <Link
            href="/ndr"
            className="inline-flex min-h-[44px] items-center rounded-md border border-border-default bg-bg-page px-9 text-xs font-medium text-text-primary transition-colors hover:bg-bg-chip focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-border-focus"
          >
            Review Delivery Issues
          </Link>
        </div>
      ) : null}

      {status === "empty" || (status === "ready" && conversations.length === 0) ? (
        <div className="flex flex-col items-start gap-6 p-11">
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
                ? "Try clearing your status filter or searching a different AWB number."
                : statusMessage ??
                  "Customer conversations will appear here as soon as outreach starts for failed deliveries."}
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
              conversation.unreadCount > 0
                ? `${conversation.unreadCount} unread`
                : null;

            const innerContent = (
              <div className="flex w-full flex-col gap-5 text-left">
                <div className="flex flex-wrap items-start justify-between gap-4">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-4">
                      <span className="truncate text-sm font-semibold text-text-primary">
                        {conversation.customerDisplayName}
                      </span>
                      {conversation.needsHumanReview ? (
                        <span
                          title="Human review requested"
                          className="inline-flex items-center gap-2 rounded-pill bg-coral/25 px-5 py-1 text-[11px] font-medium text-text-primary"
                        >
                          <UserCheck aria-hidden="true" className="h-7 w-7" />
                          <span>Review</span>
                        </span>
                      ) : null}
                    </div>
                    <p className="mt-1 font-mono text-xs text-text-secondary">
                      {conversation.awb}
                    </p>
                  </div>

                  {unreadLabel ? (
                    <span className="inline-flex shrink-0 items-center rounded-pill bg-bg-dark px-6 py-2 text-[11px] font-semibold text-text-inverse">
                      {unreadLabel}
                    </span>
                  ) : null}
                </div>

                <p className="line-clamp-2 break-words text-xs leading-body text-text-secondary">
                  {conversation.latestMessagePreview}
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
                      {formatLanguageLabel(conversation.language)}
                    </span>
                  </div>

                  <span className="text-[11px] text-text-tertiary">
                    {formatIstDateTime(conversation.lastActivityAt)}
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
                    className={`flex min-h-[44px] w-full p-11 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-border-focus ${
                      isSelected
                        ? "bg-bg-panel"
                        : "bg-bg-card hover:bg-bg-page"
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

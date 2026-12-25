"use client";

import { useState } from "react";
import { MessagesSquare } from "lucide-react";
import { ConversationFilters } from "./components/conversation-filters";
import { ConversationList } from "./components/conversation-list";
import { ConversationThread } from "./components/conversation-thread";
import { ShipmentContextPanel } from "./components/shipment-context-panel";
import { TakeoverControls } from "./components/takeover-controls";
import {
  DEFAULT_CONVERSATION_FILTER_STATE,
  filterConversations,
} from "./filters";
import type {
  ConversationDetail,
  ConversationFilterKey,
  ConversationFilterState,
  ConversationsInboxData,
} from "./types";

const DEFAULT_LIVE_INBOX_DATA: ConversationsInboxData = {
  status: "unavailable",
  conversations: [],
  selectedConversation: null,
  statusMessage:
    "Customer messaging is not connected yet. Live conversations and parcel context will appear once customer chat is enabled.",
};

interface ConversationsInboxViewProps {
  initialData?: ConversationsInboxData;
  detailsById?: Readonly<Record<string, ConversationDetail>>;
}

export function ConversationsInboxView({
  initialData = DEFAULT_LIVE_INBOX_DATA,
  detailsById,
}: ConversationsInboxViewProps) {
  const [filters, setFilters] = useState<ConversationFilterState>(
    DEFAULT_CONVERSATION_FILTER_STATE,
  );
  const [selectedId, setSelectedId] = useState<string | null>(
    initialData.selectedConversation?.summary.id ??
      initialData.conversations[0]?.id ??
      null,
  );

  const filteredConversations = filterConversations(
    initialData.conversations,
    filters,
  );
  const hasActiveFilters =
    filters.status !== "all" || filters.searchQuery.trim().length > 0;

  const activeConversation =
    selectedId && detailsById?.[selectedId]
      ? detailsById[selectedId]
      : initialData.selectedConversation &&
          (!selectedId ||
            initialData.selectedConversation.summary.id === selectedId)
        ? initialData.selectedConversation
        : null;

  function handleStatusChange(status: ConversationFilterKey) {
    setFilters((prev) => ({ ...prev, status }));
  }

  function handleSearchChange(searchQuery: string) {
    setFilters((prev) => ({ ...prev, searchQuery }));
  }

  function handleResetFilters() {
    setFilters(DEFAULT_CONVERSATION_FILTER_STATE);
  }

  return (
    <div className="space-y-10">
      <section className="rounded-lg border border-border-subtle bg-bg-card p-11 sm:p-13">
        <div className="flex flex-wrap items-start justify-between gap-6">
          <div className="flex items-start gap-6">
            <span className="inline-flex h-15 w-15 shrink-0 items-center justify-center rounded-md bg-bg-chip text-text-accent">
              <MessagesSquare aria-hidden="true" className="h-11 w-11" />
            </span>
            <div className="min-w-0 space-y-2">
              <h2 className="text-2xl font-semibold tracking-tight text-text-primary sm:text-3xl">
                Customer Conversations
              </h2>
              <p className="max-w-[65ch] text-sm leading-body text-text-secondary">
                Monitor multilingual delivery support threads, inspect parcel context, and handle escalations when human assistance is requested.
              </p>
            </div>
          </div>

          <span className="inline-flex shrink-0 items-center rounded-pill border border-border-default bg-bg-panel px-8 py-3 text-xs font-medium text-text-secondary">
            {initialData.status === "ready"
              ? `${initialData.conversations.length} Active Queue`
              : "Messaging Not Connected"}
          </span>
        </div>
      </section>

      <ConversationFilters
        filters={filters}
        conversations={initialData.conversations}
        hasLoadedConversations={initialData.status === "ready"}
        onStatusChange={handleStatusChange}
        onSearchChange={handleSearchChange}
        onReset={handleResetFilters}
      />

      <div className="grid grid-cols-1 gap-10 lg:grid-cols-12">
        <div className="min-w-0 lg:col-span-4">
          <ConversationList
            status={initialData.status}
            conversations={filteredConversations}
            selectedId={activeConversation?.summary.id ?? selectedId}
            hasActiveFilters={hasActiveFilters}
            statusMessage={initialData.statusMessage}
            onSelectConversation={detailsById ? setSelectedId : undefined}
            onClearFilters={handleResetFilters}
          />
        </div>

        <div className="flex min-w-0 flex-col gap-10 lg:col-span-5">
          <ConversationThread
            status={initialData.status}
            conversation={activeConversation}
            statusMessage={initialData.statusMessage}
          />
          <TakeoverControls
            internalNotes={activeConversation?.internalNotes ?? []}
            hasConversation={Boolean(activeConversation)}
          />
        </div>

        <div className="min-w-0 lg:col-span-3">
          <ShipmentContextPanel
            context={activeConversation?.shipmentContext ?? null}
          />
        </div>
      </div>
    </div>
  );
}

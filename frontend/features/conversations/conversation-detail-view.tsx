import Link from "next/link";
import { ArrowLeft } from "lucide-react";
import { ConversationThread } from "./components/conversation-thread";
import { ShipmentContextPanel } from "./components/shipment-context-panel";
import { TakeoverControls } from "./components/takeover-controls";
import type { ConversationDetail, ConversationsViewStatus } from "./types";

interface ConversationDetailViewProps {
  conversationId: string;
  status?: ConversationsViewStatus;
  conversation?: ConversationDetail | null;
  statusMessage?: string;
}

export function ConversationDetailView({
  conversationId,
  status = "unavailable",
  conversation = null,
  statusMessage = "Customer messaging is not connected yet, so individual conversation records cannot be loaded.",
}: ConversationDetailViewProps) {
  return (
    <div className="space-y-10">
      <div className="flex flex-wrap items-center justify-between gap-6">
        <Link
          href="/conversations"
          className="inline-flex min-h-[44px] items-center gap-4 rounded-md border border-border-default bg-bg-card px-9 text-xs font-medium text-text-primary transition-colors hover:bg-bg-chip focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-border-focus"
        >
          <ArrowLeft aria-hidden="true" className="h-8 w-8 text-text-secondary" />
          <span>Back to Conversations</span>
        </Link>

        {conversation ? (
          <span className="font-mono text-xs text-text-secondary">
            Case Reference: {conversation.summary.awb}
          </span>
        ) : (
          <span className="text-xs text-text-tertiary">
            Conversation Reference: {conversationId}
          </span>
        )}
      </div>

      <div className="grid grid-cols-1 gap-10 lg:grid-cols-12">
        <div className="flex min-w-0 flex-col gap-10 lg:col-span-8">
          <ConversationThread
            status={status}
            conversation={conversation}
            statusMessage={statusMessage}
          />
          <TakeoverControls
            internalNotes={conversation?.internalNotes ?? []}
            hasConversation={Boolean(conversation)}
          />
        </div>

        <div className="min-w-0 lg:col-span-4">
          <ShipmentContextPanel
            context={conversation?.shipmentContext ?? null}
          />
        </div>
      </div>
    </div>
  );
}

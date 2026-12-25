import type { Metadata } from "next";
import { Suspense } from "react";
import { ConversationDetailView } from "@/features/conversations/conversation-detail-view";

export const metadata: Metadata = {
  title: "Conversation Detail | ParcelResQ",
};

interface ConversationDetailPageProps {
  params: Promise<{ id: string }>;
}

async function ConversationParamsLoader({
  params,
}: ConversationDetailPageProps) {
  const { id } = await params;
  return <ConversationDetailView conversationId={id} />;
}

function ConversationDetailFallback() {
  return (
    <div className="space-y-10" aria-label="Loading conversation details">
      <div className="h-[44px] w-[180px] animate-pulse rounded-md border border-border-subtle bg-bg-card motion-reduce:animate-none" />
      <div className="h-[360px] w-full animate-pulse rounded-lg border border-border-subtle bg-bg-card motion-reduce:animate-none" />
    </div>
  );
}

export default function ConversationDetailPage({
  params,
}: ConversationDetailPageProps) {
  return (
    <Suspense fallback={<ConversationDetailFallback />}>
      <ConversationParamsLoader params={params} />
    </Suspense>
  );
}

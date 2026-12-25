import type { Metadata } from "next";
import { Suspense } from "react";
import { ConversationsInboxView } from "@/features/conversations/conversations-inbox-view";

export const metadata: Metadata = {
  title: "Conversations | ParcelResQ",
};

function ConversationsPageFallback() {
  return (
    <div className="space-y-10" aria-label="Loading conversations workspace">
      <div className="h-[116px] w-full animate-pulse rounded-lg border border-border-subtle bg-bg-card motion-reduce:animate-none" />
      <div className="h-[120px] w-full animate-pulse rounded-lg border border-border-subtle bg-bg-card motion-reduce:animate-none" />
      <div className="h-[340px] w-full animate-pulse rounded-lg border border-border-subtle bg-bg-card motion-reduce:animate-none" />
    </div>
  );
}

export default function ConversationsPage() {
  return (
    <Suspense fallback={<ConversationsPageFallback />}>
      <ConversationsInboxView />
    </Suspense>
  );
}

import type { Metadata } from "next";
import { Suspense } from "react";
import { CustomerChatView } from "@/features/chat/customer-chat-view";

export const metadata: Metadata = {
  title: "Customer Chat | ParcelResQ",
};

interface CustomerChatPageProps {
  params: Promise<{ conversationId: string }>;
}

async function CustomerChatParamsLoader({
  params,
}: CustomerChatPageProps) {
  const { conversationId } = await params;
  return <CustomerChatView conversationId={conversationId} />;
}

function CustomerChatFallback() {
  return (
    <div
      aria-label="Loading delivery support chat"
      className="flex min-h-dvh w-full justify-center bg-bg-page sm:px-9 sm:py-11"
    >
      <div className="min-h-dvh w-full max-w-[720px] animate-pulse bg-bg-card motion-reduce:animate-none sm:min-h-[680px] sm:rounded-lg sm:border sm:border-border-subtle" />
    </div>
  );
}

export default function CustomerChatPage({ params }: CustomerChatPageProps) {
  return (
    <Suspense fallback={<CustomerChatFallback />}>
      <CustomerChatParamsLoader params={params} />
    </Suspense>
  );
}

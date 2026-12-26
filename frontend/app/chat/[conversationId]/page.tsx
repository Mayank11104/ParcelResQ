import type { Metadata } from "next";
import { Suspense } from "react";
import { CustomerChatView } from "@/features/chat/customer-chat-view";

export const metadata: Metadata = {
  title: "Customer Chat | ParcelResQ",
};

interface CustomerChatPageProps {
  params: Promise<{ conversationId: string }>;
}

const VISUAL_PREVIEW_DATA = {
  status: "ready" as const,
  language: "en" as const,
  shipment: {
    referenceCode: "SAMPLE #***0000 (Preview)",
    cityAndPincode: "Mumbai · 400001",
    paymentSummary: "Cash on Delivery (Sample)",
    deliverySummary: "Delivery attempt unsuccessful (Sample)",
  },
  messages: [
    {
      id: "preview-msg-1",
      senderRole: "assistant" as const,
      senderLabel: "ParcelResQ Assistant (Sample)",
      body: "Visual preview only: this sample conversation shows how customers reply to reschedule delivery, update an address, switch to prepaid, or send STOP.",
      timestamp: "2026-12-26T06:00:00Z",
      state: "persisted" as const,
    },
    {
      id: "preview-msg-2",
      senderRole: "customer" as const,
      senderLabel: "Customer (Sample)",
      body: "Please deliver tomorrow in the evening slot.",
      timestamp: "2026-12-26T06:01:00Z",
      state: "received" as const,
    },
  ],
};

async function CustomerChatParamsLoader({
  params,
}: CustomerChatPageProps) {
  const { conversationId } = await params;
  const isVisualPreview = conversationId === "session-preview";
  if (isVisualPreview) {
    return (
      <CustomerChatView
        conversationId={conversationId}
        initialData={VISUAL_PREVIEW_DATA}
        previewMode
        enableSessionGate={false}
      />
    );
  }
  return <CustomerChatView conversationId={conversationId} enableSessionGate />;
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

"use client";

import { useState } from "react";
import { ChatComposer } from "./components/chat-composer";
import { ChatHeader } from "./components/chat-header";
import { ChatJourneySelector } from "./components/chat-journey-selector";
import { ChatMessageList } from "./components/chat-message-list";
import { getCustomerChatLocale } from "./locales";
import type { ChatLanguageCode, CustomerChatData } from "./types";

const DEFAULT_UNAVAILABLE_CHAT_DATA: CustomerChatData = {
  status: "unavailable",
  language: "en",
  shipment: null,
  messages: [],
};

interface CustomerChatViewProps {
  conversationId: string;
  initialData?: CustomerChatData;
  errorMessage?: string | null;
}

export function CustomerChatView({
  conversationId,
  initialData = DEFAULT_UNAVAILABLE_CHAT_DATA,
  errorMessage = null,
}: CustomerChatViewProps) {
  const [selectedLanguage, setSelectedLanguage] = useState<ChatLanguageCode>(
    initialData.language,
  );

  const locale = getCustomerChatLocale(selectedLanguage);

  return (
    <div
      lang={selectedLanguage === "hinglish" ? "en-IN" : selectedLanguage}
      data-chat-session={conversationId}
      className="flex min-h-dvh w-full justify-center bg-bg-page sm:px-9 sm:py-11"
    >
      <main
        aria-label={`ParcelResQ ${locale.brandSubtitle}`}
        className="flex min-h-dvh w-full max-w-[720px] min-w-0 flex-col overflow-x-clip bg-bg-panel/45 sm:min-h-[680px] sm:rounded-lg sm:border sm:border-border-subtle sm:shadow-sm"
      >
        <ChatHeader
          locale={locale}
          selectedLanguage={selectedLanguage}
          onLanguageChange={setSelectedLanguage}
          shipment={initialData.shipment}
        />

        <ChatMessageList
          status={initialData.status}
          locale={locale}
          messages={initialData.messages}
          statusMessage={initialData.statusMessage}
        />

        <ChatJourneySelector locale={locale} />

        <ChatComposer locale={locale} errorMessage={errorMessage} />
      </main>
    </div>
  );
}

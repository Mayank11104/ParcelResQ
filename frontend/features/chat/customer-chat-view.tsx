"use client";

import { Eye, KeyRound, LogOut, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  CustomerChatClientError,
  confirmCustomerAction,
  exchangeCustomerSession,
  fetchCustomerConversation,
  fetchCustomerMessages,
  revokeCustomerSession,
  sendCustomerMessage,
} from "./api";
import { ChatComposer } from "./components/chat-composer";
import { ChatConfirmationCard } from "./components/chat-confirmation-card";
import { ChatHeader } from "./components/chat-header";
import { ChatJourneySelector } from "./components/chat-journey-selector";
import { ChatMessageList } from "./components/chat-message-list";
import { getCustomerChatLocale } from "./locales";
import type {
  ChatLanguageCode,
  CustomerApiConfirmResult,
  CustomerApiConversationContext,
  CustomerApiMessage,
  CustomerChatData,
  CustomerChatMessage,
} from "./types";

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
  enableSessionGate?: boolean;
  /** Explicit visual preview mode: renders sample data with ZERO protected API requests. */
  previewMode?: boolean;
}

function makeClientKey(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `cust-${crypto.randomUUID()}`;
  }
  return `cust-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

export function CustomerChatView({
  conversationId,
  initialData = DEFAULT_UNAVAILABLE_CHAT_DATA,
  errorMessage = null,
  enableSessionGate = false,
  previewMode = false,
}: CustomerChatViewProps) {
  const [selectedLanguage, setSelectedLanguage] = useState<ChatLanguageCode>(
    initialData.language,
  );
  const [sessionCtx, setSessionCtx] = useState<CustomerApiConversationContext | null>(null);
  const [rawMessages, setRawMessages] = useState<CustomerApiMessage[]>([]);
  const [viewStatus, setViewStatus] = useState<CustomerChatData["status"]>(initialData.status);
  const [statusMessage, setStatusMessage] = useState<string | undefined>(initialData.statusMessage);
  const [accessCode, setAccessCode] = useState("");
  const [draft, setDraft] = useState("");
  const [uiError, setUiError] = useState<string | null>(errorMessage);
  const [notice, setNotice] = useState<string | null>(null);
  const [isBusy, setIsBusy] = useState(false);
  const [confirmResult, setConfirmResult] = useState<CustomerApiConfirmResult | null>(null);
  const draftKeyRef = useRef<string>(makeClientKey());
  const submittingRef = useRef(false);
  // Prevent React Strict Mode duplicate bootstrap calls and infinite 401 retry loops
  const bootstrapAttemptedRef = useRef(false);
  const authFailedRef = useRef(false);

  const locale = getCustomerChatLocale(selectedLanguage);

  const messages: CustomerChatMessage[] = useMemo(() => {
    if (!enableSessionGate || previewMode) {
      return initialData.messages;
    }
    return rawMessages.map((m) => ({
      id: m.id,
      senderRole: m.sender_role,
      senderLabel: locale.roleLabels[m.sender_role],
      body: m.content,
      timestamp: m.created_at,
      state: m.delivery_state,
    }));
  }, [enableSessionGate, previewMode, initialData.messages, rawMessages, locale.roleLabels]);

  const loadLiveSession = useCallback(async () => {
    if (previewMode || !enableSessionGate) {
      return;
    }
    setViewStatus("loading");
    setUiError(null);
    try {
      const [ctx, hist] = await Promise.all([
        fetchCustomerConversation(),
        fetchCustomerMessages(50, 0),
      ]);
      authFailedRef.current = false;
      setSessionCtx(ctx);
      setSelectedLanguage(ctx.preferred_language);
      setRawMessages(hist.items);
      setViewStatus(hist.items.length === 0 ? "empty" : "ready");
      setStatusMessage(undefined);
    } catch (err) {
      setSessionCtx(null);
      setRawMessages([]);
      setViewStatus("unavailable");
      if (err instanceof CustomerChatClientError && err.status === 401) {
        authFailedRef.current = true;
        setStatusMessage("Enter your secure access code below to open this delivery chat.");
      } else {
        setStatusMessage("Unable to load this delivery chat right now.");
      }
    }
  }, [enableSessionGate, previewMode]);

  useEffect(() => {
    if (previewMode || !enableSessionGate || bootstrapAttemptedRef.current || authFailedRef.current) {
      return;
    }
    bootstrapAttemptedRef.current = true;
    let cancelled = false;
    void fetchCustomerConversation()
      .then(async (ctx) => {
        if (cancelled) {
          return;
        }
        const hist = await fetchCustomerMessages(50, 0);
        if (cancelled) {
          return;
        }
        authFailedRef.current = false;
        setSessionCtx(ctx);
        setSelectedLanguage(ctx.preferred_language);
        setRawMessages(hist.items);
        setViewStatus(hist.items.length === 0 ? "empty" : "ready");
        setStatusMessage(undefined);
      })
      .catch((err) => {
        if (cancelled) {
          return;
        }
        setSessionCtx(null);
        setRawMessages([]);
        setViewStatus("unavailable");
        if (err instanceof CustomerChatClientError && err.status === 401) {
          authFailedRef.current = true;
          setStatusMessage("Enter your secure access code below to open this delivery chat.");
        } else {
          setStatusMessage("Unable to load this delivery chat right now.");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [enableSessionGate, previewMode]);

  async function handleUnlockSession(event: React.FormEvent) {
    event.preventDefault();
    if (previewMode || submittingRef.current || !accessCode.trim()) {
      return;
    }
    submittingRef.current = true;
    setIsBusy(true);
    setUiError(null);
    try {
      const ctx = await exchangeCustomerSession(accessCode.trim());
      authFailedRef.current = false;
      setAccessCode("");
      setSessionCtx(ctx);
      setSelectedLanguage(ctx.preferred_language);
      const hist = await fetchCustomerMessages(50, 0);
      setRawMessages(hist.items);
      setViewStatus(hist.items.length === 0 ? "empty" : "ready");
      setConfirmResult(null);
    } catch (err) {
      setUiError(
        err instanceof CustomerChatClientError
          ? err.message
          : "Unable to verify access code right now.",
      );
    } finally {
      submittingRef.current = false;
      setIsBusy(false);
    }
  }

  async function handleEndSession() {
    if (previewMode || submittingRef.current) {
      return;
    }
    submittingRef.current = true;
    setIsBusy(true);
    try {
      await revokeCustomerSession().catch(() => undefined);
      authFailedRef.current = true;
      setSessionCtx(null);
      setRawMessages([]);
      setConfirmResult(null);
      setViewStatus("unavailable");
      setStatusMessage("Your chat session has been ended safely.");
    } finally {
      submittingRef.current = false;
      setIsBusy(false);
    }
  }

  async function submitText(content: string) {
    if (submittingRef.current || !sessionCtx || !content.trim()) {
      return;
    }
    submittingRef.current = true;
    setIsBusy(true);
    setUiError(null);
    setNotice(null);
    setConfirmResult(null);
    const idempotencyKey = draftKeyRef.current;

    try {
      const res = await sendCustomerMessage({
        content,
        language: selectedLanguage,
        idempotency_key: idempotencyKey,
      });
      draftKeyRef.current = makeClientKey();
      setDraft("");
      if (res.notice) {
        setNotice(res.notice);
      }
      if (res.is_stop) {
        await revokeCustomerSession().catch(() => undefined);
        setSessionCtx(null);
        setViewStatus("unavailable");
        setStatusMessage("You have opted out of automated delivery updates.");
        return;
      }
      await loadLiveSession();
    } catch (err) {
      if (err instanceof CustomerChatClientError && err.status === 401) {
        setSessionCtx(null);
        setViewStatus("unavailable");
        setStatusMessage("Your chat session has expired or been closed.");
      } else {
        setUiError(
          err instanceof CustomerChatClientError
            ? err.message
            : "Unable to send your message right now.",
        );
      }
    } finally {
      submittingRef.current = false;
      setIsBusy(false);
    }
  }

  async function handleConfirmPending() {
    if (submittingRef.current || !sessionCtx?.pending_confirmation) {
      return;
    }
    submittingRef.current = true;
    setIsBusy(true);
    setUiError(null);
    try {
      const res = await confirmCustomerAction(sessionCtx.pending_confirmation);
      setConfirmResult(res);
      const ctx = await fetchCustomerConversation();
      setSessionCtx(ctx);
    } catch (err) {
      if (err instanceof CustomerChatClientError && err.status === 401) {
        setSessionCtx(null);
        setViewStatus("unavailable");
        setStatusMessage("Your chat session has expired or been closed.");
      } else {
        setUiError(
          err instanceof CustomerChatClientError
            ? err.message
            : "Unable to confirm this request right now.",
        );
      }
    } finally {
      submittingRef.current = false;
      setIsBusy(false);
    }
  }

  const shipmentSummary = sessionCtx?.shipment
    ? {
        referenceCode: sessionCtx.shipment.reference_code,
        cityAndPincode: sessionCtx.shipment.city_and_pincode,
        paymentSummary: sessionCtx.shipment.payment_summary,
        deliverySummary: sessionCtx.shipment.delivery_summary,
      }
    : initialData.shipment;

  const isLiveConnected = !previewMode && enableSessionGate && sessionCtx !== null;

  return (
    <div
      lang={selectedLanguage === "hinglish" ? "en-IN" : selectedLanguage}
      data-chat-session={conversationId}
      data-preview-mode={previewMode ? "true" : "false"}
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
          shipment={shipmentSummary}
        />

        {previewMode ? (
          <div
            role="note"
            className="mx-9 mt-6 flex items-start gap-4 rounded-md border border-border-default bg-bg-chip px-8 py-5 text-xs text-text-secondary sm:mx-12"
          >
            <Eye aria-hidden="true" className="mt-0.5 h-7 w-7 shrink-0 text-text-accent" />
            <span>
              <strong className="font-semibold text-text-primary">Visual Preview Mode</strong> — showing sample data only. No live customer session is started, no protected API calls are made, and no courier actions can be triggered here.
            </span>
          </div>
        ) : null}

        {!previewMode && enableSessionGate && !sessionCtx && viewStatus === "unavailable" ? (
          <section
            aria-label="Enter secure access code"
            className="mx-9 mt-8 rounded-lg border border-border-default bg-bg-card p-9 sm:mx-12"
          >
            <form onSubmit={handleUnlockSession} className="space-y-4">
              <div className="flex items-center gap-3 text-sm font-semibold text-text-primary">
                <KeyRound aria-hidden="true" className="h-8 w-8 text-text-accent" />
                <span>Open secure delivery chat</span>
              </div>
              <p className="text-xs leading-body text-text-secondary">
                Enter the one-time access code provided by your delivery team. Access codes are never placed in URLs.
              </p>
              <div className="flex flex-col gap-4 sm:flex-row">
                <input
                  type="password"
                  autoComplete="off"
                  value={accessCode}
                  onChange={(e) => setAccessCode(e.target.value)}
                  placeholder="Paste access code"
                  className="min-h-[44px] w-full min-w-0 rounded-md border border-border-default bg-bg-page px-7 text-sm text-text-primary"
                />
                <button
                  type="submit"
                  disabled={isBusy || accessCode.trim().length < 32}
                  className="inline-flex min-h-[44px] shrink-0 items-center justify-center rounded-md bg-text-accent px-10 text-xs font-semibold text-white disabled:opacity-60"
                >
                  {isBusy ? "Verifying..." : "Continue"}
                </button>
              </div>
            </form>
          </section>
        ) : null}

        {isLiveConnected && notice ? (
          <div
            role="status"
            className="mx-9 mt-6 rounded-md border border-border-default bg-bg-chip px-8 py-5 text-xs text-text-secondary sm:mx-12"
          >
            {notice}
          </div>
        ) : null}

        {isLiveConnected ? (
          <div className="mx-9 mt-6 flex items-center justify-end gap-4 sm:mx-12">
            <button
              type="button"
              disabled={isBusy}
              onClick={() => void loadLiveSession()}
              className="inline-flex min-h-[36px] items-center gap-2 rounded-md border border-border-subtle bg-bg-card px-6 text-[11px] font-medium text-text-secondary disabled:opacity-60"
            >
              <RefreshCw aria-hidden="true" className="h-6 w-6" />
              <span>Refresh</span>
            </button>
            <button
              type="button"
              disabled={isBusy}
              onClick={() => void handleEndSession()}
              className="inline-flex min-h-[36px] items-center gap-2 rounded-md border border-border-default bg-bg-card px-6 text-[11px] font-medium text-text-secondary disabled:opacity-60"
            >
              <LogOut aria-hidden="true" className="h-6 w-6" />
              <span>End session</span>
            </button>
          </div>
        ) : null}

        <ChatMessageList
          status={viewStatus}
          locale={locale}
          messages={messages}
          statusMessage={statusMessage}
        />

        {isLiveConnected ? (
          <ChatConfirmationCard
            pending={sessionCtx.pending_confirmation}
            lastResult={confirmResult}
            isSubmitting={isBusy}
            onConfirm={() => void handleConfirmPending()}
            onDismiss={() =>
              setSessionCtx((prev) =>
                prev ? { ...prev, pending_confirmation: null } : null,
              )
            }
          />
        ) : null}

        {!isLiveConnected ? <ChatJourneySelector locale={locale} /> : null}

        <ChatComposer
          locale={locale}
          errorMessage={uiError}
          liveEnabled={isLiveConnected}
          value={draft}
          isSubmitting={isBusy}
          onChange={setDraft}
          onSend={() => void submitText(draft)}
          onStop={() => void submitText("STOP")}
        />
      </main>
    </div>
  );
}

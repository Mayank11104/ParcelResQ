"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { AlertCircle, ArrowLeft, RefreshCw } from "lucide-react";
import { UUID_PATTERN } from "@/features/ndr/types";
import {
  type ConversationErrorBannerState,
  describeConversationError,
  fetchConversationDetail,
  fetchConversationMessages,
  fetchConversationNotes,
} from "./api";
import { ConversationThread } from "./components/conversation-thread";
import { LiveOperatorActions } from "./components/live-operator-actions";
import { ShipmentContextPanel } from "./components/shipment-context-panel";
import { TakeoverControls } from "./components/takeover-controls";
import type {
  ConversationDetail,
  ConversationInternalNote,
  ConversationMessage,
  ConversationThreadBundle,
  ConversationsViewStatus,
} from "./types";

const DETAIL_SLICE_LIMIT = 100;

interface ConversationDetailViewProps {
  conversationId: string;
  /** Provided only in isolated component/fixture tests; live page leaves undefined. */
  status?: ConversationsViewStatus;
  conversation?: ConversationThreadBundle | null;
  statusMessage?: string;
}

function mergeById<T extends { id: string }>(
  existing: readonly T[],
  incoming: readonly T[],
): T[] {
  const seen = new Set(existing.map((item) => item.id));
  const merged = [...existing];
  for (const item of incoming) {
    if (!seen.has(item.id)) {
      seen.add(item.id);
      merged.push(item);
    }
  }
  return merged;
}

function StaticConversationDetailView({
  conversationId,
  status = "unavailable",
  conversation = null,
  statusMessage = "Customer conversations are currently unavailable.",
}: {
  conversationId: string;
  status?: ConversationsViewStatus;
  conversation?: ConversationThreadBundle | null;
  statusMessage?: string;
}) {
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
          <span className="break-all font-mono text-xs text-text-secondary">
            Case Reference: {conversation.detail.awb}
          </span>
        ) : (
          <span className="break-all text-xs text-text-tertiary">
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
            internalNotes={conversation?.internal_notes ?? []}
            hasConversation={Boolean(conversation)}
          />
        </div>

        <div className="min-w-0 lg:col-span-4">
          <ShipmentContextPanel
            context={conversation?.detail.shipment_context ?? null}
            ndrCaseId={conversation?.detail.ndr_case_id ?? null}
            status={status}
          />
        </div>
      </div>
    </div>
  );
}

function LiveConversationDetailView({
  conversationId,
}: {
  conversationId: string;
}) {
  const router = useRouter();
  const [detail, setDetail] = useState<ConversationDetail | null>(null);
  const [messages, setMessages] = useState<ConversationMessage[]>([]);
  const [messagesTotal, setMessagesTotal] = useState(0);
  const [hasMoreMessages, setHasMoreMessages] = useState(false);
  const [loadingMoreMessages, setLoadingMoreMessages] = useState(false);
  const [messagesError, setMessagesError] = useState<string | null>(null);

  const [notes, setNotes] = useState<ConversationInternalNote[]>([]);
  const [notesTotal, setNotesTotal] = useState(0);
  const [hasMoreNotes, setHasMoreNotes] = useState(false);
  const [loadingMoreNotes, setLoadingMoreNotes] = useState(false);
  const [notesError, setNotesError] = useState<string | null>(null);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<ConversationErrorBannerState | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const requestSeqRef = useRef(0);

  const handleUnauthorized = useCallback(
    (described: ConversationErrorBannerState) => {
      setDetail(null);
      setMessages([]);
      setNotes([]);
      setError(described);
      router.replace("/login");
      router.refresh();
    },
    [router],
  );

  const loadAll = useCallback(async () => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    const seq = ++requestSeqRef.current;

    setLoading(true);
    setMessagesError(null);
    setNotesError(null);

    try {
      const [detailRes, messagesRes, notesRes] = await Promise.allSettled([
        fetchConversationDetail(conversationId, { signal: controller.signal }),
        fetchConversationMessages(
          conversationId,
          { limit: DETAIL_SLICE_LIMIT, offset: 0 },
          { signal: controller.signal },
        ),
        fetchConversationNotes(
          conversationId,
          { limit: DETAIL_SLICE_LIMIT, offset: 0 },
          { signal: controller.signal },
        ),
      ]);

      if (controller.signal.aborted || seq !== requestSeqRef.current) {
        return;
      }

      const settledErrors = [detailRes, messagesRes, notesRes]
        .filter((r): r is PromiseRejectedResult => r.status === "rejected")
        .map((r) => describeConversationError(r.reason, "Conversation unavailable"));

      const unauthError = settledErrors.find((e) => e.requiresSignIn);
      if (unauthError) {
        handleUnauthorized(unauthError);
        return;
      }

      if (detailRes.status === "rejected") {
        setDetail(null);
        setMessages([]);
        setNotes([]);
        setError(
          describeConversationError(
            detailRes.reason,
            "Conversation unavailable",
          ),
        );
        return;
      }

      setDetail(detailRes.value);
      setError(null);

      if (messagesRes.status === "fulfilled") {
        setMessages(messagesRes.value.items);
        setMessagesTotal(messagesRes.value.total);
        setHasMoreMessages(messagesRes.value.has_more);
        setMessagesError(null);
      } else {
        setMessages([]);
        setMessagesTotal(0);
        setHasMoreMessages(false);
        setMessagesError(
          describeConversationError(
            messagesRes.reason,
            "Messages unavailable",
          ).message,
        );
      }

      if (notesRes.status === "fulfilled") {
        setNotes(notesRes.value.items);
        setNotesTotal(notesRes.value.total);
        setHasMoreNotes(notesRes.value.has_more);
        setNotesError(null);
      } else {
        setNotes([]);
        setNotesTotal(0);
        setHasMoreNotes(false);
        setNotesError(
          describeConversationError(notesRes.reason, "Notes unavailable")
            .message,
        );
      }
    } finally {
      if (!controller.signal.aborted && seq === requestSeqRef.current) {
        setLoading(false);
      }
    }
  }, [conversationId, handleUnauthorized]);

  const reloadMessagesOnly = useCallback(async () => {
    setMessagesError(null);
    try {
      const page = await fetchConversationMessages(conversationId, {
        limit: DETAIL_SLICE_LIMIT,
        offset: 0,
      });
      setMessages(page.items);
      setMessagesTotal(page.total);
      setHasMoreMessages(page.has_more);
    } catch (err) {
      const described = describeConversationError(err, "Messages unavailable");
      if (described.requiresSignIn) {
        handleUnauthorized(described);
        return;
      }
      setMessagesError(described.message);
    }
  }, [conversationId, handleUnauthorized]);

  const reloadNotesOnly = useCallback(async () => {
    setNotesError(null);
    try {
      const page = await fetchConversationNotes(conversationId, {
        limit: DETAIL_SLICE_LIMIT,
        offset: 0,
      });
      setNotes(page.items);
      setNotesTotal(page.total);
      setHasMoreNotes(page.has_more);
    } catch (err) {
      const described = describeConversationError(err, "Notes unavailable");
      if (described.requiresSignIn) {
        handleUnauthorized(described);
        return;
      }
      setNotesError(described.message);
    }
  }, [conversationId, handleUnauthorized]);

  const handleLoadMoreMessages = useCallback(async () => {
    if (loadingMoreMessages || !hasMoreMessages) {
      return;
    }
    setLoadingMoreMessages(true);
    setMessagesError(null);
    try {
      const nextSlice = await fetchConversationMessages(conversationId, {
        limit: DETAIL_SLICE_LIMIT,
        offset: messages.length,
      });
      setMessages((prev) => mergeById(prev, nextSlice.items));
      setMessagesTotal(nextSlice.total);
      setHasMoreMessages(nextSlice.has_more);
    } catch (err) {
      const described = describeConversationError(err, "Messages unavailable");
      if (described.requiresSignIn) {
        handleUnauthorized(described);
        return;
      }
      setMessagesError(described.message);
    } finally {
      setLoadingMoreMessages(false);
    }
  }, [
    conversationId,
    handleUnauthorized,
    hasMoreMessages,
    loadingMoreMessages,
    messages.length,
  ]);

  const handleLoadMoreNotes = useCallback(async () => {
    if (loadingMoreNotes || !hasMoreNotes) {
      return;
    }
    setLoadingMoreNotes(true);
    setNotesError(null);
    try {
      const nextSlice = await fetchConversationNotes(conversationId, {
        limit: DETAIL_SLICE_LIMIT,
        offset: notes.length,
      });
      setNotes((prev) => mergeById(prev, nextSlice.items));
      setNotesTotal(nextSlice.total);
      setHasMoreNotes(nextSlice.has_more);
    } catch (err) {
      const described = describeConversationError(err, "Notes unavailable");
      if (described.requiresSignIn) {
        handleUnauthorized(described);
        return;
      }
      setNotesError(described.message);
    } finally {
      setLoadingMoreNotes(false);
    }
  }, [
    conversationId,
    handleUnauthorized,
    hasMoreNotes,
    loadingMoreNotes,
    notes.length,
  ]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void loadAll();
    }, 0);
    return () => {
      window.clearTimeout(timer);
      abortRef.current?.abort();
    };
  }, [loadAll]);

  const threadStatus: ConversationsViewStatus =
    loading && !detail ? "loading" : detail ? "ready" : "unavailable";

  const bundle: ConversationThreadBundle | null = detail
    ? {
        detail,
        messages,
        internal_notes: notes,
      }
    : null;

  return (
    <div className="space-y-10">
      <div className="flex flex-wrap items-center justify-between gap-6">
        <Link
          href="/conversations"
          className="inline-flex min-h-[44px] items-center gap-4 rounded-md border border-border-default bg-bg-card px-9 text-sm font-medium text-text-primary transition-colors hover:bg-bg-chip focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-border-focus"
        >
          <ArrowLeft aria-hidden="true" className="h-8 w-8 text-text-secondary" />
          <span>Back to Conversations</span>
        </Link>

        <div className="flex flex-wrap items-center gap-4">
          {detail ? (
            <span className="break-all font-mono text-xs text-text-secondary">
              Case Reference: {detail.awb}
            </span>
          ) : null}

          <button
            type="button"
            onClick={() => void loadAll()}
            disabled={loading}
            className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center gap-3 rounded-md border border-border-default bg-bg-card px-11 text-sm font-semibold text-text-primary transition-colors duration-instant hover:bg-bg-strong disabled:cursor-not-allowed disabled:opacity-60"
          >
            <RefreshCw
              className={`h-[15px] w-[15px] text-text-accent ${loading ? "animate-spin motion-reduce:animate-none" : ""}`}
              aria-hidden="true"
            />
            <span>{loading ? "Refreshing..." : "Refresh"}</span>
          </button>
        </div>
      </div>

      {loading && !detail ? (
        <div
          aria-label="Loading conversation workspace"
          aria-busy="true"
          className="grid grid-cols-1 gap-10 lg:grid-cols-12"
        >
          <div className="flex min-w-0 flex-col gap-10 lg:col-span-8">
            <ConversationThread status="loading" conversation={null} />
            <TakeoverControls
              internalNotes={[]}
              hasConversation={false}
              notesLoading={true}
            />
          </div>
          <div className="min-w-0 lg:col-span-4">
            <ShipmentContextPanel context={null} status="loading" />
          </div>
        </div>
      ) : error && !detail ? (
        <section
          role="alert"
          className="rounded-lg border border-[#D64545]/40 bg-error/15 p-13 text-center"
        >
          <div className="mx-auto flex max-w-[52ch] flex-col items-center gap-6">
            <AlertCircle
              className="h-[26px] w-[26px] text-[#991B1B]"
              aria-hidden="true"
            />
            <div className="space-y-3">
              <h2 className="text-2xl font-semibold text-text-primary">
                {error.title}
              </h2>
              <p className="text-sm text-text-primary/85 break-words">
                {error.message}
              </p>
            </div>

            <div className="flex flex-wrap justify-center gap-6">
              {error.requiresSignIn ? (
                <Link
                  href="/login"
                  className="inline-flex min-h-[44px] items-center justify-center rounded-md bg-bg-dark px-11 text-sm font-semibold text-text-inverse transition-colors hover:bg-text-accent"
                >
                  Sign in again
                </Link>
              ) : error.category !== "not_found" && error.category !== "validation" ? (
                <button
                  type="button"
                  onClick={() => void loadAll()}
                  className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-md border border-border-strong bg-bg-card px-11 text-sm font-semibold text-text-primary transition-colors duration-instant hover:bg-bg-strong"
                >
                  Try Again
                </button>
              ) : null}
              <Link
                href="/conversations"
                className="inline-flex min-h-[44px] items-center justify-center rounded-md border border-border-default bg-bg-card px-11 text-sm font-medium text-text-primary transition-colors duration-instant hover:bg-bg-strong"
              >
                Back to Conversations
              </Link>
            </div>
          </div>
        </section>
      ) : (
        <div className="grid grid-cols-1 gap-10 lg:grid-cols-12">
          <div className="flex min-w-0 flex-col gap-10 lg:col-span-8">
            <ConversationThread
              status={threadStatus}
              conversation={bundle}
              messagesTotal={messagesTotal}
              hasMoreMessages={hasMoreMessages}
              loadingMoreMessages={loadingMoreMessages}
              onLoadMoreMessages={() => void handleLoadMoreMessages()}
              messagesErrorMessage={messagesError}
              onRetryMessages={() => void reloadMessagesOnly()}
            />
            {detail ? (
              <LiveOperatorActions
                detail={detail}
                onRefresh={async () => {
                  await Promise.all([reloadMessagesOnly(), reloadNotesOnly()]);
                  const refreshed = await fetchConversationDetail(conversationId);
                  setDetail(refreshed);
                }}
              />
            ) : null}
            <TakeoverControls
              internalNotes={notes}
              hasConversation={Boolean(detail)}
              notesLoading={false}
              notesTotal={notesTotal}
              hasMoreNotes={hasMoreNotes}
              loadingMoreNotes={loadingMoreNotes}
              onLoadMoreNotes={() => void handleLoadMoreNotes()}
              notesErrorMessage={notesError}
              onRetryNotes={() => void reloadNotesOnly()}
            />
          </div>

          <div className="min-w-0 lg:col-span-4">
            <ShipmentContextPanel
              context={detail?.shipment_context ?? null}
              ndrCaseId={detail?.ndr_case_id ?? null}
              status={threadStatus}
            />
          </div>
        </div>
      )}
    </div>
  );
}

export function ConversationDetailView({
  conversationId,
  status,
  conversation,
  statusMessage,
}: ConversationDetailViewProps) {
  if (conversation !== undefined || status !== undefined) {
    return (
      <StaticConversationDetailView
        conversationId={conversationId}
        status={status}
        conversation={conversation}
        statusMessage={statusMessage}
      />
    );
  }

  if (!UUID_PATTERN.test(conversationId.trim())) {
    return (
      <StaticConversationDetailView
        conversationId={conversationId}
        status="unavailable"
        conversation={null}
        statusMessage="The selected conversation identifier is invalid."
      />
    );
  }

  return <LiveConversationDetailView conversationId={conversationId.trim()} />;
}

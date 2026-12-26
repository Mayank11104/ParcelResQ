"use client";

import { useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  KeyRound,
  Send,
  StickyNote,
  UserCheck,
  XCircle,
} from "lucide-react";
import type { ConversationDetail } from "../types";

interface LiveOperatorActionsProps {
  detail: ConversationDetail;
  onRefresh: () => Promise<void>;
}

export function LiveOperatorActions({
  detail,
  onRefresh,
}: LiveOperatorActionsProps) {
  const [replyText, setReplyText] = useState("");
  const [noteText, setNoteText] = useState("");
  const [issuedCode, setIssuedCode] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  const isResolved = detail.status === "resolved";

  async function postJson(
    url: string,
    body?: Record<string, unknown>,
  ): Promise<Record<string, unknown>> {
    const res = await fetch(url, {
      method: "POST",
      headers: body ? { "Content-Type": "application/json" } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
    const data = (await res.json().catch(() => ({}))) as Record<string, unknown>;
    if (!res.ok) {
      throw new Error(
        typeof data.error === "string" ? data.error : "Action could not be completed.",
      );
    }
    return data;
  }

  async function runAction(
    url: string,
    okText: string,
    body?: Record<string, unknown>,
    after?: (data: Record<string, unknown>) => void,
  ) {
    setBusy(true);
    setFeedback(null);
    try {
      const data = await postJson(url, body);
      after?.(data);
      setFeedback({ kind: "ok", text: okText });
      await onRefresh();
    } catch (err) {
      setFeedback({
        kind: "err",
        text: err instanceof Error ? err.message : "Action failed.",
      });
    } finally {
      setBusy(false);
    }
  }

  return (
    <section
      aria-label="Live operator controls"
      className="rounded-lg border border-border-default bg-bg-card p-10 space-y-8"
    >
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h2 className="text-base font-semibold text-text-primary">
            Operator Controls
          </h2>
          <p className="mt-1 text-xs text-text-secondary">
            All actions run through server-verified workflow checks and audit logging.
          </p>
        </div>
        <span className="rounded-pill border border-border-default bg-bg-panel px-5 py-1 text-[11px] font-medium text-text-primary">
          {isResolved
            ? "Resolved"
            : detail.human_takeover
              ? "Operator Handling"
              : "Automation Eligible"}
        </span>
      </div>

      {feedback ? (
        <div
          role={feedback.kind === "err" ? "alert" : "status"}
          className={`flex items-center gap-3 rounded-md border px-7 py-4 text-xs ${
            feedback.kind === "ok"
              ? "border-mint/60 bg-mint/15 text-text-primary"
              : "border-text-accent/35 bg-bg-panel text-text-accent"
          }`}
        >
          {feedback.kind === "ok" ? (
            <CheckCircle2 aria-hidden="true" className="h-6 w-6 shrink-0" />
          ) : (
            <AlertCircle aria-hidden="true" className="h-6 w-6 shrink-0" />
          )}
          <span>{feedback.text}</span>
        </div>
      ) : null}

      <div className="flex flex-wrap gap-3">
        {!detail.human_takeover && !isResolved ? (
          <button
            type="button"
            disabled={busy}
            onClick={() =>
              void runAction(
                `/api/conversations/${detail.id}/takeover`,
                "Conversation assigned to operator handling.",
              )
            }
            className="inline-flex min-h-[44px] items-center gap-2 rounded-md border border-border-default bg-bg-card px-8 text-xs font-semibold text-text-primary hover:bg-bg-chip disabled:opacity-60"
          >
            <UserCheck aria-hidden="true" className="h-6 w-6" />
            <span>Take over</span>
          </button>
        ) : null}

        {detail.human_takeover && !isResolved ? (
          <button
            type="button"
            disabled={busy}
            onClick={() =>
              void runAction(
                `/api/conversations/${detail.id}/release`,
                "Returned conversation to eligible automation.",
              )
            }
            className="inline-flex min-h-[44px] items-center rounded-md border border-border-default bg-bg-page px-8 text-xs font-semibold text-text-primary hover:bg-bg-chip disabled:opacity-60"
          >
            Release takeover
          </button>
        ) : null}

        {!isResolved ? (
          <>
            <button
              type="button"
              disabled={busy}
              onClick={() =>
                void runAction(
                  `/api/conversations/${detail.id}/cancel-pending`,
                  "Cleared any unexecuted pending customer action.",
                )
              }
              className="inline-flex min-h-[44px] items-center gap-2 rounded-md border border-border-default bg-bg-page px-8 text-xs font-medium text-text-primary hover:bg-bg-chip disabled:opacity-60"
            >
              <XCircle aria-hidden="true" className="h-6 w-6" />
              <span>Cancel pending action</span>
            </button>

            <button
              type="button"
              disabled={busy}
              onClick={() =>
                void runAction(
                  `/api/conversations/${detail.id}/resolve`,
                  "Conversation resolved.",
                )
              }
              className="inline-flex min-h-[44px] items-center rounded-md border border-border-default bg-bg-card px-8 text-xs font-semibold text-text-primary hover:bg-bg-chip disabled:opacity-60"
            >
              Mark resolved
            </button>
          </>
        ) : null}
      </div>

      <div className="grid grid-cols-1 gap-6 border-t border-border-subtle pt-7 md:grid-cols-2">
        <div className="space-y-3">
          <label htmlFor="live-op-reply" className="block text-xs font-semibold text-text-primary">
            Send reply (stored locally as persisted)
          </label>
          <textarea
            id="live-op-reply"
            rows={2}
            disabled={busy || isResolved}
            value={replyText}
            onChange={(e) => setReplyText(e.target.value)}
            placeholder="Write a concise update for the customer..."
            className="w-full rounded-md border border-border-default bg-bg-page p-6 text-xs text-text-primary"
          />
          <button
            type="button"
            disabled={busy || isResolved || !replyText.trim()}
            onClick={() =>
              void runAction(
                `/api/conversations/${detail.id}/messages`,
                "Operator reply saved (stored locally; no external WhatsApp transport connected).",
                { content: replyText.trim(), language: detail.preferred_language },
                () => setReplyText(""),
              )
            }
            className="inline-flex min-h-[40px] items-center gap-2 rounded-md bg-text-accent px-8 text-xs font-semibold text-white disabled:opacity-60"
          >
            <Send aria-hidden="true" className="h-5 w-5" />
            <span>Save reply</span>
          </button>
        </div>

        <div className="space-y-3">
          <label htmlFor="live-op-note" className="block text-xs font-semibold text-text-primary">
            Add internal note (never shown to customer)
          </label>
          <textarea
            id="live-op-note"
            rows={2}
            disabled={busy}
            value={noteText}
            onChange={(e) => setNoteText(e.target.value)}
            placeholder="Internal handoff or investigation note..."
            className="w-full rounded-md border border-border-default bg-bg-page p-6 text-xs text-text-primary"
          />
          <button
            type="button"
            disabled={busy || !noteText.trim()}
            onClick={() =>
              void runAction(
                `/api/conversations/${detail.id}/notes`,
                "Internal note added.",
                { note: noteText.trim() },
                () => setNoteText(""),
              )
            }
            className="inline-flex min-h-[40px] items-center gap-2 rounded-md border border-border-default bg-bg-card px-8 text-xs font-semibold text-text-primary hover:bg-bg-chip disabled:opacity-60"
          >
            <StickyNote aria-hidden="true" className="h-5 w-5" />
            <span>Add note</span>
          </button>
        </div>
      </div>

      {!isResolved ? (
        <div className="border-t border-border-subtle pt-7 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div className="text-xs text-text-secondary">
              <strong className="font-semibold text-text-primary">Customer chat access code:</strong>{" "}
              Issued once and hashed at rest; never placed in URLs.
            </div>
            <div className="flex flex-wrap gap-3">
              <button
                type="button"
                disabled={busy}
                onClick={() =>
                  void runAction(
                    `/api/conversations/${detail.id}/customer-session`,
                    "One-time access code generated. Copy it securely before leaving this page.",
                    undefined,
                    (data) => {
                      if (typeof data.customer_token === "string") {
                        setIssuedCode(data.customer_token);
                      }
                    },
                  )
                }
                className="inline-flex min-h-[40px] items-center gap-2 rounded-md border border-border-default bg-bg-card px-7 text-xs font-semibold text-text-primary hover:bg-bg-chip disabled:opacity-60"
              >
                <KeyRound aria-hidden="true" className="h-5 w-5" />
                <span>Issue access code</span>
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() =>
                  void runAction(
                    `/api/conversations/${detail.id}/customer-session/revoke`,
                    "Customer access code revoked immediately.",
                    undefined,
                    () => setIssuedCode(null),
                  )
                }
                className="inline-flex min-h-[40px] items-center rounded-md border border-border-default bg-bg-page px-7 text-xs font-medium text-text-secondary hover:bg-bg-chip disabled:opacity-60"
              >
                Revoke access
              </button>
            </div>
          </div>

          {issuedCode ? (
            <div className="rounded-md border border-text-accent/35 bg-bg-panel p-7 text-xs space-y-2">
              <p className="font-semibold text-text-primary">
                One-time access code (shown once — never stored in browser storage):
              </p>
              <code className="block break-all font-mono text-[11px] text-text-accent">
                {issuedCode}
              </code>
              <button
                type="button"
                onClick={() => setIssuedCode(null)}
                className="text-[11px] font-medium text-text-secondary underline"
              >
                Hide code
              </button>
            </div>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}

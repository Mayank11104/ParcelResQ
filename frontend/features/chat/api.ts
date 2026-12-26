/**
 * Same-origin client wrapper for the Customer Chat Next.js BFF routes.
 * Never holds credentials, backend URLs, or privileged tokens in JS memory.
 */

import type {
  ChatLanguageCode,
  CustomerApiConfirmResult,
  CustomerApiConversationContext,
  CustomerApiMessage,
  CustomerPendingConfirmation,
} from "./types";

export interface CustomerTurnResult {
  outcome: string;
  workflow_stage: string;
  preferred_language: ChatLanguageCode;
  human_takeover: boolean;
  is_stop: boolean;
  assistant_reply: string | null;
  pending_confirmation: CustomerPendingConfirmation | null;
  notice: string | null;
  duplicate: boolean;
}

export class CustomerChatClientError extends Error {
  status: number;
  code: string;

  constructor(message: string, status: number, code: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

async function parseJsonOrThrow<T>(response: Response): Promise<T> {
  let data: unknown = null;
  try {
    data = await response.json();
  } catch {
    data = null;
  }
  if (!response.ok) {
    const rec =
      data && typeof data === "object" ? (data as Record<string, unknown>) : {};
    throw new CustomerChatClientError(
      typeof rec.error === "string"
        ? rec.error
        : "Unable to reach delivery support right now.",
      response.status,
      typeof rec.code === "string" ? rec.code : "REQUEST_FAILED",
    );
  }
  return data as T;
}

export async function exchangeCustomerSession(
  token: string,
): Promise<CustomerApiConversationContext> {
  const resp = await fetch("/api/customer/session", {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify({ token }),
    credentials: "same-origin",
  });
  return parseJsonOrThrow<CustomerApiConversationContext>(resp);
}

export async function fetchCustomerConversation(): Promise<CustomerApiConversationContext> {
  const resp = await fetch("/api/customer/conversation", {
    method: "GET",
    headers: { Accept: "application/json" },
    credentials: "same-origin",
    cache: "no-store",
  });
  return parseJsonOrThrow<CustomerApiConversationContext>(resp);
}

export async function fetchCustomerMessages(
  limit = 50,
  offset = 0,
): Promise<{ items: CustomerApiMessage[]; total: number; has_more: boolean }> {
  const resp = await fetch(
    `/api/customer/messages?limit=${limit}&offset=${offset}`,
    {
      method: "GET",
      headers: { Accept: "application/json" },
      credentials: "same-origin",
      cache: "no-store",
    },
  );
  return parseJsonOrThrow(resp);
}

export async function sendCustomerMessage(input: {
  content: string;
  language?: ChatLanguageCode;
  idempotency_key: string;
}): Promise<CustomerTurnResult> {
  const resp = await fetch("/api/customer/messages", {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify(input),
    credentials: "same-origin",
  });
  return parseJsonOrThrow<CustomerTurnResult>(resp);
}

export async function confirmCustomerAction(
  pending: CustomerPendingConfirmation,
): Promise<CustomerApiConfirmResult> {
  const resp = await fetch("/api/customer/confirm", {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify({
      action_type: pending.action_type,
      expected_action_version: pending.action_version,
      expected_action_fingerprint: pending.action_fingerprint,
      expected_state_version: pending.state_version,
      canonical_payload: pending.payload_summary,
    }),
    credentials: "same-origin",
  });
  return parseJsonOrThrow<CustomerApiConfirmResult>(resp);
}

export async function revokeCustomerSession(): Promise<void> {
  await fetch("/api/customer/session", {
    method: "DELETE",
    credentials: "same-origin",
  });
}

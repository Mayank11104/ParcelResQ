import { io } from "next/cache";
import { cookies } from "next/headers";
import type { OperatorProfile } from "@/features/auth/types";
import {
  getOperatorCookieName,
  verifyOperatorTokenWithBackend,
  type VerifyTokenOutcome,
} from "@/lib/auth-server";

/**
 * Server Component session verifier using Next.js `cookies()`.
 * Always validates the cookie-bound JWT with FastAPI `/api/auth/me`.
 */
export async function getServerOperatorSession(): Promise<OperatorProfile | null> {
  const outcome = await verifyServerOperatorSession();
  return outcome.status === "valid" ? outcome.operator : null;
}

export async function verifyServerOperatorSession(): Promise<VerifyTokenOutcome> {
  // Yield past Cache Components prerender/runtime validation before reading cookies or fetching `/api/auth/me`.
  await io();
  const cookieStore = await cookies();
  const token = cookieStore.get(getOperatorCookieName())?.value ?? null;
  return verifyOperatorTokenWithBackend(token);
}

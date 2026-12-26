import { connection, type NextRequest } from "next/server";
import {
  handleConversationMessageCreateRoute,
  handleConversationMessagesListRoute,
} from "@/lib/conversations-server";

export async function GET(
  request: NextRequest,
  context: { params: Promise<{ conversationId: string }> },
) {
  await connection();
  const { conversationId } = await context.params;
  return handleConversationMessagesListRoute(conversationId, request);
}

export async function POST(
  request: NextRequest,
  context: { params: Promise<{ conversationId: string }> },
) {
  const { conversationId } = await context.params;
  return handleConversationMessageCreateRoute(conversationId, request);
}

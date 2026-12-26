import { connection, type NextRequest } from "next/server";
import {
  handleConversationNoteCreateRoute,
  handleConversationNotesListRoute,
} from "@/lib/conversations-server";

export async function GET(
  request: NextRequest,
  context: { params: Promise<{ conversationId: string }> },
) {
  await connection();
  const { conversationId } = await context.params;
  return handleConversationNotesListRoute(conversationId, request);
}

export async function POST(
  request: NextRequest,
  context: { params: Promise<{ conversationId: string }> },
) {
  const { conversationId } = await context.params;
  return handleConversationNoteCreateRoute(conversationId, request);
}

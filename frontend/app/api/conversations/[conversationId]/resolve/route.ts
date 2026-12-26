import type { NextRequest } from "next/server";
import { handleConversationResolveRoute } from "@/lib/conversations-server";

export async function POST(
  request: NextRequest,
  context: { params: Promise<{ conversationId: string }> },
) {
  const { conversationId } = await context.params;
  return handleConversationResolveRoute(conversationId, request);
}

import type { NextRequest } from "next/server";
import { handleConversationReleaseRoute } from "@/lib/conversations-server";

export async function POST(
  request: NextRequest,
  context: { params: Promise<{ conversationId: string }> },
) {
  const { conversationId } = await context.params;
  return handleConversationReleaseRoute(conversationId, request);
}

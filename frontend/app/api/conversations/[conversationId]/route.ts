import { connection, type NextRequest } from "next/server";
import { handleConversationDetailRoute } from "@/lib/conversations-server";

export async function GET(
  request: NextRequest,
  context: { params: Promise<{ conversationId: string }> },
) {
  await connection();
  const { conversationId } = await context.params;
  return handleConversationDetailRoute(conversationId, request);
}

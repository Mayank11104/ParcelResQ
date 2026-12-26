import { connection, type NextRequest } from "next/server";
import {
  handleConversationCreateRoute,
  handleConversationsListRoute,
} from "@/lib/conversations-server";

export async function GET(request: NextRequest) {
  await connection();
  return handleConversationsListRoute(request);
}

export async function POST(request: NextRequest) {
  return handleConversationCreateRoute(request);
}

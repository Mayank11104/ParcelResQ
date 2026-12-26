import { handleCustomerConversationGet } from "@/lib/customer-chat-server";

export async function GET(request: Request) {
  return handleCustomerConversationGet(request);
}

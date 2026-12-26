import { handleCustomerConfirmPost } from "@/lib/customer-chat-server";

export async function POST(request: Request) {
  return handleCustomerConfirmPost(request);
}

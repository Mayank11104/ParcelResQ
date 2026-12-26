import {
  handleCustomerMessagePost,
  handleCustomerMessagesGet,
} from "@/lib/customer-chat-server";

export async function GET(request: Request) {
  return handleCustomerMessagesGet(request);
}

export async function POST(request: Request) {
  return handleCustomerMessagePost(request);
}

import {
  handleCustomerSessionExchange,
  handleCustomerSessionRevoke,
} from "@/lib/customer-chat-server";

export async function POST(request: Request) {
  return handleCustomerSessionExchange(request);
}

export async function DELETE(request: Request) {
  return handleCustomerSessionRevoke(request);
}

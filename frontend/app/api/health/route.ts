import { connection } from "next/server";
import { handleBackendHealthProxy } from "@/lib/backend-proxy";

export async function GET() {
  await connection();
  return handleBackendHealthProxy();
}

import { connection, type NextRequest } from "next/server";
import { handleNdrListProxy } from "@/lib/backend-proxy";

export async function GET(request: NextRequest) {
  await connection();
  return handleNdrListProxy(request);
}

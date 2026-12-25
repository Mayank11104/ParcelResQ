import { connection, type NextRequest } from "next/server";
import { handleDashboardSummaryProxy } from "@/lib/backend-proxy";

export async function GET(request: NextRequest) {
  await connection();
  return handleDashboardSummaryProxy(request);
}

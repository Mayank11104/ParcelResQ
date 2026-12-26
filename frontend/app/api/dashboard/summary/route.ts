import { connection, type NextRequest } from "next/server";
import { handleAuthenticatedDashboardSummaryRoute } from "@/lib/authenticated-routes";

export async function GET(request: NextRequest) {
  await connection();
  return handleAuthenticatedDashboardSummaryRoute(request);
}

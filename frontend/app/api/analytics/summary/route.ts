import { proxyOpsRequest } from "@/lib/ops-api-server";

export async function GET(request: Request) {
  return proxyOpsRequest(request, "/api/analytics/summary", {
    method: "GET",
    allowQueryKeys: ["date_from", "date_to", "reason_code", "recovery_status"],
  });
}

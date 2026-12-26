import { proxyOpsRequest } from "@/lib/ops-api-server";

export async function GET(request: Request) {
  return proxyOpsRequest(request, "/api/recovery/cases", {
    method: "GET",
    allowQueryKeys: ["awb", "stage", "operation_status", "page", "per_page"],
  });
}

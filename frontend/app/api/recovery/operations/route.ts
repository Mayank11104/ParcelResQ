import { proxyOpsRequest } from "@/lib/ops-api-server";

export async function GET(request: Request) {
  return proxyOpsRequest(request, "/api/recovery/operations", {
    method: "GET",
    allowQueryKeys: ["awb", "status", "operation_type", "page", "per_page"],
  });
}

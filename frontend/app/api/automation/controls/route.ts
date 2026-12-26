import { proxyOpsRequest } from "@/lib/ops-api-server";

export async function GET(request: Request) {
  return proxyOpsRequest(request, "/api/automation/controls", { method: "GET" });
}

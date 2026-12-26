import { proxyOpsRequest, readSafeJsonBody } from "@/lib/ops-api-server";

export async function GET(request: Request) {
  return proxyOpsRequest(request, "/api/automation/poll/status", { method: "GET" });
}

export async function POST(request: Request) {
  const body = await readSafeJsonBody(request);
  const maxPages =
    typeof body.max_pages === "number" && Number.isInteger(body.max_pages)
      ? Math.max(1, Math.min(50, body.max_pages))
      : 5;
  return proxyOpsRequest(request, "/api/automation/poll/run", {
    method: "POST",
    body: { max_pages: maxPages },
  });
}

import { proxyOpsRequest, readSafeJsonBody } from "@/lib/ops-api-server";

export async function GET(request: Request) {
  return proxyOpsRequest(request, "/api/automation/backfill", {
    method: "GET",
    allowQueryKeys: ["limit"],
  });
}

export async function POST(request: Request) {
  const body = await readSafeJsonBody(request);
  const perPage =
    typeof body.per_page === "number" && Number.isInteger(body.per_page)
      ? body.per_page
      : 50;
  const status = typeof body.status === "string" && body.status.trim() ? body.status.trim() : "open";
  return proxyOpsRequest(request, "/api/automation/backfill", {
    method: "POST",
    body: { status, per_page: Math.max(1, Math.min(50, perPage)) },
  });
}

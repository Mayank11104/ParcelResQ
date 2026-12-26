import { buildNoStoreJsonResponse } from "@/lib/backend-proxy";
import { proxyOpsRequest, readSafeJsonBody } from "@/lib/ops-api-server";

const ALLOWED = new Set(["pause", "resume"]);

export async function POST(
  request: Request,
  context: { params: Promise<{ action: string }> },
) {
  const { action } = await context.params;
  if (!ALLOWED.has(action)) {
    return buildNoStoreJsonResponse(
      { error: "Unsupported control action.", code: "INVALID_ACTION" },
      { status: 400 },
    );
  }
  const body = await readSafeJsonBody(request);
  const scope = body.scope === "global" ? "global" : "tenant";
  const reason =
    typeof body.reason === "string" && body.reason.trim()
      ? body.reason.trim().slice(0, 160)
      : undefined;
  return proxyOpsRequest(request, `/api/automation/controls/${action}`, {
    method: "POST",
    body: reason ? { scope, reason } : { scope },
  });
}

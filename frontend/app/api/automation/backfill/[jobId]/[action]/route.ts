import { buildNoStoreJsonResponse } from "@/lib/backend-proxy";
import {
  proxyOpsRequest,
  readSafeJsonBody,
  validateUuidParam,
} from "@/lib/ops-api-server";

const ALLOWED_ACTIONS = new Set(["pause", "resume", "run"]);

export async function POST(
  request: Request,
  context: { params: Promise<{ jobId: string; action: string }> },
) {
  const { jobId, action } = await context.params;
  const bad = validateUuidParam(jobId);
  if (bad) return bad;
  if (!ALLOWED_ACTIONS.has(action)) {
    return buildNoStoreJsonResponse(
      { error: "Unsupported backfill action.", code: "INVALID_ACTION" },
      { status: 400 },
    );
  }
  if (action === "run") {
    const body = await readSafeJsonBody(request);
    const maxPages =
      typeof body.max_pages === "number" && Number.isInteger(body.max_pages)
        ? Math.max(1, Math.min(50, body.max_pages))
        : 5;
    return proxyOpsRequest(request, `/api/automation/backfill/${jobId}/run`, {
      method: "POST",
      body: { max_pages: maxPages },
    });
  }
  return proxyOpsRequest(request, `/api/automation/backfill/${jobId}/${action}`, {
    method: "POST",
  });
}

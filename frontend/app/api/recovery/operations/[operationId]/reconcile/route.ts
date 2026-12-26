import {
  proxyOpsRequest,
  validateUuidParam,
} from "@/lib/ops-api-server";

export async function POST(
  request: Request,
  context: { params: Promise<{ operationId: string }> },
) {
  const { operationId } = await context.params;
  const bad = validateUuidParam(operationId);
  if (bad) return bad;
  return proxyOpsRequest(
    request,
    `/api/recovery/operations/${operationId}/reconcile`,
    { method: "POST" },
  );
}

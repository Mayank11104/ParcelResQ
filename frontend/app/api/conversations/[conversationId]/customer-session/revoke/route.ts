import {
  proxyOperatorJwtPost,
  validateUuidParam,
} from "@/lib/ops-api-server";

export async function POST(
  request: Request,
  context: { params: Promise<{ conversationId: string }> },
) {
  const { conversationId } = await context.params;
  const bad = validateUuidParam(conversationId);
  if (bad) return bad;
  return proxyOperatorJwtPost(
    request,
    `/api/conversations/${conversationId}/customer-session/revoke`,
  );
}

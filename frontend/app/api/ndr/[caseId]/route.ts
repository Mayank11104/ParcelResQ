import { connection, type NextRequest } from "next/server";
import { handleAuthenticatedNdrDetailRoute } from "@/lib/authenticated-routes";

export async function GET(
  request: NextRequest,
  context: { params: Promise<{ caseId: string }> },
) {
  await connection();
  const { caseId } = await context.params;
  return handleAuthenticatedNdrDetailRoute(caseId, request);
}

import { connection, type NextRequest } from "next/server";
import { handleNdrDetailProxy } from "@/lib/backend-proxy";

export async function GET(
  _request: NextRequest,
  context: { params: Promise<{ caseId: string }> },
) {
  await connection();
  const { caseId } = await context.params;
  return handleNdrDetailProxy(caseId);
}

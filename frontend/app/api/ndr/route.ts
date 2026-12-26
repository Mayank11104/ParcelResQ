import { connection, type NextRequest } from "next/server";
import { handleAuthenticatedNdrListRoute } from "@/lib/authenticated-routes";

export async function GET(request: NextRequest) {
  await connection();
  return handleAuthenticatedNdrListRoute(request);
}

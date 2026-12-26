import type { NextRequest } from "next/server";
import { handleOperatorLogout } from "@/lib/auth-server";

export async function POST(request: NextRequest) {
  return handleOperatorLogout(request);
}

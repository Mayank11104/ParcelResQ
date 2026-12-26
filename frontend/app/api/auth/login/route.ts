import type { NextRequest } from "next/server";
import { handleOperatorLogin } from "@/lib/auth-server";

export async function POST(request: NextRequest) {
  return handleOperatorLogin(request);
}

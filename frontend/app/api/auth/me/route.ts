import { connection, type NextRequest } from "next/server";
import { handleOperatorSessionMe } from "@/lib/auth-server";

export async function GET(request: NextRequest) {
  await connection();
  return handleOperatorSessionMe(request);
}

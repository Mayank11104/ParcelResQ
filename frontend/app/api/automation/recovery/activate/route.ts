import { proxyOpsRequest, readSafeJsonBody } from "@/lib/ops-api-server";

export async function POST(request: Request) {
  const body = await readSafeJsonBody(request);
  const maxItems =
    typeof body.max_items === "number" && Number.isInteger(body.max_items)
      ? Math.max(1, Math.min(100, body.max_items))
      : 10;
  return proxyOpsRequest(request, "/api/automation/recovery/activate", {
    method: "POST",
    body: {
      max_items: maxItems,
      send_initial_message: body.send_initial_message !== false,
    },
  });
}

import { NextResponse } from "next/server";
import { requireOperatorSessionForRoute } from "@/lib/auth-server";
import {
  handleDashboardSummaryProxy,
  handleNdrDetailProxy,
  handleNdrListProxy,
  type BackendFetchFn,
} from "@/lib/backend-proxy";

export async function handleAuthenticatedDashboardSummaryRoute(
  request: Request,
  options?: { fetchFn?: BackendFetchFn },
): Promise<NextResponse> {
  const auth = await requireOperatorSessionForRoute(request, options);
  if (auth instanceof NextResponse) {
    return auth;
  }
  return handleDashboardSummaryProxy(request, options);
}

export async function handleAuthenticatedNdrListRoute(
  request: Request,
  options?: { fetchFn?: BackendFetchFn },
): Promise<NextResponse> {
  const auth = await requireOperatorSessionForRoute(request, options);
  if (auth instanceof NextResponse) {
    return auth;
  }
  return handleNdrListProxy(request, options);
}

export async function handleAuthenticatedNdrDetailRoute(
  caseId: string,
  request: Request,
  options?: { fetchFn?: BackendFetchFn },
): Promise<NextResponse> {
  const auth = await requireOperatorSessionForRoute(request, options);
  if (auth instanceof NextResponse) {
    return auth;
  }
  return handleNdrDetailProxy(caseId, options);
}

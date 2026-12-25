import { requestJsonWithTimeout } from "@/features/dashboard/api";
import { buildNdrQueryString } from "@/features/ndr/filters";
import {
  type NdrCaseDetail,
  type NdrFilterState,
  type NdrListResponse,
  isValidNdrCaseDetailSafe,
  isValidNdrListResponse,
} from "@/features/ndr/types";

export async function fetchNdrList(
  filters: NdrFilterState,
  externalSignal?: AbortSignal,
): Promise<NdrListResponse> {
  const qs = buildNdrQueryString(filters);
  return requestJsonWithTimeout({
    url: `/api/ndr?${qs}`,
    resourceName: "NDR list",
    validate: isValidNdrListResponse,
    externalSignal,
  });
}

export async function fetchNdrDetail(
  caseId: string,
  externalSignal?: AbortSignal,
): Promise<NdrCaseDetail> {
  return requestJsonWithTimeout({
    url: `/api/ndr/${encodeURIComponent(caseId.trim())}`,
    resourceName: "NDR case detail",
    validate: isValidNdrCaseDetailSafe,
    externalSignal,
  });
}

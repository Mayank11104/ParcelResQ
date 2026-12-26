export interface NdrRecentOperationSummary {
  id: string;
  operation_type: string;
  status: string;
  attempt_count: number;
  last_error_code?: string | null;
  reconciliation_outcome?: string | null;
  updated_at: string;
}

export interface NdrCaseSummary {
  id: string;
  ndr_id: string;
  awb: string;
  brand: string;
  reason_code: string;
  courier_remark: string;
  attempt_no: number;
  attempted_at: string;
  preferred_language: string | null;
  ndr_status: string;
  delivery_status: string;
  payment_mode: string;
  cod_amount: number;
  address_city: string;
  address_pincode: string;
  ingestion_source: string;
  opted_out?: boolean;
  customer_display_name?: string | null;
  customer_phone_masked?: string | null;
  items_summary?: ShipmentItemSummary[];
  eligibility_status?: string | null;
  eligibility_reason?: string | null;
  recovery_status?: string | null;
  conversation_id?: string | null;
  created_at: string;
  updated_at: string;
}

export interface ShipmentItemSummary {
  sku?: string;
  name?: string;
  qty?: number;
}

export interface ShipmentSummarySafe {
  id: string;
  awb: string;
  brand: string;
  delivery_status: string;
  payment_mode: string;
  cod_amount: number;
  customer_display_name: string;
  customer_phone_masked: string;
  address_city: string;
  address_pincode: string;
  address_landmark: string | null;
  items_summary: ShipmentItemSummary[];
  next_attempt_date: string | null;
  next_attempt_slot: string | null;
  opted_out: boolean;
  /** Read-only presence indicator; raw payment URLs are stripped server-side. */
  payment_link_configured: boolean;
  last_synced_at: string;
  created_at: string;
  updated_at: string;
}

export interface NdrCaseDetail extends NdrCaseSummary {
  shipment: ShipmentSummarySafe;
  recent_operations?: NdrRecentOperationSummary[];
}

export interface NdrListResponse {
  items: NdrCaseSummary[];
  page: number;
  per_page: number;
  total: number;
  total_pages: number;
}

export interface NdrFilterState {
  awb: string;
  status: string;
  reasonCode: string;
  language: string;
  page: number;
  perPage: number;
}

export const UUID_PATTERN =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function isObjectRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isNonNegativeInt(value: unknown): value is number {
  return (
    typeof value === "number" &&
    Number.isInteger(value) &&
    Number.isFinite(value) &&
    value >= 0
  );
}

function isPositiveInt(value: unknown): value is number {
  return isNonNegativeInt(value) && value >= 1;
}

function isNonEmptyString(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

function isString(value: unknown): value is string {
  return typeof value === "string";
}

function isNullableString(value: unknown): value is string | null {
  return value === null || typeof value === "string";
}

export function isValidNdrSummary(value: unknown): value is NdrCaseSummary {
  return (
    isObjectRecord(value) &&
    isNonEmptyString(value.id) &&
    isNonEmptyString(value.ndr_id) &&
    isNonEmptyString(value.awb) &&
    isString(value.brand) &&
    isNonEmptyString(value.reason_code) &&
    isString(value.courier_remark) &&
    isNonNegativeInt(value.attempt_no) &&
    isNonEmptyString(value.attempted_at) &&
    isNullableString(value.preferred_language) &&
    isNonEmptyString(value.ndr_status) &&
    isString(value.delivery_status) &&
    isString(value.payment_mode) &&
    isNonNegativeInt(value.cod_amount) &&
    isString(value.address_city) &&
    isString(value.address_pincode) &&
    isString(value.ingestion_source) &&
    isNonEmptyString(value.created_at) &&
    isNonEmptyString(value.updated_at)
  );
}

export function isValidNdrListResponse(value: unknown): value is NdrListResponse {
  return (
    isObjectRecord(value) &&
    Array.isArray(value.items) &&
    value.items.every(isValidNdrSummary) &&
    isPositiveInt(value.page) &&
    isPositiveInt(value.per_page) &&
    isNonNegativeInt(value.total) &&
    isNonNegativeInt(value.total_pages)
  );
}

function isValidShipmentCore(value: unknown): value is Record<string, unknown> {
  return (
    isObjectRecord(value) &&
    isNonEmptyString(value.id) &&
    isNonEmptyString(value.awb) &&
    isString(value.brand) &&
    isString(value.delivery_status) &&
    isString(value.payment_mode) &&
    isNonNegativeInt(value.cod_amount) &&
    isString(value.customer_display_name) &&
    isString(value.customer_phone_masked) &&
    isString(value.address_city) &&
    isString(value.address_pincode) &&
    isNullableString(value.address_landmark) &&
    Array.isArray(value.items_summary) &&
    isNullableString(value.next_attempt_date) &&
    isNullableString(value.next_attempt_slot) &&
    typeof value.opted_out === "boolean" &&
    isNonEmptyString(value.last_synced_at) &&
    isNonEmptyString(value.created_at) &&
    isNonEmptyString(value.updated_at)
  );
}

/**
 * Validate raw FastAPI GET /api/ndr/{case_id} payload before server-side redaction.
 */
export function isValidBackendNdrCaseDetail(value: unknown): boolean {
  if (!isValidNdrSummary(value)) {
    return false;
  }
  const record = value as unknown as Record<string, unknown>;
  if (!isValidShipmentCore(record.shipment)) {
    return false;
  }
  const rawPaymentLink = record.shipment.payment_link;
  return rawPaymentLink === undefined || isNullableString(rawPaymentLink);
}

/**
 * Strip raw payment_link URL so payment URLs are never exposed to the browser.
 */
export function sanitizeNdrDetailForBrowser(raw: unknown): NdrCaseDetail | null {
  if (!isValidBackendNdrCaseDetail(raw)) {
    return null;
  }
  const record = raw as unknown as Record<string, unknown> & NdrCaseSummary;
  const rawShipment = record.shipment as Record<string, unknown>;

  const rawPaymentLink = rawShipment.payment_link;
  const hasPaymentLink =
    typeof rawPaymentLink === "string" && rawPaymentLink.trim().length > 0;

  const itemsSummary: ShipmentItemSummary[] = (
    rawShipment.items_summary as unknown[]
  )
    .filter(isObjectRecord)
    .map((item) => ({
      ...(typeof item.sku === "string" ? { sku: item.sku } : {}),
      ...(typeof item.name === "string" ? { name: item.name } : {}),
      ...(typeof item.qty === "number" && Number.isFinite(item.qty)
        ? { qty: item.qty }
        : {}),
    }));

  const safeShipment: ShipmentSummarySafe = {
    id: String(rawShipment.id),
    awb: String(rawShipment.awb),
    brand: String(rawShipment.brand),
    delivery_status: String(rawShipment.delivery_status),
    payment_mode: String(rawShipment.payment_mode),
    cod_amount: Number(rawShipment.cod_amount),
    customer_display_name: String(rawShipment.customer_display_name),
    customer_phone_masked: String(rawShipment.customer_phone_masked),
    address_city: String(rawShipment.address_city),
    address_pincode: String(rawShipment.address_pincode),
    address_landmark:
      typeof rawShipment.address_landmark === "string"
        ? rawShipment.address_landmark
        : null,
    items_summary: itemsSummary,
    next_attempt_date:
      typeof rawShipment.next_attempt_date === "string"
        ? rawShipment.next_attempt_date
        : null,
    next_attempt_slot:
      typeof rawShipment.next_attempt_slot === "string"
        ? rawShipment.next_attempt_slot
        : null,
    opted_out: Boolean(rawShipment.opted_out),
    payment_link_configured: hasPaymentLink,
    last_synced_at: String(rawShipment.last_synced_at),
    created_at: String(rawShipment.created_at),
    updated_at: String(rawShipment.updated_at),
  };

  return {
    id: record.id,
    ndr_id: record.ndr_id,
    awb: record.awb,
    brand: record.brand,
    reason_code: record.reason_code,
    courier_remark: record.courier_remark,
    attempt_no: record.attempt_no,
    attempted_at: record.attempted_at,
    preferred_language: record.preferred_language,
    ndr_status: record.ndr_status,
    delivery_status: record.delivery_status,
    payment_mode: record.payment_mode,
    cod_amount: record.cod_amount,
    address_city: record.address_city,
    address_pincode: record.address_pincode,
    ingestion_source: record.ingestion_source,
    ...(typeof record.eligibility_status === "string"
      ? { eligibility_status: record.eligibility_status }
      : {}),
    ...(typeof record.eligibility_reason === "string"
      ? { eligibility_reason: record.eligibility_reason }
      : {}),
    ...(typeof record.recovery_status === "string"
      ? { recovery_status: record.recovery_status }
      : {}),
    ...(typeof record.conversation_id === "string"
      ? { conversation_id: record.conversation_id }
      : {}),
    ...(Array.isArray(record.recent_operations)
      ? {
          recent_operations: (record.recent_operations as unknown[]).filter(
            (op): op is NdrRecentOperationSummary =>
              isObjectRecord(op) &&
              typeof op.id === "string" &&
              typeof op.operation_type === "string" &&
              typeof op.status === "string" &&
              typeof op.attempt_count === "number" &&
              typeof op.updated_at === "string",
          ),
        }
      : {}),
    created_at: record.created_at,
    updated_at: record.updated_at,
    shipment: safeShipment,
  };
}

/**
 * Validate sanitized client payload returned by Next.js /api/ndr/[caseId].
 */
export function isValidNdrCaseDetailSafe(
  value: unknown,
): value is NdrCaseDetail {
  if (!isValidNdrSummary(value)) {
    return false;
  }
  const record = value as unknown as Record<string, unknown>;
  if (!isValidShipmentCore(record.shipment)) {
    return false;
  }
  return (
    typeof record.shipment.payment_link_configured === "boolean" &&
    !("payment_link" in record.shipment)
  );
}

/**
 * Safe operator identity contracts shared safely across server and client boundaries.
 * Never includes JWT access tokens, password hashes, signing secrets, or raw TMS keys.
 */

export interface OperatorProfile {
  authenticated: boolean;
  operator_id: string;
  username: string;
  display_name: string;
  tenant_scope: string;
}

export interface OperatorSessionResponse {
  authenticated: boolean;
  operator: OperatorProfile | null;
}

export interface AuthErrorPayload {
  error: string;
  code: string;
  statusCode: number;
}

export interface LogoutResultPayload {
  loggedOut: boolean;
  immediateRevocation: false;
  revocationMode: "stateless_expiry";
  backendNotified: boolean;
  message: string;
}

export function isValidOperatorProfile(value: unknown): value is OperatorProfile {
  if (!value || typeof value !== "object") {
    return false;
  }
  const obj = value as Record<string, unknown>;
  return (
    obj.authenticated === true &&
    typeof obj.operator_id === "string" &&
    obj.operator_id.trim().length > 0 &&
    typeof obj.username === "string" &&
    obj.username.trim().length > 0 &&
    typeof obj.display_name === "string" &&
    obj.display_name.trim().length > 0 &&
    typeof obj.tenant_scope === "string" &&
    obj.tenant_scope.trim().length > 0 &&
    !("access_token" in obj)
  );
}

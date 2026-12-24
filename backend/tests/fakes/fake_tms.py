"""Deterministic local Fake Dellivery TMS transport strictly for testing.

Mimics verified live sandbox contracts and supports deterministic fault
injection (HTTP 429 + Retry-After, HTTP 500, connection resets, timeouts,
and commit-then-drop ambiguous write failures).
"""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any

import httpx


@dataclass
class FaultAction:
    """Single fault to inject on a matching request."""

    status_code: int | None = None
    headers: dict[str, str] = field(default_factory=dict)
    body: dict[str, Any] | None = None
    raise_exc: type[Exception] | None = None
    commit_before_fault: bool = False


class FakeDelliveryTMSTransport(httpx.AsyncBaseTransport):
    """In-memory httpx.AsyncBaseTransport simulating Dellivery TMS sandbox."""

    def __init__(self, valid_api_keys: set[str] | None = None) -> None:
        self.valid_api_keys: set[str] = valid_api_keys or {"tms_test_valid_key_12345"}
        self.ndrs: list[dict[str, Any]] = []
        self.shipments: dict[str, dict[str, Any]] = {}
        self.pincodes: dict[str, dict[str, Any]] = {
            "560038": {"pincode": "560038", "valid": True, "serviceable": True},
            "411021": {"pincode": "411021", "valid": True, "serviceable": True},
            "999999": {"pincode": "999999", "valid": True, "serviceable": False},
            "40002": {"pincode": "40002", "valid": False, "serviceable": False},
        }
        self.webhooks: list[str] = []
        self.idempotency_store: dict[tuple[str, str, str], dict[str, Any]] = {}
        self.request_log: list[dict[str, Any]] = []
        self.fault_queues: dict[tuple[str, str], list[FaultAction]] = {}
        self.on_request: Callable[[str, str], None] | None = None
        self.today_ist: date = date(2026, 12, 24)  # Thursday; Dec 27 is Sunday

    def seed_ndr(
        self,
        *,
        ndr_id: str,
        awb: str,
        brand: str = "Wakefit",
        reason_code: str = "CUSTOMER_NOT_REACHABLE",
        courier_remark: str = "Phone switched off, no answer at door",
        attempt_no: int = 2,
        payment_mode: str = "COD",
        cod_amount: int = 399,
        preferred_language: str | None = None,
        city: str = "Mumbai",
        pincode: str = "400013",
        line1: str = "108, Civil Lines",
    ) -> None:
        ndr = {
            "ndr_id": ndr_id,
            "awb": awb,
            "brand": brand,
            "reason_code": reason_code,
            "courier_remark": courier_remark,
            "attempt_no": attempt_no,
            "attempted_at": "2026-12-24T06:30:00.000Z",
            "payment_mode": payment_mode,
            "cod_amount": cod_amount,
            "customer": {
                "name": "Test Customer",
                "phone": "9167021521",
                "preferred_language": preferred_language,
            },
            "address": {"line1": line1, "city": city, "pincode": pincode},
            "items": [{"sku": "SKU8413", "name": "Kurta", "qty": 1}],
            "status": "open",
        }
        self.ndrs.append(ndr)
        self.shipments[awb] = {
            "awb": awb,
            "brand": brand,
            "status": "NDR",
            "payment_mode": payment_mode,
            "cod_amount": cod_amount,
            "address": {"line1": line1, "city": city, "pincode": pincode},
            "next_attempt": None,
            "opted_out": False,
            "payment_link": None,
            "timeline": [
                {
                    "at": "2026-12-24T06:30:00.000Z",
                    "event": "DELIVERY_FAILED",
                    "detail": reason_code,
                }
            ],
        }

    def enqueue_fault(self, method: str, path: str, fault: FaultAction) -> None:
        self.fault_queues.setdefault((method.upper(), path), []).append(fault)

    @staticmethod
    def _json_response(
        status_code: int,
        payload: dict[str, Any],
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        return httpx.Response(
            status_code=status_code,
            json=payload,
            headers=headers or {},
        )

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        method = request.method.upper()
        path = request.url.path
        self.request_log.append(
            {
                "method": method,
                "path": path,
                "query": dict(request.url.params),
                "idempotency_key": request.headers.get("Idempotency-Key"),
            }
        )
        if self.on_request is not None:
            self.on_request(method, path)

        # Auth check (all endpoints except /v1/sandbox/tenants and /health)
        if path not in ("/v1/sandbox/tenants", "/health"):
            auth = request.headers.get("Authorization", "")
            token = auth.removeprefix("Bearer ").strip() if auth.startswith("Bearer ") else ""
            if token not in self.valid_api_keys:
                return self._json_response(
                    401,
                    {
                        "error": {
                            "code": "UNAUTHORIZED",
                            "message": "Missing or invalid API key",
                        }
                    },
                )

        # Pop queued fault if present
        fault: FaultAction | None = None
        queue = self.fault_queues.get((method, path))
        if queue:
            fault = queue.pop(0)

        if fault is not None and not fault.commit_before_fault:
            if fault.raise_exc is not None:
                raise fault.raise_exc("Injected transport fault", request=request)
            return self._json_response(
                fault.status_code or 500,
                fault.body or {"error": {"code": "INTERNAL", "message": "Injected fault"}},
                headers=fault.headers,
            )

        response = self._dispatch(method, path, request)

        if fault is not None and fault.commit_before_fault:
            if fault.raise_exc is not None:
                raise fault.raise_exc(
                    "Injected lost response after commit", request=request
                )
            return self._json_response(
                fault.status_code or 500,
                fault.body or {"error": {"code": "INTERNAL", "message": "Lost after commit"}},
                headers=fault.headers,
            )

        return response

    def _dispatch(
        self, method: str, path: str, request: httpx.Request
    ) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else {}

        if method == "POST" and path == "/v1/sandbox/tenants":
            new_key = f"tms_fake_{body.get('name', 'tenant')}"
            self.valid_api_keys.add(new_key)
            return self._json_response(
                201,
                {"tenant_id": "tfake0001", "api_key": new_key, "ndr_events": len(self.ndrs)},
            )

        if method == "GET" and path == "/v1/ndr":
            awb = request.url.params.get("awb")
            if awb:
                matched = [n for n in self.ndrs if n["awb"] == awb]
                return self._json_response(
                    200,
                    {
                        "data": matched,
                        "page": 1,
                        "per_page": len(matched) or 1,
                        "total": len(matched),
                        "next_page": None,
                    },
                )
            page = int(request.url.params.get("page", "1"))
            per_page = int(request.url.params.get("per_page", "50"))
            start = (page - 1) * per_page
            end = start + per_page
            slice_items = self.ndrs[start:end]
            next_page = page + 1 if end < len(self.ndrs) else None
            return self._json_response(
                200,
                {
                    "data": slice_items,
                    "page": page,
                    "per_page": per_page,
                    "total": len(self.ndrs),
                    "next_page": next_page,
                },
            )

        if method == "GET" and path.startswith("/v1/pincodes/"):
            pin = path.removeprefix("/v1/pincodes/")
            res = self.pincodes.get(
                pin,
                {
                    "pincode": pin,
                    "valid": len(pin) == 6 and pin.isdigit(),
                    "serviceable": False,
                },
            )
            return self._json_response(200, res)

        if method == "GET" and path.startswith("/v1/shipments/"):
            awb = path.removeprefix("/v1/shipments/")
            shipment = self.shipments.get(awb)
            if shipment is None:
                return self._json_response(
                    404, {"error": {"code": "NOT_FOUND", "message": "Shipment not found"}}
                )
            return self._json_response(200, shipment)

        if method == "POST" and path.startswith("/v1/shipments/"):
            parts = path.removeprefix("/v1/shipments/").split("/")
            if len(parts) != 2:
                return self._json_response(404, {"error": {"code": "NOT_FOUND", "message": "Unknown"}})
            awb, action = parts
            return self._handle_mutation(awb, action, body, request)

        if method == "POST" and path == "/v1/webhooks":
            url = body.get("url", "")
            self.webhooks.append(url)
            return self._json_response(200, {"url": url})

        return self._json_response(404, {"error": {"code": "NOT_FOUND", "message": "Unknown route"}})

    def _mutation_payload(self, shipment: dict[str, Any]) -> dict[str, Any]:
        return {
            "awb": shipment["awb"],
            "status": shipment["status"],
            "next_attempt": shipment["next_attempt"],
            "address": shipment["address"],
            "payment_mode": shipment["payment_mode"],
            "payment_link": shipment["payment_link"],
            "opted_out": shipment["opted_out"],
        }

    def _handle_mutation(
        self,
        awb: str,
        action: str,
        body: dict[str, Any],
        request: httpx.Request,
    ) -> httpx.Response:
        shipment = self.shipments.get(awb)
        if shipment is None:
            return self._json_response(
                404, {"error": {"code": "NOT_FOUND", "message": "Shipment not found"}}
            )

        idem_key = request.headers.get("Idempotency-Key")
        if idem_key:
            cached = self.idempotency_store.get((awb, action, idem_key))
            if cached is not None:
                return self._json_response(200, cached)

        now_iso = datetime.now(timezone.utc).isoformat()

        if action == "reattempt":
            date_str = body.get("date", "")
            slot = body.get("slot", "")
            note = body.get("note", "")
            try:
                parsed_date = date.fromisoformat(date_str)
            except ValueError:
                return self._json_response(
                    422, {"error": {"code": "BAD_DATE", "message": "Invalid date"}}
                )
            if parsed_date.weekday() == 6:
                return self._json_response(
                    422, {"error": {"code": "SUNDAY", "message": "No deliveries on Sunday"}}
                )
            max_date = self.today_ist + timedelta(days=3)
            if parsed_date < self.today_ist or parsed_date > max_date:
                return self._json_response(
                    422,
                    {
                        "error": {
                            "code": "BAD_DATE",
                            "message": f"date must be between {self.today_ist} and {max_date}",
                        }
                    },
                )
            shipment["status"] = "REATTEMPT_SCHEDULED"
            shipment["next_attempt"] = {"date": date_str, "slot": slot}
            shipment["timeline"].append(
                {
                    "at": now_iso,
                    "event": "REATTEMPT_SCHEDULED",
                    "detail": f"{date_str} {slot}: {note}".strip(),
                }
            )
        elif action == "address":
            shipment["address"] = {
                "line1": body["line1"],
                "landmark": body.get("landmark"),
                "city": body["city"],
                "pincode": body["pincode"],
            }
            shipment["timeline"].append(
                {
                    "at": now_iso,
                    "event": "ADDRESS_UPDATED",
                    "detail": f"{body['line1']}, {body['pincode']}",
                }
            )
        elif action == "payment-mode":
            link = f"https://pay.dellivery.example/{awb}"
            shipment["payment_mode"] = "PREPAID_PENDING"
            shipment["payment_link"] = link
            shipment["timeline"].append(
                {"at": now_iso, "event": "PAYMENT_LINK_SENT", "detail": link}
            )
        elif action == "rto":
            shipment["status"] = "RTO_CONFIRMED"
            shipment["next_attempt"] = None
            shipment["timeline"].append(
                {
                    "at": now_iso,
                    "event": "RTO_CONFIRMED",
                    "detail": body.get("reason", ""),
                }
            )
        elif action == "opt-out":
            shipment["opted_out"] = True
            shipment["timeline"].append(
                {"at": now_iso, "event": "CUSTOMER_OPTED_OUT", "detail": ""}
            )
        else:
            return self._json_response(
                404, {"error": {"code": "NOT_FOUND", "message": "Unknown action"}}
            )

        payload = self._mutation_payload(shipment)
        if idem_key:
            self.idempotency_store[(awb, action, idem_key)] = payload
        return self._json_response(200, payload)

"""Deterministic idempotency-key helpers for Dellivery TMS write operations."""

import hashlib
import json
from collections.abc import Mapping
from typing import Any


def generate_idempotency_key(
    operation_type: str,
    awb: str,
    logical_id: str,
    payload: Mapping[str, Any],
) -> str:
    """Build a deterministic, collision-resistant Idempotency-Key.

    Same logical operation + payload always produces the exact same key so
    retries never create duplicate bookings on the Dellivery TMS.
    """
    canonical_payload = json.dumps(
        dict(payload),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    material = f"{operation_type}:{awb}:{logical_id}:{canonical_payload}"
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()[:24]
    return f"prq-{operation_type}-{digest}"

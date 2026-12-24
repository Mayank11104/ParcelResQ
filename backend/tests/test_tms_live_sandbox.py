"""Controlled live integration tests against the Dellivery TMS sandbox.

Skipped by default unless RUN_LIVE_TMS_TESTS=1 is set explicitly.
Uses backend/.env credentials and operates strictly on read-only endpoints
plus one isolated POST /v1/sandbox/ndr test shipment. Never logs keys.
"""

import os
import pytest

from app.core.config import Settings
from app.integrations.dellivery_tms import (
    DelliveryTMSClient,
    ReattemptRequest,
    SandboxNdrCreateRequest,
)
from app.shared.enums import OperationOutcomeState


@pytest.mark.live_sandbox
@pytest.mark.skipif(
    os.getenv("RUN_LIVE_TMS_TESTS") != "1",
    reason="Set RUN_LIVE_TMS_TESTS=1 to execute controlled live TMS sandbox tests.",
)
async def test_controlled_live_sandbox_smoke() -> None:
    settings = Settings()
    assert settings.dellivery_tms_api_key is not None, "Missing key in backend/.env"

    async with DelliveryTMSClient(settings=settings) as client:
        page = await client.get_ndr_page(status="open", page=1, per_page=2)
        assert page.total >= 2000
        assert len(page.data) == 2

        ok_pin = await client.check_pincode("560038")
        assert ok_pin.is_deliverable is True

        bad_pin = await client.check_pincode("40002")
        assert bad_pin.valid is False and bad_pin.serviceable is False

        # Isolated sandbox NDR creation & idempotent reattempt
        ndr = await client.create_sandbox_ndr(
            SandboxNdrCreateRequest(
                reason_code="CUSTOMER_NOT_REACHABLE",
                language="en",
                customer_name="Pytest Live Check",
            )
        )
        res = await client.schedule_reattempt(
            ndr.awb,
            ReattemptRequest(
                date="2026-12-25",
                slot="afternoon",
                note="Controlled live test",
            ),
            logical_id=f"live-smoke-{ndr.ndr_id}",
        )
        assert res.outcome_state == OperationOutcomeState.CONFIRMED_SUCCESS
        assert res.data is not None
        assert res.data.status == "REATTEMPT_SCHEDULED"

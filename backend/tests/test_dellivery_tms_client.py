"""Comprehensive tests for DelliveryTMSClient covering all 18 required scenarios."""

import asyncio
import logging

import httpx
import pytest

from app.integrations.dellivery_tms import (
    AddressUpdateRequest,
    DelliveryTMSClient,
    PerKeyRateLimiterRegistry,
    ReattemptRequest,
    RtoRequest,
    TMSAuthenticationError,
    TMSTransientError,
)
from app.shared.enums import OperationOutcomeState, RequestPriority
from tests.fakes.fake_tms import FakeDelliveryTMSTransport, FaultAction


def _make_client(
    fake_tms: FakeDelliveryTMSTransport,
    *,
    api_key: str = "tms_test_valid_key_12345",
    max_retries: int = 3,
    rpm_limit: int = 25,
) -> tuple[DelliveryTMSClient, httpx.AsyncClient]:
    now = 0.0

    def clock() -> float:
        return now

    async def fast_sleep(seconds: float) -> None:
        nonlocal now
        now += seconds
        await asyncio.sleep(0)

    limiter = PerKeyRateLimiterRegistry(
        rpm_limit=rpm_limit,
        window_seconds=60.0,
        clock=clock,
        sleep_fn=fast_sleep,
    )
    http_client = httpx.AsyncClient(
        base_url="https://d2fx6o52qv8n2b.cloudfront.net",
        transport=fake_tms,
        timeout=5.0,
    )
    client = DelliveryTMSClient(
        base_url="https://d2fx6o52qv8n2b.cloudfront.net",
        default_api_key=api_key,
        rate_limiter=limiter,
        http_client=http_client,
        max_retries=max_retries,
        retry_base_seconds=0.1,
        retry_max_seconds=1.0,
        sleep_fn=fast_sleep,
        jitter_fn=lambda lo, hi: hi,
    )
    return client, http_client


async def test_1_auth_success_and_401_failure() -> None:
    fake = FakeDelliveryTMSTransport()
    fake.seed_ndr(ndr_id="NDR001", awb="DLV001")
    client, hc = _make_client(fake)
    async with hc:
        page = await client.get_ndr_page()
        assert page.total == 1

        with pytest.raises(TMSAuthenticationError) as exc_info:
            await client.get_ndr_page(api_key="tms_invalid_key")
        assert exc_info.value.status_code == 401
        assert exc_info.value.error_code == "UNAUTHORIZED"


async def test_2_ndr_pagination_until_next_page_null() -> None:
    fake = FakeDelliveryTMSTransport()
    for i in range(1, 126):
        fake.seed_ndr(ndr_id=f"NDR{i:03d}", awb=f"DLV{i:03d}")
    client, hc = _make_client(fake)
    async with hc:
        records = await client.fetch_all_ndrs(per_page=50)
        assert len(records) == 125
        assert {r.ndr_id for r in records} == {f"NDR{i:03d}" for i in range(1, 126)}
        assert [r["query"]["page"] for r in fake.request_log] == ["1", "2", "3"]


async def test_3_and_4_awb_lookup_and_shipment_retrieval() -> None:
    fake = FakeDelliveryTMSTransport()
    fake.seed_ndr(ndr_id="NDR001", awb="DLV100", reason_code="ADDRESS_ISSUE")
    fake.seed_ndr(ndr_id="NDR002", awb="DLV200")
    client, hc = _make_client(fake)
    async with hc:
        ndr_resp = await client.get_ndr_by_awb("DLV100")
        assert len(ndr_resp.data) == 1
        assert ndr_resp.data[0].awb == "DLV100"

        shipment = await client.get_shipment("DLV100")
        assert shipment.awb == "DLV100"
        assert shipment.status == "NDR"
        assert shipment.timeline[0].event == "DELIVERY_FAILED"


async def test_5_6_7_pincode_serviceability_states() -> None:
    fake = FakeDelliveryTMSTransport()
    client, hc = _make_client(fake)
    async with hc:
        ok = await client.check_pincode("560038")
        assert ok.valid is True and ok.serviceable is True and ok.is_deliverable is True

        unserviceable = await client.check_pincode("999999")
        assert unserviceable.valid is True
        assert unserviceable.serviceable is False
        assert unserviceable.is_deliverable is False

        invalid = await client.check_pincode("40002")
        assert invalid.valid is False
        assert invalid.serviceable is False
        assert invalid.is_deliverable is False


async def test_8_reattempt_success_and_validation_failure() -> None:
    fake = FakeDelliveryTMSTransport()
    fake.seed_ndr(ndr_id="NDR001", awb="DLV001")
    client, hc = _make_client(fake)
    async with hc:
        # Sunday rejected deterministically by TMS -> confirmed_failure, no retries
        sun = await client.schedule_reattempt(
            "DLV001",
            ReattemptRequest(date="2026-12-27", slot="morning", note="Sunday"),
            logical_id="conv-1",
        )
        assert sun.outcome_state == OperationOutcomeState.CONFIRMED_FAILURE
        assert sun.error_code == "SUNDAY"
        assert sun.attempts == 1

        # Valid slot -> confirmed_success
        ok = await client.schedule_reattempt(
            "DLV001",
            ReattemptRequest(date="2026-12-25", slot="afternoon", note="Confirmed"),
            logical_id="conv-1",
        )
        assert ok.outcome_state == OperationOutcomeState.CONFIRMED_SUCCESS
        assert ok.data is not None
        assert ok.data.status == "REATTEMPT_SCHEDULED"
        assert ok.data.next_attempt is not None
        assert ok.data.next_attempt.date == "2026-12-25"


async def test_9_address_update_does_not_auto_schedule_reattempt() -> None:
    fake = FakeDelliveryTMSTransport()
    fake.seed_ndr(ndr_id="NDR001", awb="DLV001", reason_code="ADDRESS_ISSUE")
    client, hc = _make_client(fake)
    async with hc:
        res = await client.update_address(
            "DLV001",
            AddressUpdateRequest(
                line1="Flat 302, Shanti Apartments",
                landmark="SBI ATM",
                city="Bengaluru",
                pincode="560038",
            ),
            logical_id="conv-addr",
        )
        assert res.outcome_state == OperationOutcomeState.CONFIRMED_SUCCESS
        assert res.data is not None
        assert res.data.status == "NDR"
        assert res.data.next_attempt is None
        assert res.data.address.pincode == "560038"
        # Verify no /reattempt call was made automatically
        assert not any(r["path"].endswith("/reattempt") for r in fake.request_log)


async def test_10_prepaid_conversion_returns_payment_link() -> None:
    fake = FakeDelliveryTMSTransport()
    fake.seed_ndr(ndr_id="NDR001", awb="DLV001", reason_code="COD_NOT_READY")
    client, hc = _make_client(fake)
    async with hc:
        res = await client.switch_to_prepaid("DLV001", logical_id="conv-pay")
        assert res.outcome_state == OperationOutcomeState.CONFIRMED_SUCCESS
        assert res.data is not None
        assert res.data.payment_mode == "PREPAID_PENDING"
        assert res.data.payment_link == "https://pay.dellivery.example/DLV001"


async def test_11_and_12_rto_and_opt_out() -> None:
    fake = FakeDelliveryTMSTransport()
    fake.seed_ndr(ndr_id="NDR001", awb="DLV_RTO", reason_code="CUSTOMER_REFUSED")
    fake.seed_ndr(ndr_id="NDR002", awb="DLV_OPT")
    client, hc = _make_client(fake)
    async with hc:
        rto = await client.confirm_rto(
            "DLV_RTO",
            RtoRequest(reason="Customer never ordered"),
            logical_id="conv-rto",
        )
        assert rto.outcome_state == OperationOutcomeState.CONFIRMED_SUCCESS
        assert rto.data is not None
        assert rto.data.status == "RTO_CONFIRMED"

        opt = await client.register_opt_out("DLV_OPT", logical_id="conv-opt")
        assert opt.outcome_state == OperationOutcomeState.CONFIRMED_SUCCESS
        assert opt.data is not None
        assert opt.data.opted_out is True


async def test_13_http_429_and_retry_after() -> None:
    fake = FakeDelliveryTMSTransport()
    fake.seed_ndr(ndr_id="NDR001", awb="DLV001")
    fake.enqueue_fault(
        "GET",
        "/v1/shipments/DLV001",
        FaultAction(
            status_code=429,
            headers={"Retry-After": "3"},
            body={"error": {"code": "RATE_LIMITED", "message": "Slow down"}},
        ),
    )
    client, hc = _make_client(fake)
    async with hc:
        shipment = await client.get_shipment("DLV001")
        assert shipment.awb == "DLV001"
        assert len(fake.request_log) == 2


async def test_14_and_15_http_500_connection_reset_and_timeout() -> None:
    fake = FakeDelliveryTMSTransport()
    fake.seed_ndr(ndr_id="NDR001", awb="DLV001")
    fake.enqueue_fault("GET", "/v1/shipments/DLV001", FaultAction(status_code=500))
    fake.enqueue_fault(
        "GET",
        "/v1/shipments/DLV001",
        FaultAction(raise_exc=httpx.RemoteProtocolError),
    )
    fake.enqueue_fault(
        "GET",
        "/v1/shipments/DLV001",
        FaultAction(raise_exc=httpx.ReadTimeout),
    )
    client, hc = _make_client(fake, max_retries=3)
    async with hc:
        shipment = await client.get_shipment("DLV001")
        assert shipment.awb == "DLV001"
        assert len(fake.request_log) == 4

        # Exhausted 500s on read raises TMSTransientError
        for _ in range(4):
            fake.enqueue_fault("GET", "/v1/shipments/DLV001", FaultAction(status_code=502))
        with pytest.raises(TMSTransientError):
            await client.get_shipment("DLV001")


async def test_16_same_idempotency_key_replay_prevents_duplicates() -> None:
    fake = FakeDelliveryTMSTransport()
    fake.seed_ndr(ndr_id="NDR001", awb="DLV001")
    client, hc = _make_client(fake)
    req = ReattemptRequest(date="2026-12-25", slot="afternoon", note="Once")
    async with hc:
        first = await client.schedule_reattempt("DLV001", req, logical_id="conv-dup")
        second = await client.schedule_reattempt("DLV001", req, logical_id="conv-dup")
        assert first.idempotency_key == second.idempotency_key
        assert first.outcome_state == OperationOutcomeState.CONFIRMED_SUCCESS
        assert second.outcome_state == OperationOutcomeState.CONFIRMED_SUCCESS

        shipment = await client.get_shipment("DLV001")
        reattempt_events = [
            e for e in shipment.timeline if e.event == "REATTEMPT_SCHEDULED"
        ]
        assert len(reattempt_events) == 1


async def test_17_ambiguous_write_reconciles_to_confirmed_success_or_unknown() -> None:
    # Case A: Server commits write then drops response across all POST retries ->
    # GET /shipments/{awb} verifies REATTEMPT_SCHEDULED -> confirmed_success
    fake = FakeDelliveryTMSTransport()
    fake.seed_ndr(ndr_id="NDR001", awb="DLV_LOST")
    fake.enqueue_fault(
        "POST",
        "/v1/shipments/DLV_LOST/reattempt",
        FaultAction(raise_exc=httpx.ReadTimeout, commit_before_fault=True),
    )
    fake.enqueue_fault(
        "POST",
        "/v1/shipments/DLV_LOST/reattempt",
        FaultAction(raise_exc=httpx.RemoteProtocolError),
    )
    client, hc = _make_client(fake, max_retries=1)
    async with hc:
        res = await client.schedule_reattempt(
            "DLV_LOST",
            ReattemptRequest(date="2026-12-26", slot="evening", note="Drop test"),
            logical_id="conv-lost",
        )
        assert res.outcome_state == OperationOutcomeState.CONFIRMED_SUCCESS
        assert res.data is not None
        assert res.data.next_attempt is not None
        assert res.data.next_attempt.date == "2026-12-26"
        assert res.reconciled_from_shipment is not None

        post_keys = {
            r["idempotency_key"]
            for r in fake.request_log
            if r["method"] == "POST"
        }
        assert len(post_keys) == 1  # Exact same key reused on retry

    # Case B: Server fails BEFORE committing and reconciliation sees no change ->
    # returns unknown_pending_reconciliation (NEVER falsely reports success)
    fake2 = FakeDelliveryTMSTransport()
    fake2.seed_ndr(ndr_id="NDR002", awb="DLV_UNK")
    for _ in range(2):
        fake2.enqueue_fault(
            "POST",
            "/v1/shipments/DLV_UNK/reattempt",
            FaultAction(status_code=500),
        )
    client2, hc2 = _make_client(fake2, max_retries=1)
    async with hc2:
        res2 = await client2.schedule_reattempt(
            "DLV_UNK",
            ReattemptRequest(date="2026-12-26", slot="morning", note="Uncertain"),
            logical_id="conv-unk",
        )
        assert res2.outcome_state == OperationOutcomeState.UNKNOWN_PENDING_RECONCILIATION
        assert res2.data is None


async def test_18_concurrent_requests_share_limiter_and_redact_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake = FakeDelliveryTMSTransport()
    for i in range(1, 32):
        fake.seed_ndr(ndr_id=f"NDR{i:03d}", awb=f"DLV{i:03d}")

    # Inject a fault to verify warning logs redact the API key
    fake.enqueue_fault("GET", "/v1/shipments/DLV001", FaultAction(status_code=500))

    client, hc = _make_client(
        fake,
        api_key="tms_test_valid_key_12345",
        rpm_limit=25,
    )
    caplog.set_level(logging.WARNING)
    async with hc:
        results = await asyncio.gather(
            *(
                client.get_shipment(
                    f"DLV{i:03d}",
                    priority=(
                        RequestPriority.LIVE if i % 2 == 0 else RequestPriority.BACKGROUND
                    ),
                )
                for i in range(1, 31)
            )
        )
        assert len(results) == 30
        assert "tms_test_valid_key_12345" not in caplog.text

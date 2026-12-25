"""Shared NDR ingestion service for both TMS polling and defensive webhooks."""

import logging
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession

from app.features.ndr.repository import upsert_ndr_batch
from app.features.ndr.schemas import NdrPollSyncResponse, WebhookIngestResponse
from app.integrations.dellivery_tms import (
    DelliveryTMSClient,
    NdrEventItem,
    ShipmentDetail,
    TMSNotFoundError,
)
from app.shared.dependencies import TenantContext
from app.shared.enums import RequestPriority
from app.shared.security import InvalidPaymentLinkError, validate_payment_link

logger = logging.getLogger(__name__)


def _extract_awb_from_webhook(payload: Any) -> str | None:
    """Extract an AWB defensively from plausible webhook shapes without guessing undocumented contracts."""
    if not isinstance(payload, dict):
        return None

    direct = payload.get("awb")
    if isinstance(direct, str) and direct.strip():
        return direct.strip()

    for container_key in ("data", "shipment", "ndr"):
        nested = payload.get(container_key)
        if isinstance(nested, dict):
            nested_awb = nested.get("awb")
            if isinstance(nested_awb, str) and nested_awb.strip():
                return nested_awb.strip()
    return None


class NdrIngestionService:
    """Unified tenant-scoped NDR ingestion service used by polling and webhooks."""

    async def ingest_items(
        self,
        session: AsyncSession,
        *,
        tms_key_hash: str,
        items: list[NdrEventItem],
        source: Literal["polling", "webhook"],
        shipments_by_awb: dict[str, ShipmentDetail] | None = None,
    ) -> tuple[int, int]:
        """Persist NDR events atomically through the shared chunked upsert pipeline."""
        try:
            created, updated = await upsert_ndr_batch(
                session,
                tms_key_hash=tms_key_hash,
                items=items,
                source=source,
                shipments_by_awb=shipments_by_awb,
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        return created, updated

    async def poll_open_ndrs(
        self,
        session: AsyncSession,
        *,
        tenant: TenantContext,
        tms_client: DelliveryTMSClient,
        status: str = "open",
        per_page: int = 50,
    ) -> NdrPollSyncResponse:
        """Fetch paginated NDRs from Dellivery TMS until next_page is null and ingest them."""
        items = await tms_client.fetch_all_ndrs(
            status=status,
            per_page=per_page,
            api_key=tenant.raw_api_key,
            priority=RequestPriority.BACKGROUND,
        )
        created, updated = await self.ingest_items(
            session,
            tms_key_hash=tenant.tms_key_hash,
            items=items,
            source="polling",
        )
        logger.info(
            "Polled NDRs for tenant=%s fetched=%s created=%s updated=%s",
            tenant.masked_key,
            len(items),
            created,
            updated,
        )
        return NdrPollSyncResponse(
            fetched_count=len(items),
            created_count=created,
            updated_count=updated,
        )

    async def ingest_webhook(
        self,
        session: AsyncSession,
        *,
        tenant: TenantContext,
        tms_client: DelliveryTMSClient,
        payload: Any,
    ) -> WebhookIngestResponse:
        """Handle incoming webhook strictly by hydrating authoritative state from TMS GET APIs.

        Never persists untrusted webhook JSON when TMS hydration fails.
        Never claims cryptographic webhook authenticity because no signature header
        is documented by the Dellivery TMS sandbox.
        """
        awb = _extract_awb_from_webhook(payload)
        if not awb:
            raise ValueError("Webhook payload does not contain an identifiable AWB")

        items: list[NdrEventItem] = []
        shipments_by_awb: dict[str, ShipmentDetail] = {}

        try:
            ndr_resp = await tms_client.get_ndr_by_awb(
                awb,
                api_key=tenant.raw_api_key,
                priority=RequestPriority.LIVE,
            )
            if ndr_resp.data:
                items = ndr_resp.data
        except TMSNotFoundError:
            pass

        if not items:
            raise ValueError(
                f"Webhook hydration failed: no NDR record found in TMS for AWB {awb}"
            )

        try:
            shipment_detail = await tms_client.get_shipment(
                awb,
                api_key=tenant.raw_api_key,
                priority=RequestPriority.LIVE,
            )
            validate_payment_link(shipment_detail.payment_link)
            shipments_by_awb[awb] = shipment_detail
        except InvalidPaymentLinkError as exc:
            raise ValueError(
                "Webhook hydration rejected: TMS shipment returned an unsafe payment link"
            ) from exc
        except TMSNotFoundError as exc:
            raise ValueError(
                f"Webhook hydration failed: shipment {awb} not found in TMS"
            ) from exc

        created, updated = await self.ingest_items(
            session,
            tms_key_hash=tenant.tms_key_hash,
            items=items,
            source="webhook",
            shipments_by_awb=shipments_by_awb,
        )
        logger.info(
            "Webhook ingested for tenant=%s awb=%s hydrated=True created=%s updated=%s",
            tenant.masked_key,
            awb,
            created,
            updated,
        )
        return WebhookIngestResponse(
            accepted=True,
            authenticity_verified=False,
            awb=awb,
            hydrated_from_tms=True,
            created_count=created,
            updated_count=updated,
        )

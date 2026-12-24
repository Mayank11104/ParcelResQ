"""Shared NDR ingestion service for both TMS polling and defensive webhooks."""

import logging
from typing import Any, Literal

from pydantic import ValidationError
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


def _try_parse_webhook_ndr_item(payload: dict[str, Any]) -> NdrEventItem | None:
    candidates = [payload]
    for container_key in ("data", "ndr"):
        nested = payload.get(container_key)
        if isinstance(nested, dict):
            candidates.append(nested)

    for candidate in candidates:
        try:
            return NdrEventItem.model_validate(candidate)
        except ValidationError:
            continue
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
        """Persist NDR events through the shared idempotent upsert pipeline."""
        created, updated = await upsert_ndr_batch(
            session,
            tms_key_hash=tms_key_hash,
            items=items,
            source=source,
            shipments_by_awb=shipments_by_awb,
        )
        await session.commit()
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
        """Handle incoming webhook defensively, hydrating from TMS GET endpoints.

        Never claims cryptographic webhook authenticity because no signature header
        is documented by the Dellivery TMS sandbox.
        """
        awb = _extract_awb_from_webhook(payload)
        if not awb:
            raise ValueError("Webhook payload does not contain an identifiable AWB")

        hydrated_from_tms = False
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
                hydrated_from_tms = True
        except TMSNotFoundError:
            pass

        try:
            shipment_detail = await tms_client.get_shipment(
                awb,
                api_key=tenant.raw_api_key,
                priority=RequestPriority.LIVE,
            )
            shipments_by_awb[awb] = shipment_detail
            hydrated_from_tms = True
        except TMSNotFoundError:
            pass

        if not items and isinstance(payload, dict):
            fallback_item = _try_parse_webhook_ndr_item(payload)
            if fallback_item is not None and fallback_item.awb == awb:
                items = [fallback_item]

        if not items:
            raise ValueError(
                f"No valid NDR event found for AWB {awb} in TMS or webhook payload"
            )

        created, updated = await self.ingest_items(
            session,
            tms_key_hash=tenant.tms_key_hash,
            items=items,
            source="webhook",
            shipments_by_awb=shipments_by_awb,
        )
        logger.info(
            "Webhook ingested for tenant=%s awb=%s hydrated=%s created=%s updated=%s",
            tenant.masked_key,
            awb,
            hydrated_from_tms,
            created,
            updated,
        )
        return WebhookIngestResponse(
            accepted=True,
            authenticity_verified=False,
            awb=awb,
            hydrated_from_tms=hydrated_from_tms,
            created_count=created,
            updated_count=updated,
        )

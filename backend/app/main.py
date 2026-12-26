"""ParcelResQ FastAPI application entry point."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.core.config import get_settings
from app.core.database import dispose_engine, get_session_factory
from app.core.logging import configure_logging
from app.core.security_middleware import (
    RequestSizeLimitMiddleware,
    SecurityHeadersMiddleware,
    parse_cors_origins,
)
from app.features.auth.router import router as auth_router
from app.features.automation.polling import ContinuousNdrPoller
from app.features.automation.reminders import DurableReminderWorker
from app.features.automation.router import router as automation_router
from app.features.conversations.customer_router import router as customer_router
from app.features.conversations.router import router as conversations_router
from app.features.ndr.router import router as ndr_router
from app.features.operations.router import router as operations_router
from app.features.recovery.dispatcher import TmsOperationDispatcher
from app.features.recovery.router import router as recovery_router
from app.integrations.dellivery_tms import DelliveryTMSClient
from app.shared.dependencies import TenantContext
from app.shared.security import hash_api_key, mask_api_key
from pydantic import SecretStr


async def _resolve_configured_tenant(tms_key_hash: str) -> TenantContext | None:
    """Resolve only server-configured TMS credentials matching tms_key_hash."""
    settings = get_settings()
    for secret in (
        settings.dellivery_tms_api_key,
        settings.webhook_tms_api_key,
        settings.demo_operator_tms_api_key,
    ):
        if secret is None:
            continue
        raw = secret.get_secret_value()
        if hash_api_key(raw) == tms_key_hash:
            return TenantContext(
                tms_key_hash=tms_key_hash,
                masked_key=mask_api_key(raw),
                _api_key=SecretStr(raw),
            )
    return None


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Initialize shared single-process clients and dispose cleanly on exit."""
    settings = get_settings()
    configure_logging(settings.log_level)
    tms_client = DelliveryTMSClient(settings=settings)
    app.state.tms_client = tms_client
    stop_event = asyncio.Event()
    bg_tasks: list[asyncio.Task[None]] = []
    if settings.tms_dispatcher_enabled and settings.database_url:
        dispatcher = TmsOperationDispatcher(
            session_factory=get_session_factory(),
            tms_client=tms_client,
            tenant_resolver=_resolve_configured_tenant,
        )
        bg_tasks.append(
            asyncio.create_task(
                dispatcher.run_forever(
                    interval_seconds=settings.tms_dispatcher_interval_seconds,
                    stop_event=stop_event,
                )
            )
        )
    if settings.ndr_poller_enabled and settings.database_url:
        async def _configured_tenants() -> list[TenantContext]:
            tenants: list[TenantContext] = []
            seen: set[str] = set()
            for secret in (
                settings.dellivery_tms_api_key,
                settings.webhook_tms_api_key,
                settings.demo_operator_tms_api_key,
            ):
                if secret is None:
                    continue
                raw = secret.get_secret_value().strip()
                if not raw:
                    continue
                h = hash_api_key(raw)
                if h in seen:
                    continue
                seen.add(h)
                tenants.append(
                    TenantContext(
                        tms_key_hash=h,
                        masked_key=mask_api_key(raw),
                        _api_key=SecretStr(raw),
                    )
                )
            return tenants

        poller = ContinuousNdrPoller(
            session_factory=get_session_factory(),
            tms_client=tms_client,
            per_page=settings.ndr_poller_per_page,
            max_pages_per_cycle=settings.ndr_poller_max_pages_per_cycle,
        )
        bg_tasks.append(
            asyncio.create_task(
                poller.run_forever(
                    tenant_provider=_configured_tenants,
                    interval_seconds=settings.ndr_poller_interval_seconds,
                    stop_event=stop_event,
                )
            )
        )
    if settings.reminder_worker_enabled and settings.database_url:
        reminder_worker = DurableReminderWorker(
            session_factory=get_session_factory(),
            settings=settings,
        )
        bg_tasks.append(
            asyncio.create_task(
                reminder_worker.run_forever(
                    interval_seconds=settings.reminder_worker_interval_seconds,
                    stop_event=stop_event,
                )
            )
        )
    try:
        yield
    finally:
        stop_event.set()
        for task in bg_tasks:
            task.cancel()
        for task in bg_tasks:
            try:
                await task
            except asyncio.CancelledError:
                pass
        await tms_client.aclose()
        await dispose_engine()


def create_app() -> FastAPI:
    """Construct the ParcelResQ FastAPI application."""
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.tenant_resolver = _resolve_configured_tenant

    allowed_origins = parse_cors_origins(settings.cors_allowed_origins)
    if allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=allowed_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
            allow_headers=[
                "Authorization",
                "Content-Type",
                "Idempotency-Key",
                "X-Ops-API-Key",
                "X-Webhook-Token",
                "X-Customer-Token",
            ],
        )
    app.add_middleware(
        RequestSizeLimitMiddleware,
        default_max_bytes=settings.max_request_body_bytes,
        customer_max_bytes=settings.max_customer_request_body_bytes,
    )
    app.add_middleware(
        SecurityHeadersMiddleware,
        enable_hsts=(settings.environment.strip().lower() == "production"),
    )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        """Return sanitized HTTP 422 errors without echoing raw inputs or internals."""
        sanitized = [
            {
                "loc": list(err.get("loc", ())),
                "msg": str(err.get("msg", "Invalid request input")),
                "type": str(err.get("type", "validation_error")),
            }
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={"detail": sanitized},
        )

    @app.get("/api/health", tags=["System"])
    async def health_check() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(auth_router)
    app.include_router(automation_router)
    app.include_router(conversations_router)
    app.include_router(customer_router)
    app.include_router(ndr_router)
    app.include_router(recovery_router)
    app.include_router(operations_router)
    return app


app = create_app()

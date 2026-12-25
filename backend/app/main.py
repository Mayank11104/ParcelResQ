"""ParcelResQ FastAPI application entry point."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.core.config import get_settings
from app.core.database import dispose_engine
from app.core.logging import configure_logging
from app.features.ndr.router import router as ndr_router
from app.features.operations.router import router as operations_router
from app.features.recovery.router import router as recovery_router
from app.integrations.dellivery_tms import DelliveryTMSClient


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Initialize shared single-process clients and dispose cleanly on exit."""
    settings = get_settings()
    configure_logging(settings.log_level)
    tms_client = DelliveryTMSClient(settings=settings)
    app.state.tms_client = tms_client
    try:
        yield
    finally:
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

    app.include_router(ndr_router)
    app.include_router(recovery_router)
    app.include_router(operations_router)
    return app


app = create_app()

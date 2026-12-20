"""FastAPI application."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.auth.routes import router as auth_router
from app.config import get_settings
from app.db.session import get_engine
from app.errors import register_error_handlers
from app.health import router as health_router
from app.logging import setup_logging
from app.middleware import RequestContextMiddleware


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    setup_logging()
    yield
    await get_engine().dispose()


def create_app() -> FastAPI:
    is_prod = get_settings().environment == "prod"
    app = FastAPI(
        title="Wig maker customer service bot",
        lifespan=lifespan,
        docs_url=None if is_prod else "/api/docs",
        redoc_url=None,
        openapi_url=None if is_prod else "/api/openapi.json",
    )
    app.add_middleware(RequestContextMiddleware)
    register_error_handlers(app)
    app.include_router(health_router)
    app.include_router(auth_router, prefix="/api/v1")
    return app

"""FastAPI application."""

import logging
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
from app.routes.bot import router as bot_router
from app.routes.conversations import router as conversations_router
from app.routes.inquiries import router as inquiries_router


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    setup_logging()
    if get_settings().auth.skip_mfa:
        logging.getLogger(__name__).warning("two-step authentication is off (AUTH__SKIP_MFA)")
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
    app.include_router(inquiries_router, prefix="/api/v1")
    app.include_router(conversations_router, prefix="/api/v1")
    app.include_router(bot_router, prefix="/api/v1")
    if not is_prod:
        # Not registered at all in production, rather than disabled by a setting.
        from app.routes.demo import router as demo_router
        from app.routes.test_chat import router as test_chat_router

        app.include_router(test_chat_router, prefix="/api/v1")
        app.include_router(demo_router, prefix="/api/v1")
    return app

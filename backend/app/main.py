import logging
import re
import threading
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from alembic.config import Config
from fastapi import FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from alembic import command
from app import __version__
from app.api.v1.router import api_router
from app.core.config import settings
from app.core.errors import IntelVaultError
from app.core.http import close_client
from app.core.logging import request_id_ctx, setup_logging
from app.db.session import engine
from app.services.embedding_service import DeterministicEmbeddingProvider, get_embedding_provider

logger = logging.getLogger(__name__)

backend_root = Path(__file__).resolve().parent.parent

# Tables locked against Supabase's auto-generated public REST API (see README).
RLS_TABLES = (
    "workspaces",
    "workspace_memberships",
    "documents",
    "document_versions",
    "document_chunks",
    "chat_sessions",
    "chat_messages",
    "document_share_links",
    "audit_events",
    "chat_metrics",
    "users",
    "refresh_tokens",
    "alembic_version",
)

_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9\-_.]{1,64}$")


def _run_migrations() -> None:
    alembic_cfg = Config(str(backend_root / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_root / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", settings.DATABASE_URL.replace("%", "%%"))
    alembic_cfg.attributes["configure_logger"] = False
    command.upgrade(alembic_cfg, "head")


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("application_startup", extra={"app": settings.APP_NAME})

    # Alembic's env.py calls asyncio.run(), which cannot run inside the
    # server's event loop, so migrations run on a separate thread.
    try:
        thread = threading.Thread(target=_run_migrations)
        thread.start()
        thread.join()
        logger.info("database_migrations_applied")
    except Exception:
        logger.exception("database_migrations_failed")

    # Enabling RLS with no policies denies all access through Supabase's
    # public Data API (anon/authenticated roles). The backend connects as the
    # table owner, so its own queries are unaffected; authorization for the API
    # itself is enforced by the RBAC checks on every route.
    try:
        async with engine.begin() as conn:
            for table in RLS_TABLES:
                await conn.execute(text(f"ALTER TABLE IF EXISTS {table} ENABLE ROW LEVEL SECURITY"))
        logger.info("row_level_security_enabled")
    except Exception:
        logger.exception("row_level_security_enable_failed")

    if isinstance(get_embedding_provider(), DeterministicEmbeddingProvider):
        logger.warning(
            "deterministic_embeddings_active: GEMINI_API_KEY is not set, so document "
            "vectors are hash-based and retrieval will not be semantic"
        )

    yield

    await close_client()
    await engine.dispose()
    logger.info("application_shutdown", extra={"app": settings.APP_NAME})


class RequestIDMiddleware:
    """Tag each request with an ID, expose it as X-Request-ID and in every log line."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        incoming = ""
        for name, value in scope.get("headers", []):
            if name == b"x-request-id":
                incoming = value.decode("latin-1")
                break
        request_id = incoming if _REQUEST_ID_PATTERN.match(incoming) else uuid.uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id
        token = request_id_ctx.set(request_id)

        async def send_with_request_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                message.setdefault("headers", [])
                message["headers"].append((b"x-request-id", request_id.encode("latin-1")))
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        finally:
            request_id_ctx.reset(token)


def _cors_headers_for(request: Request) -> dict[str, str]:
    """CORS headers for responses produced outside CORSMiddleware (unhandled 500s)."""
    origin = request.headers.get("origin")
    if origin and ("*" in settings.CORS_ORIGINS or origin in settings.CORS_ORIGINS):
        return {
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Credentials": "true",
            "Vary": "Origin",
        }
    return {}


def _request_id(request: Request) -> str:
    return getattr(request.state, "request_id", None) or request_id_ctx.get()


def create_app() -> FastAPI:
    setup_logging(settings.LOG_LEVEL)

    app = FastAPI(
        title=settings.APP_NAME,
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs" if settings.DEBUG else None,
        redoc_url="/redoc" if settings.DEBUG else None,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID", "Retry-After", "Content-Disposition"],
    )
    app.add_middleware(RequestIDMiddleware)

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        # Validation ctx can contain Exception objects that are not JSON serializable.
        return JSONResponse(
            status_code=422,
            content={"detail": jsonable_encoder(exc.errors(), custom_encoder={Exception: str})},
        )

    @app.exception_handler(IntelVaultError)
    async def intelvault_error_handler(request: Request, exc: IntelVaultError) -> JSONResponse:
        if exc.status_code >= 500:
            logger.error(
                "service_error",
                extra={"status": exc.status_code, "error": str(getattr(exc, "detail", exc.message))},
            )
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.message},
            headers=exc.headers,
        )

    @app.exception_handler(Exception)
    async def global_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        # Full details go to the server log only; clients get an ID to report.
        request_id = _request_id(request)
        logger.error(
            "unhandled_exception",
            exc_info=(type(exc), exc, exc.__traceback__),
            extra={"path": request.url.path, "method": request.method},
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "Internal server error", "request_id": request_id},
            headers={**_cors_headers_for(request), "X-Request-ID": request_id},
        )

    app.include_router(api_router, prefix=settings.API_V1_PREFIX)

    return app


app = create_app()

import asyncio
import secrets
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.cors import CORSMiddleware
from swagger_ui.utils import SWAGGER_UI_PY_ROOT

from app.auth import router as auth_router
from app.auth import csrf_router
from app.chat import router as chat_router
from app.config import get_settings
from app.config import Settings
from app.db import dispose_engine
from app.game import game_loop, router as game_router
from app.logging_config import configure_security_logging
from app.openapi_contract import install_frontend_openapi
from app.popular_passwords import load_popular_passwords
from app.security import csrf_middleware
from app.strategies import router as strategies_router
from app.po_mvp import router as profiles_router
from app.api_models import HealthResponse
from app.web import mount_frontend


configure_security_logging()


def create_app(app_settings: Settings | None = None) -> FastAPI:
    """Konfiguruje aplikację, routery i polityki zależne od środowiska."""
    app_settings = app_settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        """Ładuje wymagane dane i kontrolowanie uruchamia oraz kończy pętlę gry."""
        app.state.popular_passwords = load_popular_passwords(app_settings)
        task = (
            asyncio.create_task(game_loop(), name="roulette-game-loop")
            if app_settings.game_loop_enabled
            else None
        )
        try:
            yield
        finally:
            if task is not None:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
            dispose_engine()

    instance = FastAPI(
        title="Ruletka",
        debug=not app_settings.is_production,
        docs_url=None,
        redoc_url=None if app_settings.is_production else "/redoc",
        openapi_url=None if app_settings.is_production else "/openapi.json",
        lifespan=lifespan,
    )
    instance.include_router(csrf_router)
    instance.include_router(auth_router)
    instance.include_router(game_router)
    instance.include_router(chat_router)
    instance.include_router(strategies_router)
    instance.include_router(profiles_router)

    if app_settings.cors_origins:
        instance.add_middleware(
            CORSMiddleware,
            allow_origins=list(app_settings.cors_origins),
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["Content-Type", "X-CSRF-Token"],
        )
    install_frontend_openapi(instance)

    if not app_settings.is_production:
        openapi_url = instance.openapi_url
        if openapi_url is None:
            raise RuntimeError("OpenAPI must be enabled when Swagger UI is enabled")
        instance.mount(
            "/docs-assets",
            StaticFiles(directory=str(SWAGGER_UI_PY_ROOT / "static")),
            name="swagger-ui-assets",
        )

        @instance.get("/docs", include_in_schema=False)
        def swagger_docs() -> HTMLResponse:
            """Serwuje lokalny Swagger UI z nonce zgodnym z CSP."""
            nonce = secrets.token_urlsafe(24)
            swagger_html = get_swagger_ui_html(
                openapi_url=openapi_url,
                title=f"{instance.title} - Swagger UI",
                swagger_js_url="/docs-assets/swagger-ui-bundle.js",
                swagger_css_url="/docs-assets/swagger-ui.css",
                swagger_favicon_url="/docs-assets/favicon-32x32.png",
            )
            inline_script = b"<script>"
            if inline_script not in swagger_html.body:
                raise RuntimeError("FastAPI Swagger HTML no longer has the expected script")
            body = swagger_html.body.replace(
                inline_script,
                f'<script nonce="{nonce}">'.encode("utf-8"),
            )
            response = HTMLResponse(body)
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; "
                f"script-src 'self' 'nonce-{nonce}'; "
                "style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data:; "
                "font-src 'self' data:; "
                "connect-src 'self'; "
                "frame-ancestors 'none'; "
                "base-uri 'self'; "
                "form-action 'self'; "
                "object-src 'none'"
            )
            return response

    instance.middleware("http")(csrf_middleware)

    @instance.exception_handler(Exception)
    async def generic_internal_error(
        request: Request,
        exc: Exception,
    ) -> JSONResponse:
        """Ukrywa szczegóły wyjątków serwera w odpowiedzi HTTP."""
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error"},
        )

    @instance.get("/health", response_model=HealthResponse)
    def health():
        """Udostępnia prosty endpoint kontroli dostępności procesu."""
        return {"status": "ok"}

    mount_frontend(instance)
    return instance


app = create_app()
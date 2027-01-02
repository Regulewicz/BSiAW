import hashlib
import hmac
import ipaddress
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable

from fastapi import Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import get_db, get_sessionmaker
from app.logging_config import security_logger
from app.models import User, UserSession

SESSION_COOKIE = "ruletka_session"
PRE_CSRF_COOKIE = "ruletka_pre_csrf"
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
PREAUTH_CSRF_PATHS = frozenset(
    {"/api/auth/register", "/api/auth/login"}
)
@dataclass(frozen=True)
class AuthContext:
    user: User
    session: UserSession
    token_hash: bytes


def new_session_values(user_id: int) -> tuple[str, UserSession]:
    """Generuje token jednorazowy i zapisuje w sesji tylko jego skrót SHA-256."""
    settings = get_settings()
    token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    record = UserSession(
        token_hash=hashlib.sha256(token.encode("utf-8")).digest(),
        user_id=user_id,
        csrf_token=secrets.token_urlsafe(32),
        created_at=now,
        last_seen_at=now,
        expires_at=now + timedelta(hours=settings.session_max_hours),
    )
    return token, record


def _trusted_proxy(peer: str, settings: Settings) -> bool:
    """Sprawdza peer względem jawnej listy proxy przed zaufaniem X-Forwarded-For."""
    if not settings.forwarded_allow_ips:
        return False
    try:
        peer_address = ipaddress.ip_address(peer)
    except ValueError:
        return False
    for value in settings.forwarded_allow_ips.split(","):
        value = value.strip()
        if not value:
            continue
        if value == "*":
            return True
        try:
            if peer_address in ipaddress.ip_network(value, strict=False):
                return True
        except ValueError:
            continue
    return False


def get_client_ip(request: Request, settings: Settings | None = None) -> str:
    """Wyznacza poprawny adres klienta bez przyjmowania nagłówka od obcych peerów."""
    settings = settings or get_settings()
    peer = request.client.host if request.client else "127.0.0.1"
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded and _trusted_proxy(peer, settings):
        candidate = forwarded.split(",", maxsplit=1)[0].strip()
        try:
            return str(ipaddress.ip_address(candidate))
        except ValueError:
            pass
    try:
        return str(ipaddress.ip_address(peer))
    except ValueError:
        return "127.0.0.1"


def authenticate_token(
    db: Session,
    token: str | None,
    *,
    now: datetime | None = None,
    update_last_seen: bool = True,
) -> AuthContext | None:
    """Weryfikuje skrót tokena oraz limity sesji, usuwając sesje wygasłe."""
    if not token:
        return None
    settings = get_settings()
    now = now or datetime.now(timezone.utc)
    token_hash = hashlib.sha256(token.encode("utf-8")).digest()
    record = db.execute(
        select(UserSession)
        .where(UserSession.token_hash == token_hash)
        .with_for_update()
    ).scalar_one_or_none()
    if record is None:
        return None
    idle_cutoff = now - timedelta(minutes=settings.session_idle_minutes)
    if record.expires_at <= now or record.last_seen_at <= idle_cutoff:
        db.delete(record)
        db.commit()
        return None
    user = db.get(User, record.user_id)
    if user is None:
        db.delete(record)
        db.commit()
        return None
    if update_last_seen:
        record.last_seen_at = now
        db.commit()
    return AuthContext(user=user, session=record, token_hash=token_hash)


def current_auth(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> AuthContext:
    """Udostępnia uwierzytelniony kontekst i buforuje go w obrębie żądania."""
    cached = getattr(request.state, "auth_context", None)
    if cached is not None:
        return cached
    context = authenticate_token(db, request.cookies.get(SESSION_COOKIE))
    if context is None:
        response.delete_cookie(
            SESSION_COOKIE,
            path="/",
            secure=get_settings().cookie_secure,
            httponly=True,
            samesite="lax",
        )
        raise HTTPException(status_code=401, detail="Authentication required")
    request.state.auth_context = context
    return context


def clear_session_cookies(response: Response) -> None:
    """Usuwa ciasteczka sesyjne z atrybutami zgodnymi z ich ustawieniem."""
    settings = get_settings()
    response.delete_cookie(
        SESSION_COOKIE,
        path="/",
        secure=settings.cookie_secure,
        httponly=True,
        samesite="lax",
    )
    response.delete_cookie(
        PRE_CSRF_COOKIE,
        path="/",
        secure=settings.cookie_secure,
        httponly=False,
        samesite="lax",
    )


def set_session_cookie(response: Response, token: str) -> None:
    """Ustawia bezpieczne ciasteczko sesji i usuwa token przedlogowania."""
    settings = get_settings()
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=settings.session_max_hours * 60 * 60,
        path="/",
        secure=settings.cookie_secure,
        httponly=True,
        samesite="lax",
    )
    response.delete_cookie(
        PRE_CSRF_COOKIE,
        path="/",
        secure=settings.cookie_secure,
        httponly=False,
        samesite="lax",
    )


async def _supplied_csrf_token(request: Request) -> str | None:
    """Odczytuje token CSRF z nagłówka albo obsługiwanego formularza."""
    token = request.headers.get("x-csrf-token")
    if token:
        return token
    content_type = request.headers.get("content-type", "").casefold()
    if "application/x-www-form-urlencoded" in content_type or "multipart/form-data" in content_type:
        await request.body()
        form = await request.form()
        value = form.get("csrf_token")
        return value if isinstance(value, str) else None
    return None


async def csrf_middleware(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    """Wymusza CSRF dla mutacji i dodaje logi odmowy oraz nagłówki ochronne."""
    response: Response | None = None
    try:
        if request.method in UNSAFE_METHODS:
            supplied = await _supplied_csrf_token(request)
            if not supplied:
                response = JSONResponse(
                    {"detail": "CSRF token missing or invalid"}, status_code=403
                )
            elif request.url.path in PREAUTH_CSRF_PATHS:
                expected = request.cookies.get(PRE_CSRF_COOKIE)
                if not expected or not hmac.compare_digest(expected, supplied):
                    response = JSONResponse(
                        {"detail": "CSRF token missing or invalid"}, status_code=403
                    )
            else:
                with get_sessionmaker()() as db:
                    context = authenticate_token(
                        db, request.cookies.get(SESSION_COOKIE)
                    )
                    if context is None:
                        response = JSONResponse(
                            {"detail": "Authentication required"}, status_code=401
                        )
                        response.delete_cookie(
                            SESSION_COOKIE,
                            path="/",
                            secure=get_settings().cookie_secure,
                            httponly=True,
                            samesite="lax",
                        )
                    elif not hmac.compare_digest(
                        context.session.csrf_token, supplied
                    ):
                        response = JSONResponse(
                            {"detail": "CSRF token missing or invalid"}, status_code=403
                        )
                    else:
                        request.state.auth_context = context
        if response is None:
            response = await call_next(request)
    except Exception as exc:
        security_logger().error(
            "request_failed",
            extra={
                "security_event": "internal_error",
                "client_ip": get_client_ip(request),
                "method": request.method,
                "path": request.url.path,
                "status_code": 500,
                "error_type": type(exc).__name__,
            },
        )
        response = JSONResponse(
            {"detail": "Internal server error"}, status_code=500
        )
    if response.status_code in {401, 403}:
        auth_context = getattr(request.state, "auth_context", None)
        if auth_context is None:
            session_token = request.cookies.get(SESSION_COOKIE)
            if session_token:
                with get_sessionmaker()() as db:
                    auth_context = authenticate_token(
                        db, session_token, update_last_seen=False
                    )
        security_logger().warning(
            "request_denied",
            extra={
                "security_event": (
                    "http_unauthorized"
                    if response.status_code == 401
                    else "http_forbidden"
                ),
                "user_id": auth_context.user.id if auth_context else None,
                "client_ip": get_client_ip(request),
                "method": request.method,
                "path": request.url.path,
                "status_code": response.status_code,
            },
        )
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault(
        "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
    )
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'",
    )
    if get_settings().is_production:
        response.headers.setdefault(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
        )
    response.headers.setdefault("Cache-Control", "no-store")
    return response

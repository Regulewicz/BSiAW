import asyncio
import hmac
from urllib.parse import urlsplit

from fastapi import WebSocket

from app.config import get_settings
from app.db import get_sessionmaker
from app.security import (
    SESSION_COOKIE,
    AuthContext,
    authenticate_token,
)


def _origin_allowed(websocket: WebSocket, origin: str, settings) -> bool:
    """Akceptuje allowlistę lub dokładny same-origin, zachowując schemat proxy."""
    if origin in settings.websocket_origins:
        return True
    parsed = urlsplit(origin)
    host = websocket.headers.get("host", "")
    forwarded_proto = websocket.headers.get("x-forwarded-proto", "").split(",", 1)[0].strip()
    scheme = forwarded_proto or websocket.url.scheme
    if scheme == "ws":
        scheme = "http"
    elif scheme == "wss":
        scheme = "https"
    return bool(parsed.scheme in {"http", "https"} and parsed.scheme == scheme and parsed.netloc == host)


def _load_auth_context(
    token: str | None,
    update_last_seen: bool = True,
) -> AuthContext | None:
    """Weryfikuje ciasteczko w osobnej sesji bazy poza pętlą zdarzeń."""
    with get_sessionmaker()() as db:
        return authenticate_token(db, token, update_last_seen=update_last_seen)


async def open_authenticated_websocket(websocket: WebSocket) -> AuthContext | None:
    """Odrzuca WS bez sesji/originu albo z tokenem przekazanym w query stringu."""
    await websocket.accept()
    settings = get_settings()
    origin = websocket.headers.get("origin")
    has_query_token = any(
        name.casefold() == "token" for name in websocket.query_params.keys()
    )
    if (
        not origin
        or not _origin_allowed(websocket, origin, settings)
        or has_query_token
    ):
        await websocket.close(code=1008)
        return None
    context = await asyncio.to_thread(
        _load_auth_context,
        websocket.cookies.get(SESSION_COOKIE),
    )
    if context is None:
        await websocket.close(code=1008)
        return None
    return context


async def revalidate_websocket(
    websocket: WebSocket,
    context: AuthContext,
    *,
    user_activity: bool = False,
) -> AuthContext | None:
    """Ponownie sprawdza ważność i tożsamość sesji utrzymywanego gniazda."""
    token = websocket.cookies.get(SESSION_COOKIE)
    refreshed = await asyncio.to_thread(
        _load_auth_context, token, user_activity
    )
    if (
        refreshed is None
        or refreshed.user.id != context.user.id
        or refreshed.token_hash != context.token_hash
    ):
        await websocket.close(code=1008)
        return None
    return refreshed


def valid_websocket_csrf(context: AuthContext, token: str | None) -> bool:
    """Porównuje token CSRF w stałym czasie przed mutacją przez WebSocket."""
    return bool(
        token
        and hmac.compare_digest(context.session.csrf_token, token)
    )

import hashlib
import logging
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.api_models import (
    CsrfResponse,
    EmailChangeResponse,
    MeResponse,
    PasswordChangeResponse,
    SessionResponse,
    StatusResponse,
)
from app.db import get_db
from app.models import LoginFailure, User, UserSession
from app.profile_data import me_payload
from app.popular_passwords import is_popular_password
from app.schemas import (
    LoginInput,
    EmailChangeInput,
    PasswordChangeInput,
    RegisterInput,
    parse_request_model,
)
from app.security import (
    PRE_CSRF_COOKIE,
    SESSION_COOKIE,
    AuthContext,
    authenticate_token,
    clear_session_cookies,
    current_auth,
    get_client_ip,
    new_session_values,
    set_session_cookie,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])
csrf_router = APIRouter(tags=["auth"])
password_hasher = PasswordHash((Argon2Hasher(),))
dummy_password_hash = password_hasher.hash("not-a-real-user-password")
logger = logging.getLogger("security")


def _session_response(
    response: Response,
    db: Session,
    user: User,
) -> dict[str, object]:
    """Zapisuje nową sesję, a surowy token przekazuje wyłącznie w ciasteczku."""
    token, session_record = new_session_values(user.id)
    db.add(session_record)
    db.commit()
    set_session_cookie(response, token)
    return {
        "user": {
            "id": user.id,
            "username": user.username,
            "balance": user.balance,
        },
        "csrf_token": session_record.csrf_token,
    }


def _popular_password(request: Request, password: str) -> bool:
    """Porównuje hasło z listą wczytaną podczas startu aplikacji."""
    passwords: frozenset[str] = request.app.state.popular_passwords
    return is_popular_password(password, passwords)


def _lock_key(namespace: str, value: str) -> int:
    """Tworzy stabilny klucz blokady bez ujawniania tekstowej wartości."""
    digest = hashlib.blake2b(
        f"{namespace}:{value}".encode("utf-8"), digest_size=8
    ).digest()
    return int.from_bytes(digest, byteorder="big", signed=True)


def _lock_login_limits(db: Session, username_key: str, client_ip: str) -> None:
    """Blokuje równolegle limity konta i IP w stałej kolejności."""
    lock_ids = sorted(
        {
            _lock_key("login-name", username_key),
            _lock_key("login-ip", client_ip),
        }
    )
    for lock_id in lock_ids:
        db.execute(select(func.pg_advisory_xact_lock(lock_id)))


@csrf_router.get("/csrf", response_model=CsrfResponse)
def csrf_token(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Wydaje token związany z sesją albo tymczasowy token przed logowaniem."""
    existing = authenticate_token(db, request.cookies.get(SESSION_COOKIE))
    if existing is not None:
        settings = get_settings()
        response.set_cookie(
            PRE_CSRF_COOKIE,
            existing.session.csrf_token,
            path="/",
            secure=settings.cookie_secure,
            httponly=False,
            samesite="lax",
            max_age=10 * 60,
        )
        return {"csrf_token": existing.session.csrf_token}
    if request.cookies.get(SESSION_COOKIE):
        response.delete_cookie(
            SESSION_COOKIE,
            path="/",
            secure=get_settings().cookie_secure,
            httponly=True,
            samesite="lax",
        )
    token = secrets.token_urlsafe(32)
    settings = get_settings()
    response.set_cookie(
        PRE_CSRF_COOKIE,
        token,
        path="/",
        secure=settings.cookie_secure,
        httponly=False,
        samesite="lax",
        max_age=10 * 60,
    )
    return {"csrf_token": token}


@router.post("/register", response_model=SessionResponse)
async def register(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Waliduje i tworzy konto, po czym rozpoczyna dla niego sesję."""
    payload = await parse_request_model(request, RegisterInput)
    if _popular_password(request, payload.password):
        raise HTTPException(status_code=422, detail="Choose a less common password")
    username = payload.username
    email = str(payload.email).casefold()
    existing = db.scalar(
        select(User.id).where(
            (func.lower(User.username) == username.casefold())
            | (func.lower(User.email) == email)
        )
    )
    if existing is not None:
        raise HTTPException(status_code=409, detail="Username or email is already registered")
    user = User(
        username=username,
        email=email,
        password_hash=password_hasher.hash(payload.password),
        last_bonus_on=datetime.now(timezone.utc).date(),
    )
    db.add(user)
    try:
        db.flush()
        result = _session_response(response, db, user)
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409, detail="Username or email is already registered"
        ) from exc
    logger.info(
        "account_registered",
        extra={
            "security_event": "account_registered",
            "user_id": user.id,
            "client_ip": get_client_ip(request),
        },
    )
    return result


@router.post("/login", response_model=SessionResponse)
async def login(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Loguje użytkownika po sprawdzeniu niezależnych limitów konta i adresu IP."""
    payload = await parse_request_model(request, LoginInput)
    username_key = payload.username.casefold()
    client_ip = get_client_ip(request)
    settings = get_settings()
    cutoff = datetime.now(timezone.utc) - timedelta(
        minutes=settings.login_failure_window_minutes
    )
    _lock_login_limits(db, username_key, client_ip)
    account_failures = db.scalar(
        select(func.count(LoginFailure.id)).where(
            LoginFailure.username_key == username_key,
            LoginFailure.attempted_at >= cutoff,
        )
    )
    ip_failures = db.scalar(
        select(func.count(LoginFailure.id)).where(
            LoginFailure.ip == client_ip,
            LoginFailure.attempted_at >= cutoff,
        )
    )
    if max(account_failures or 0, ip_failures or 0) >= settings.login_failure_limit:
        user_id = db.scalar(
            select(User.id).where(func.lower(User.username) == username_key)
        )
        db.commit()
        logger.warning(
            "login_throttled",
            extra={
                "security_event": "login_throttled",
                "user_id": user_id,
                "client_ip": client_ip,
            },
        )
        raise HTTPException(status_code=429, detail="Too many login attempts")

    user = db.scalar(
        select(User).where(func.lower(User.username) == username_key)
    )
    encoded = user.password_hash if user else dummy_password_hash
    valid_password = password_hasher.verify(payload.password, encoded)
    if user is None or not valid_password:
        db.add(
            LoginFailure(
                username_key=username_key,
                ip=client_ip,
                attempted_at=datetime.now(timezone.utc),
            )
        )
        db.commit()
        logger.warning(
            "login_failed",
            extra={
                "security_event": "login_failure",
                "user_id": user.id if user else None,
                "client_ip": client_ip,
            },
        )
        raise HTTPException(status_code=401, detail="Invalid username or password")
    result = _session_response(response, db, user)
    logger.info(
        "login_succeeded",
        extra={
            "security_event": "login_success",
            "user_id": user.id,
            "client_ip": client_ip,
        },
    )
    return result


@router.post("/logout", response_model=StatusResponse)
def logout(
    response: Response,
    auth: AuthContext = Depends(current_auth),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Unieważnia bieżącą sesję w bazie i usuwa jej ciasteczka."""
    record = db.get(UserSession, auth.token_hash)
    if record is not None:
        db.delete(record)
        db.commit()
    clear_session_cookies(response)
    return {"status": "ok"}


@router.post("/password", response_model=PasswordChangeResponse)
async def change_password(
    request: Request,
    auth: AuthContext = Depends(current_auth),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Zmienia hasło i unieważnia wszystkie pozostałe sesje użytkownika."""
    payload = await parse_request_model(request, PasswordChangeInput)
    user = db.get(User, auth.user.id)
    if user is None or not password_hasher.verify(
        payload.current_password, user.password_hash
    ):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    if _popular_password(request, payload.new_password):
        raise HTTPException(status_code=422, detail="Choose a less common password")
    user.password_hash = password_hasher.hash(payload.new_password)
    db.execute(
        delete(UserSession).where(
            UserSession.user_id == user.id,
            UserSession.token_hash != auth.token_hash,
        )
    )
    db.commit()
    logger.info(
        "password_changed",
        extra={
            "security_event": "password_changed",
            "user_id": user.id,
            "client_ip": get_client_ip(request),
        },
    )
    return {"status": "ok", "csrf_token": auth.session.csrf_token}


@router.post("/email", response_model=EmailChangeResponse)
async def change_email(
    request: Request,
    auth: AuthContext = Depends(current_auth),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Weryfikuje hasło przed unikalnością, by nie ujawniać zajętych adresów."""
    payload = await parse_request_model(request, EmailChangeInput)
    user = db.get(User, auth.user.id)
    if user is None or not password_hasher.verify(
        payload.current_password, user.password_hash
    ):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    email = str(payload.email).casefold()
    existing = db.scalar(
        select(User.id).where(
            func.lower(User.email) == email,
            User.id != auth.user.id,
        )
    )
    if existing is not None:
        raise HTTPException(status_code=409, detail="Email address is unavailable")
    user.email = email
    db.execute(
        delete(UserSession).where(
            UserSession.user_id == user.id,
            UserSession.token_hash != auth.token_hash,
        )
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409, detail="Email address is unavailable"
        ) from exc
    logger.info(
        "email_changed",
        extra={
            "security_event": "email_changed",
            "user_id": user.id,
            "client_ip": get_client_ip(request),
        },
    )
    return {
        "status": "ok",
        "email": user.email,
        "csrf_token": auth.session.csrf_token,
    }


@router.get("/me", response_model=MeResponse)
def get_me(
    response: Response,
    auth: AuthContext = Depends(current_auth),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Zwraca prywatny profil bez cache'owania odpowiedzi."""
    response.headers["Cache-Control"] = "no-store"
    return me_payload(db, auth.user, auth.session)

import hashlib
import asyncio
import io
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import WebSocketDisconnect
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.auth import password_hasher
from app.config import get_settings, Settings
from app.db import get_sessionmaker
from app.game import ensure_round
from app.game_config import bet_wins, encode_selection, gross_payout
from app.game_config import BET_GROSS_MULTIPLIERS
from app.connections import ConnectionHub
from app.logging_config import SecurityJSONFormatter
from app.main import app, create_app
from app.popular_passwords import is_popular_password, load_popular_passwords
from app.models import (
    Bet,
    LoginFailure,
    Message,
    Round,
    Strategy,
    User,
    UserSession,
)
from app.security import SESSION_COOKIE
from app.security import get_client_ip
from app.websocket_security import _origin_allowed
from app.game import _current_round_state, _publish_game_state, _round_event_state
from starlette.requests import Request

PASSWORD = "B3tter-Secure-Choice!"
ALLOWED_ORIGIN = "http://localhost:8000"


@pytest.fixture
def security_log_output():
    """Captures serialized security events independently of pytest stdout capture."""
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(SecurityJSONFormatter())
    logger = logging.getLogger("security")
    logger.addHandler(handler)
    try:
        yield stream
    finally:
        logger.removeHandler(handler)
        handler.close()


def csrf(client: TestClient) -> str:
    """Pobiera token wymagany do żądań zmieniających stan."""
    return client.get("/csrf").json()["csrf_token"]


def register(
    client: TestClient,
    username: str = "alice",
    password: str = PASSWORD,
) -> dict:
    """Rejestruje konto testowe i zwraca dane sesji wraz z CSRF."""
    token = csrf(client)
    response = client.post(
        "/api/auth/register",
        headers={"X-CSRF-Token": token},
        json={
            "username": username,
            "email": f"{username}@example.com",
            "password": password,
        },
    )
    assert response.status_code == 200
    return response.json()


def login(
    client: TestClient,
    username: str,
    password: str = PASSWORD,
):
    """Loguje wskazanego użytkownika z aktualnym tokenem przedlogowania."""
    return client.post(
        "/api/auth/login",
        headers={"X-CSRF-Token": csrf(client)},
        json={"username": username, "password": password},
    )


def add_round(*, betting_ends_at: datetime | None = None) -> int:
    """Zapisuje aktywną rundę testową z zadanym terminem zamknięcia."""
    now = datetime.now(timezone.utc)
    with get_sessionmaker()() as db:
        record = Round(
            status="betting",
            betting_ends_at=betting_ends_at or now + timedelta(seconds=30),
        )
        db.add(record)
        db.commit()
        return record.id


def user_balance(username: str) -> int:
    """Odczytuje saldo użytkownika bezpośrednio z testowej bazy."""
    with get_sessionmaker()() as db:
        return db.scalar(select(User.balance).where(User.username == username))


def copy_cookies(source: TestClient, target: TestClient) -> None:
    """Udostępnia drugiemu klientowi tę samą sesję do prób współbieżności."""
    for name, value in source.cookies.items():
        target.cookies.set(name, value)


def test_post_without_csrf_is_forbidden(client):
    """Weryfikuje, że mutacja bez tokena CSRF zostaje odrzucona."""
    register(client)
    response = client.post("/api/bonus")
    assert response.status_code == 403


def test_registration_rejects_popular_password_and_stores_argon2id(client):
    """Sprawdza bloklistę haseł i zapis wyłącznie skrótu Argon2id."""
    token = csrf(client)
    rejected = client.post(
        "/api/auth/register",
        headers={"X-CSRF-Token": token},
        json={
            "username": "common",
            "email": "common@example.com",
            "password": "password123",
        },
    )
    assert rejected.status_code == 422

    created = register(client, "argonuser")
    assert created["user"]["balance"] == 500
    with get_sessionmaker()() as db:
        password_hash = db.scalar(
            select(User.password_hash).where(User.username == "argonuser")
        )
    assert password_hash.startswith("$argon2id$")
    assert password_hasher.verify(PASSWORD, password_hash)


def test_image_contains_popular_password_list():
    """Sprawdza listę haseł dołączoną do obrazu, a nie plik testowy z conftest."""
    path = "/run/config/popular-passwords.txt"
    passwords = load_popular_passwords(Settings(popular_passwords_path=path))
    assert len(passwords) == 10_000
    assert is_popular_password("Password123", passwords)
    assert not is_popular_password(PASSWORD, passwords)
    assert all(len(password) >= 8 for password in passwords)


def test_login_is_generic_and_throttles_sixth_failure(client):
    """Potwierdza ogólny błąd logowania i limit pięciu nieudanych prób."""
    register(client, "throttle")
    token = csrf(client)
    for _ in range(5):
        response = client.post(
            "/api/auth/login",
            headers={"X-CSRF-Token": token},
            json={"username": "throttle", "password": "wrong-password"},
        )
        assert response.status_code == 401
        assert response.json()["detail"] == "Invalid username or password"
    response = client.post(
        "/api/auth/login",
        headers={"X-CSRF-Token": token},
        json={"username": "throttle", "password": PASSWORD},
    )
    assert response.status_code == 429
    with get_sessionmaker()() as db:
        assert db.scalar(select(func.count(LoginFailure.id))) == 5


def test_login_failures_are_generic_for_unknown_accounts(client):
    """Sprawdza, że nieistniejące konto nie ujawnia się w komunikacie."""
    token = csrf(client)
    response = client.post(
        "/api/auth/login",
        headers={"X-CSRF-Token": token},
        json={"username": "missing", "password": "wrong-password"},
    )
    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid username or password"


def test_login_security_logs_include_user_id_or_null(client, security_log_output):
    """Loguje ID rozpoznanego konta, a przy nieznanym koncie jawne null."""
    created = register(client, "loginloguser")
    security_log_output.seek(0)
    security_log_output.truncate(0)

    for _ in range(5):
        response = login(client, "loginloguser", "wrong-password")
        assert response.status_code == 401
    throttled = login(client, "loginloguser")
    assert throttled.status_code == 429
    with TestClient(app, client=("192.0.2.11", 1234)) as unknown_client:
        unknown = login(unknown_client, "missingloguser", "wrong-password")
    assert unknown.status_code == 401

    output = security_log_output.getvalue()
    events = [json.loads(line) for line in output.splitlines()]
    failures = [event for event in events if event["event"] == "login_failure"]
    throttles = [event for event in events if event["event"] == "login_throttled"]
    assert len(failures) == 6
    assert [event["user_id"] for event in failures[:5]] == [
        created["user"]["id"]
    ] * 5
    assert failures[5]["user_id"] is None
    assert throttles[0]["user_id"] == created["user"]["id"]
    assert "wrong-password" not in output
    assert "loginloguser" not in output
    assert "missingloguser" not in output


def test_http_denial_logs_include_user_id_or_null(client, security_log_output):
    """Dołącza ID do autoryzowanych odmów, null do anonimowych."""
    created = register(client, "deniedloguser")
    round_id = add_round()
    with get_sessionmaker()() as db:
        message = Message(
            user_id=None,
            round_id=round_id,
            body="system message",
        )
        db.add(message)
        db.commit()
        message_id = message.id
    security_log_output.seek(0)
    security_log_output.truncate(0)

    missing_csrf = client.post("/api/auth/logout")
    assert missing_csrf.status_code == 403
    denied = client.patch(
        f"/api/chat/messages/{message_id}",
        headers={"X-CSRF-Token": created["csrf_token"]},
        json={"body": "changed"},
    )
    assert denied.status_code == 403
    with TestClient(app) as anonymous:
        unauthorized = anonymous.get("/api/me")
    assert unauthorized.status_code == 401

    events = [
        json.loads(line)
        for line in security_log_output.getvalue().splitlines()
    ]
    forbidden_events = [
        event for event in events if event["event"] == "http_forbidden"
    ]
    unauthorized_event = next(
        event for event in events if event["event"] == "http_unauthorized"
    )
    assert [event["user_id"] for event in forbidden_events] == [
        created["user"]["id"],
        created["user"]["id"],
    ]
    assert unauthorized_event["user_id"] is None


def test_login_rate_limits_account_and_ip_independently(client):
    """Weryfikuje niezależne limity prób dla konta oraz adresu IP."""
    register(client, "ipaccount")
    with TestClient(app, client=("192.0.2.10", 1234)) as account_attempts:
        token = csrf(account_attempts)
        for _ in range(5):
            response = account_attempts.post(
                "/api/auth/login",
                headers={"X-CSRF-Token": token},
                json={"username": "ipaccount", "password": "wrong"},
            )
            assert response.status_code == 401
    with TestClient(app, client=("192.0.2.11", 1234)) as another_ip:
        assert login(another_ip, "ipaccount").status_code == 429

    register(client, "validipuser")
    with TestClient(app, client=("198.51.100.10", 1234)) as ip_attempts:
        token = csrf(ip_attempts)
        for index in range(5):
            response = ip_attempts.post(
                "/api/auth/login",
                headers={"X-CSRF-Token": token},
                json={"username": f"missing{index}", "password": "wrong"},
            )
            assert response.status_code == 401
        response = ip_attempts.post(
            "/api/auth/login",
            headers={"X-CSRF-Token": token},
            json={"username": "validipuser", "password": PASSWORD},
        )
        assert response.status_code == 429


def test_secure_session_cookie_hashes_token_and_redacts_secrets(
    client, security_log_output
):
    """Sprawdza atrybuty cookie, skrót tokena w bazie i brak sekretów w logach."""
    settings = get_settings()
    previous_secure = settings.cookie_secure
    settings.cookie_secure = True
    try:
        with TestClient(app, base_url="https://testserver") as secure_client:
            csrf_token = csrf(secure_client)
            response = secure_client.post(
                "/api/auth/register",
                headers={"X-CSRF-Token": csrf_token},
                json={
                    "username": "securecookie",
                    "email": "securecookie@example.com",
                    "password": PASSWORD,
                },
            )
            assert response.status_code == 200
            cookie_header = response.headers["set-cookie"]
            assert "HttpOnly" in cookie_header
            assert "SameSite=lax" in cookie_header
            assert "Secure" in cookie_header
            raw_token = secure_client.cookies.get(SESSION_COOKIE)
            assert raw_token
            with get_sessionmaker()() as db:
                token_hash = db.scalar(
                    select(UserSession.token_hash).where(
                        UserSession.user_id
                        == select(User.id)
                        .where(User.username == "securecookie")
                        .scalar_subquery()
                    )
                )
            assert token_hash == hashlib.sha256(raw_token.encode()).digest()
            assert token_hash != raw_token.encode()
        output = security_log_output.getvalue()
        assert PASSWORD not in output
        assert raw_token not in output
    finally:
        settings.cookie_secure = previous_secure


def test_forwarded_for_requires_a_trusted_proxy():
    """Akceptuje X-Forwarded-For wyłącznie od jawnie zaufanego proxy."""
    def request(peer: str) -> Request:
        """Buduje żądanie ASGI z kontrolowanym adresem peer i nagłówkiem proxy."""
        return Request(
            {
                "type": "http",
                "asgi": {"version": "3.0", "spec_version": "2.3"},
                "http_version": "1.1",
                "method": "GET",
                "scheme": "http",
                "path": "/",
                "raw_path": b"/",
                "query_string": b"",
                "headers": [(b"x-forwarded-for", b"203.0.113.42, 198.51.100.5")],
                "client": (peer, 1234),
                "server": ("example.test", 80),
            }
        )

    settings = Settings(
        database_url=get_settings().database_url,
        forwarded_allow_ips="10.0.0.0/8",
    )
    assert get_client_ip(request("10.2.3.4"), settings) == "203.0.113.42"
    assert get_client_ip(request("192.0.2.2"), settings) == "192.0.2.2"


def test_password_change_failure_success_and_revokes_other_sessions(client):
    """Weryfikuje hasło bieżące, zmianę hasła i unieważnienie innych sesji."""
    session = register(client, "passworduser")
    with TestClient(app) as second_client:
        assert login(second_client, "passworduser").status_code == 200
        failed = client.post(
            "/api/auth/password",
            headers={"X-CSRF-Token": session["csrf_token"]},
            json={
                "current_password": "wrong-password",
                "new_password": "New-Strong-Password-7",
            },
        )
        assert failed.status_code == 400
        changed = client.post(
            "/api/auth/password",
            headers={"X-CSRF-Token": session["csrf_token"]},
            json={
                "current_password": PASSWORD,
                "new_password": "New-Strong-Password-7",
            },
        )
        assert changed.status_code == 200
        assert second_client.get("/api/auth/me").status_code == 401
        assert client.get("/api/auth/me").status_code == 200


def test_logout_revokes_session(client):
    """Potwierdza, że wylogowanie unieważnia token sesyjny."""
    session = register(client)
    response = client.post(
        "/api/auth/logout",
        headers={"X-CSRF-Token": session["csrf_token"]},
    )
    assert response.status_code == 200
    assert client.get("/api/auth/me").status_code == 401


@pytest.mark.parametrize("expiry_field", ["last_seen_at", "expires_at"])
def test_idle_and_absolute_session_expiry_return_401(client, expiry_field):
    """Sprawdza wygaśnięcie sesji z powodu bezczynności i limitu bezwzględnego."""
    register(client, "expireuser")
    raw_token = client.cookies.get(SESSION_COOKIE)
    token_hash = hashlib.sha256(raw_token.encode()).digest()
    with get_sessionmaker()() as db:
        record = db.get(UserSession, token_hash)
        if expiry_field == "last_seen_at":
            record.last_seen_at = datetime.now(timezone.utc) - timedelta(minutes=31)
        else:
            now = datetime.now(timezone.utc)
            record.created_at = now - timedelta(hours=13)
            record.expires_at = now - timedelta(seconds=1)
        db.commit()
    assert client.get("/api/auth/me").status_code == 401


def test_http_form_csrf_token_is_accepted(client):
    """Potwierdza obsługę tokena CSRF przekazanego w formularzu."""
    token = csrf(client)
    response = client.post(
        "/api/auth/register",
        data={
            "csrf_token": token,
            "username": "formuser",
            "email": "formuser@example.com",
            "password": PASSWORD,
        },
    )
    assert response.status_code == 200


def test_bet_validation_overspend_and_own_history(client):
    """Odrzuca zakład ponad saldo i ogranicza historię do właściciela."""
    register(client, "bettor")
    add_round()
    headers = {"X-CSRF-Token": client.get("/csrf").json()["csrf_token"]}
    rejected = client.post(
        "/api/bets",
        headers=headers,
        json={"bet_type": "straight", "selection": 7, "amount": 501},
    )
    assert rejected.status_code == 400
    assert user_balance("bettor") == 500

    accepted = client.post(
        "/api/bets",
        headers=headers,
        json={"bet_type": "straight", "selection": 7, "amount": 100},
    )
    assert accepted.status_code == 200
    assert user_balance("bettor") == 400
    assert len(client.get("/api/bets/me").json()["bets"]) == 1
    assert client.get("/api/bets/me").json()["bets"][0]["selection"] == 7


def test_concurrent_bet_and_bonus_keep_balance_consistent(client):
    """Sprawdza atomowość salda przy równoległym zakładzie i bonusie."""
    session = register(client, "concurrent")
    add_round()
    with get_sessionmaker()() as db:
        user = db.scalar(select(User).where(User.username == "concurrent"))
        user.last_bonus_on = datetime.now(timezone.utc).date() - timedelta(days=1)
        db.commit()

    with TestClient(app) as second_client:
        copy_cookies(client, second_client)
        csrf_token = session["csrf_token"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            bet_future = pool.submit(
                client.post,
                "/api/bets",
                headers={"X-CSRF-Token": csrf_token},
                json={"bet_type": "straight", "selection": 4, "amount": 400},
            )
            bonus_future = pool.submit(
                second_client.post,
                "/api/bonus",
                headers={"X-CSRF-Token": csrf_token},
            )
            bet_response = bet_future.result()
            bonus_response = bonus_future.result()
    assert bet_response.status_code == 200
    assert bonus_response.status_code == 200
    assert user_balance("concurrent") == 150


def test_concurrent_daily_bonus_is_paid_once(client):
    """Zapobiega podwójnej wypłacie dziennego bonusu przy równoległych żądaniach."""
    session = register(client, "bonususer")
    with get_sessionmaker()() as db:
        user = db.scalar(select(User).where(User.username == "bonususer"))
        user.last_bonus_on -= timedelta(days=1)
        db.commit()
    with TestClient(app) as second_client:
        copy_cookies(client, second_client)
        headers = {"X-CSRF-Token": session["csrf_token"]}
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(
                pool.map(
                    lambda test_client: test_client.post(
                        "/api/bonus", headers=headers
                    ),
                    (client, second_client),
                )
            )
    assert sorted(response.status_code for response in responses) == [200, 409]
    assert user_balance("bonususer") == 550


def test_two_concurrent_bets_cannot_overspend(client):
    """Weryfikuje blokadę salda, gdy dwa zakłady konkurują o te same środki."""
    session = register(client, "twobets")
    add_round()
    with TestClient(app) as second_client:
        copy_cookies(client, second_client)
        headers = {"X-CSRF-Token": session["csrf_token"]}
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(
                pool.map(
                    lambda test_client: test_client.post(
                        "/api/bets",
                        headers=headers,
                        json={
                            "bet_type": "straight",
                            "selection": 7,
                            "amount": 400,
                        },
                    ),
                    (client, second_client),
                )
            )
    assert sorted(response.status_code for response in responses) == [200, 400]
    assert user_balance("twobets") == 100


def test_cross_user_bet_history_is_private(client):
    """Potwierdza, że historia zakładów nie jest widoczna innemu użytkownikowi."""
    register(client, "first")
    add_round()
    client.post(
        "/api/bets",
        headers={"X-CSRF-Token": client.get("/csrf").json()["csrf_token"]},
        json={"bet_type": "straight", "selection": 0, "amount": 50},
    )
    with TestClient(app) as other:
        register(other, "second")
        assert other.get("/api/bets/me").json()["bets"] == []


def test_rankings_and_profiles_expose_only_approved_data(client):
    """Sprawdza rankingi, obliczenia statystyk i prywatność profili."""
    register(client, "profileuser")
    now = datetime.now(timezone.utc)
    with get_sessionmaker()() as db:
        user = db.scalar(select(User).where(User.username == "profileuser"))
        user.balance = 800
        settled = Round(
            status="settled",
            winning_number=7,
            created_at=now - timedelta(hours=1),
            betting_ends_at=now - timedelta(hours=1),
            settled_at=now - timedelta(hours=1),
        )
        db.add(settled)
        db.flush()
        db.add_all(
            [
                Bet(
                    round_id=settled.id,
                    user_id=user.id,
                    bet_type="straight",
                    selection=7,
                    amount=50,
                    payout=180,
                ),
                Bet(
                    round_id=settled.id,
                    user_id=user.id,
                    bet_type="straight",
                    selection=3,
                    amount=50,
                    payout=0,
                ),
            ]
        )
        older = Round(
            status="settled",
            winning_number=12,
            created_at=now - timedelta(days=2),
            betting_ends_at=now - timedelta(days=2),
            settled_at=now - timedelta(days=2),
        )
        db.add(older)
        db.flush()
        db.add(
            Bet(
                round_id=older.id,
                user_id=user.id,
                bet_type="straight",
                selection=12,
                amount=10,
                payout=60,
            )
        )
        db.commit()
    with TestClient(app) as tied_user:
        register(tied_user, "rankother")
        with get_sessionmaker()() as db:
            rankother = db.scalar(
                select(User).where(User.username == "rankother")
            )
            rankother.balance = 800
            db.commit()

    own = client.get("/api/me")
    assert own.status_code == 200
    assert own.headers["cache-control"] == "no-store"
    assert own.json()["email"] == "profileuser@example.com"
    assert own.json()["balance"] == 800
    assert own.json()["bonus"]["available"] is False
    assert own.json()["csrf_token"]
    assert own.json()["stats"] == {
        "bets_placed": 3,
        "largest_win": 130,
        "net_balance": 130,
    }
    assert client.get("/api/auth/me").json() == own.json()

    with TestClient(app) as anonymous:
        public = anonymous.get("/api/profile/profileuser")
    assert public.status_code == 200
    assert public.json() == {
        "username": "profileuser",
        "stats": own.json()["stats"],
    }
    assert "email" not in public.json()
    assert "balance" not in public.json()

    balance_ranking = client.get("/api/rankings/balance").json()["rankings"]
    assert balance_ranking == [
        {"rank": 1, "username": "profileuser", "balance": 800},
        {"rank": 2, "username": "rankother", "balance": 800},
    ]
    assert "email" not in client.get("/api/rankings/balance").text
    wins = client.get("/api/rankings/wins?period=day").json()
    assert wins == {
        "period": "day",
        "rankings": [
            {"rank": 1, "username": "profileuser", "net_winnings": 80}
        ],
    }
    weekly_wins = client.get("/api/rankings/wins?period=week").json()
    assert weekly_wins["rankings"][0]["net_winnings"] == 130
    assert client.get("/api/rankings/wins?period=month").status_code == 422
    assert client.get("/api/profile/not-a-user").status_code == 404


def test_email_change_checks_password_before_duplicate_and_revokes_other_sessions(
    client, security_log_output
):
    """Sprawdza kolejność weryfikacji, unikalność e-maila i odwołanie sesji."""
    session = register(client, "emailuser")
    with TestClient(app) as second_client:
        assert login(second_client, "emailuser").status_code == 200
        with TestClient(app) as email_owner:
            register(email_owner, "emailowner")
            headers = {"X-CSRF-Token": session["csrf_token"]}
            duplicate_wrong_password = client.post(
                "/api/auth/email",
                headers=headers,
                json={
                    "current_password": "wrong-password",
                    "email": "emailowner@example.com",
                },
            )
            assert duplicate_wrong_password.status_code == 400
            duplicate = client.post(
                "/api/auth/email",
                headers=headers,
                json={
                    "current_password": PASSWORD,
                    "email": "emailowner@example.com",
                },
            )
            assert duplicate.status_code == 409
            missing_csrf = client.post(
                "/api/auth/email",
                json={
                    "current_password": PASSWORD,
                    "email": "changed@example.com",
                },
            )
            assert missing_csrf.status_code == 403
            changed = client.post(
                "/api/auth/email",
                headers=headers,
                json={
                    "current_password": PASSWORD,
                    "email": "Changed@example.com",
                },
            )
            assert changed.status_code == 200
            assert changed.json()["email"] == "changed@example.com"
        assert client.get("/api/me").json()["email"] == "changed@example.com"
        assert second_client.get("/api/me").status_code == 401
    output = security_log_output.getvalue()
    assert PASSWORD not in output
    assert "Changed@example.com" not in output


def test_end_to_end_account_bonus_strategy_bet_chat_and_rankings(client, monkeypatch):
    """Przechodzi pełny przepływ konta, bonusu, strategii, gry i czatu."""
    session = register(client, "fullflow")
    headers = {"X-CSRF-Token": session["csrf_token"]}
    changed_email = client.post(
        "/api/auth/email",
        headers=headers,
        json={
            "current_password": PASSWORD,
            "email": "fullflow-new@example.com",
        },
    )
    assert changed_email.status_code == 200

    with get_sessionmaker()() as db:
        user = db.scalar(select(User).where(User.username == "fullflow"))
        user.last_bonus_on -= timedelta(days=1)
        db.commit()
    bonus = client.post("/api/bonus", headers=headers)
    assert bonus.json() == {"balance": 550, "bonus": 50}

    add_round()
    strategy = client.post(
        "/api/strategies",
        headers=headers,
        json={
            "name": "Red cover",
            "bets": [{"bet_type": "red", "selection": None, "amount": 50}],
        },
    )
    assert strategy.status_code == 200
    direct_bet = client.post(
        "/api/bets",
        headers=headers,
        json={"bet_type": "straight", "selection": 7, "amount": 25},
    )
    assert direct_bet.status_code == 200
    played = client.post(
        f"/api/strategies/{strategy.json()['id']}/play",
        headers=headers,
    )
    assert played.status_code == 200
    assert user_balance("fullflow") == 475

    with get_sessionmaker()() as db:
        active = db.scalar(select(Round).where(Round.status == "betting"))
        active.betting_ends_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    monkeypatch.setattr("app.game.secrets.randbelow", lambda limit: 7)
    settled, _ = ensure_round()
    assert settled["winning_number"] == 7
    assert user_balance("fullflow") == 1475

    chat_message = client.post(
        "/api/chat/messages",
        headers=headers,
        json={"body": "frontend flow"},
    ).json()
    assert client.patch(
        f"/api/chat/messages/{chat_message['id']}",
        headers=headers,
        json={"body": "frontend flow edited"},
    ).json()["body"] == "frontend flow edited (edytowano)"
    assert client.get("/api/chat/messages").status_code == 200
    deleted = client.delete(
        f"/api/chat/messages/{chat_message['id']}",
        headers=headers,
    )
    assert deleted.json()["body"] == "[deleted]"

    me = client.get("/api/me")
    assert me.json()["email"] == "fullflow-new@example.com"
    assert me.json()["balance"] == 1475
    assert me.json()["stats"] == {
        "bets_placed": 2,
        "largest_win": 875,
        "net_balance": 925,
    }
    ranking = client.get("/api/rankings/wins?period=day").json()["rankings"]
    assert ranking[0]["username"] == "fullflow"
    assert ranking[0]["net_winnings"] == 925


def test_actual_european_board_combinations_and_payouts():
    """Sprawdza legalne układy europejskiego stołu i mnożniki wypłat."""
    assert encode_selection("split", [1, 4]) == 1 * 37 + 4
    assert encode_selection("street", [1, 2, 3]) == 1
    assert encode_selection("corner", [1, 2, 4, 5]) == 12
    assert encode_selection("six_line", [1, 2, 3, 4, 5, 6]) == 1
    with pytest.raises(ValueError):
        encode_selection("split", [1, 5])
    with pytest.raises(ValueError):
        encode_selection("street", [1, 2, 4])
    with pytest.raises(ValueError):
        encode_selection("corner", [1, 2, 4, 6])
    with pytest.raises(ValueError):
        encode_selection("six_line", [1, 2, 3, 4, 5, 7])
    assert gross_payout("straight", 10, True) == 360
    assert gross_payout("split", 10, True) == 180
    assert bet_wins("red", None, 1)
    assert not bet_wins("red", None, 0)
    assert encode_selection("split", [0, 3]) is not None
    assert encode_selection("street", [34, 35, 36]) == 12
    assert encode_selection("corner", [31, 32, 34, 35]) == 22
    assert encode_selection("six_line", [31, 32, 33, 34, 35, 36]) == 11
    assert BET_GROSS_MULTIPLIERS == {
        "straight": 36,
        "split": 18,
        "street": 12,
        "corner": 9,
        "six_line": 6,
        "dozen": 3,
        "column": 3,
        "red": 2,
        "black": 2,
        "even": 2,
        "odd": 2,
        "low": 2,
        "high": 2,
    }
    for bet_type, multiplier in BET_GROSS_MULTIPLIERS.items():
        assert gross_payout(bet_type, 7, True) == 7 * multiplier
        assert gross_payout(bet_type, 7, False) == 0


def test_overdue_round_is_settled_once_and_persisted_result_is_not_rerolled(
    monkeypatch,
):
    """Potwierdza pojedyncze losowanie oraz trwałość wyniku zaległej rundy."""
    round_id = add_round(betting_ends_at=datetime.now(timezone.utc) - timedelta(seconds=1))
    draws = []

    def fixed_draw(limit):
        """Rejestruje zakres losowania i zwraca deterministyczny wynik testu."""
        draws.append(limit)
        return 17

    monkeypatch.setattr("app.game.secrets.randbelow", fixed_draw)
    first_state, _ = ensure_round()
    second_state, _ = ensure_round()
    assert first_state["id"] == second_state["id"] == round_id
    assert first_state["winning_number"] == second_state["winning_number"] == 17
    assert draws == [37]


def test_open_round_is_recovered_across_app_lifespans(popular_password_file):
    """Weryfikuje odzyskanie otwartej rundy po zatrzymaniu i starcie aplikacji."""
    round_id = add_round(
        betting_ends_at=datetime.now(timezone.utc) + timedelta(minutes=2)
    )
    settings = Settings(
        database_url=get_settings().database_url,
        environment="test",
        cookie_secure=False,
        popular_passwords_path=popular_password_file,
        game_loop_enabled=True,
    )
    for _ in range(2):
        with TestClient(create_app(settings)) as restarted_app:
            response = restarted_app.get("/api/round")
            assert response.status_code == 200
            assert response.json()["id"] == round_id
            assert response.json()["status"] == "betting"
        with get_sessionmaker()() as db:
            recovered = db.get(Round, round_id)
            assert recovered.status == "betting"
            assert recovered.winning_number is None


def test_settlement_credits_gross_payout_and_persists_system_win(client, monkeypatch):
    """Sprawdza wypłatę brutto i zapis systemowej wiadomości o wygranej."""
    session = register(client, "roulette_winner")
    round_id = add_round(
        betting_ends_at=datetime.now(timezone.utc) - timedelta(seconds=1)
    )
    with get_sessionmaker()() as db:
        user = db.scalar(select(User).where(User.username == "roulette_winner"))
        user.balance -= 25
        db.add(
            Bet(
                round_id=round_id,
                user_id=user.id,
                bet_type="straight",
                selection=17,
                amount=25,
            )
        )
        db.commit()
    monkeypatch.setattr("app.game.secrets.randbelow", lambda limit: 17)

    state, _ = ensure_round()

    assert state["winning_number"] == 17
    assert user_balance("roulette_winner") == 500 - 25 + 25 * 36
    with get_sessionmaker()() as db:
        bet = db.scalar(select(Bet).where(Bet.round_id == round_id))
        message = db.scalar(select(Message).where(Message.round_id == round_id))
        assert bet.payout == 25 * 36
        assert message.user_id is None
        assert message.body == "roulette_winner won 900 chips."


def test_settled_round_is_kept_visible_for_five_seconds():
    """Utrzymuje wynik rundy widoczny przez pozostałą część okresu prezentacji."""
    now = datetime.now(timezone.utc)
    with get_sessionmaker()() as db:
        record = Round(
            status="settled",
            winning_number=8,
            created_at=now - timedelta(seconds=10),
            betting_ends_at=now - timedelta(seconds=5),
            settled_at=now - timedelta(seconds=2),
        )
        db.add(record)
        db.commit()
        expected_id = record.id
    state, delay = ensure_round()
    assert state["id"] == expected_id
    assert 0 < delay <= 3


def test_chat_owner_permissions_soft_delete_and_edit_marker(client):
    """Weryfikuje edycję właściciela, marker oraz redakcję miękkiego usunięcia."""
    session = register(client, "chatter")
    headers = {"X-CSRF-Token": session["csrf_token"]}
    blank = client.post(
        "/api/messages",
        headers=headers,
        json={"body": "   "},
    )
    assert blank.status_code == 422
    created = client.post(
        "/api/messages",
        headers=headers,
        json={"body": "original private message"},
    )
    assert created.status_code == 200
    message_id = created.json()["id"]
    edited = client.patch(
        f"/api/messages/{message_id}",
        headers=headers,
        json={"body": "edited text"},
    )
    assert edited.json()["body"] == "edited text (edytowano)"
    deleted = client.delete(
        f"/api/messages/{message_id}",
        headers=headers,
    )
    assert deleted.json()["body"] == "[deleted]"
    assert "original private message" not in deleted.text
    assert "edited text" not in deleted.text
    assert "edited text" not in client.get("/api/messages").text

    with TestClient(app) as other:
        register(other, "otherchat")
        other_headers = {
            "X-CSRF-Token": other.get("/csrf").json()["csrf_token"]
        }
        assert other.patch(
            f"/api/messages/{message_id}",
            headers=other_headers,
            json={"body": "tamper"},
        ).status_code == 404


def test_system_messages_cannot_be_edited_or_deleted(client):
    """Blokuje modyfikację systemowych komunikatów wyniku."""
    session = register(client, "systemtest")
    now = datetime.now(timezone.utc)
    with get_sessionmaker()() as db:
        round_record = Round(
            status="settled",
            winning_number=18,
            created_at=now - timedelta(seconds=35),
            betting_ends_at=now - timedelta(seconds=5),
            settled_at=now - timedelta(seconds=5),
        )
        db.add(round_record)
        db.flush()
        message = Message(
            user_id=None,
            round_id=round_record.id,
            body="system result",
        )
        db.add(message)
        db.commit()
        message_id = message.id
    headers = {"X-CSRF-Token": session["csrf_token"]}
    assert client.patch(
        f"/api/messages/{message_id}",
        headers=headers,
        json={"body": "tamper"},
    ).status_code == 403
    assert client.delete(
        f"/api/messages/{message_id}",
        headers=headers,
    ).status_code == 403


def test_chat_websocket_requires_auth_origin_and_csrf(client):
    """Odrzuca WS bez sesji, z niedozwolonym originem lub niepoprawnym CSRF."""
    with client.websocket_connect(
        "/ws/chat", headers={"origin": ALLOWED_ORIGIN}
    ) as websocket:
        with pytest.raises(WebSocketDisconnect) as unauthorized:
            websocket.receive_text()
    assert unauthorized.value.code == 1008

    session = register(client, "wsuser")
    with client.websocket_connect(
        "/ws/chat", headers={"origin": "https://evil.example"}
    ) as websocket:
        with pytest.raises(WebSocketDisconnect) as bad_origin:
            websocket.receive_text()
    assert bad_origin.value.code == 1008

    with client.websocket_connect(
        "/ws/chat?token=forbidden", headers={"origin": ALLOWED_ORIGIN}
    ) as websocket:
        with pytest.raises(WebSocketDisconnect) as token_query:
            websocket.receive_text()
    assert token_query.value.code == 1008

    with client.websocket_connect(
        "/ws/chat", headers={"origin": ALLOWED_ORIGIN}
    ) as websocket:
        assert websocket.receive_json()["type"] == "history"
        websocket.send_json(
            {
                "action": "create",
                "body": "blocked message",
                "csrf_token": "invalid",
            }
        )
        with pytest.raises(WebSocketDisconnect) as invalid_csrf:
            websocket.receive_json()
    assert invalid_csrf.value.code == 1008

    with client.websocket_connect(
        "/ws/chat", headers={"origin": ALLOWED_ORIGIN}
    ) as websocket:
        assert websocket.receive_json()["type"] == "history"
        websocket.send_json(
            {
                "action": "create",
                "body": "   ",
                "csrf_token": session["csrf_token"],
            }
        )
        assert websocket.receive_json()["type"] == "error"
        websocket.send_json(
            {
                "action": "create",
                "body": "socket message",
                "csrf_token": session["csrf_token"],
            }
        )
        event = websocket.receive_json()
        assert event["type"] == "chat.created"
        assert event["message"]["body"] == "socket message"

    with client.websocket_connect(
        "/ws/chat", headers={"origin": "http://localhost:5173"}
    ) as websocket:
        assert websocket.receive_json()["type"] == "history"


@pytest.mark.parametrize("endpoint", ["/ws/game", "/ws/chat"])
def test_websocket_revalidates_expired_session(client, endpoint):
    """Zamyka utrzymywane połączenie WebSocket po wygaśnięciu sesji."""
    register(client, "ws_expiry")
    token_hash = hashlib.sha256(
        client.cookies.get(SESSION_COOKIE).encode()
    ).digest()
    with client.websocket_connect(
        endpoint, headers={"origin": ALLOWED_ORIGIN}
    ) as websocket:
        if endpoint == "/ws/chat":
            assert websocket.receive_json()["type"] == "history"
        with get_sessionmaker()() as db:
            record = db.get(UserSession, token_hash)
            now = datetime.now(timezone.utc)
            record.created_at = now - timedelta(hours=13)
            record.expires_at = now - timedelta(seconds=1)
            db.commit()
        with pytest.raises(WebSocketDisconnect) as expired:
            websocket.receive_json()
    assert expired.value.code == 1008


def test_chat_pagination_and_canonical_routes(client):
    """Sprawdza stronicowanie historii i zgodność ścieżki aliasu."""
    session = register(client, "pagechat")
    headers = {"X-CSRF-Token": session["csrf_token"]}
    for body in ("first", "second", "third"):
        assert client.post(
            "/api/chat/messages",
            headers=headers,
            json={"body": body},
        ).status_code == 200

    first_page = client.get("/api/chat/messages?limit=2")
    assert [message["body"] for message in first_page.json()["messages"]] == [
        "second",
        "third",
    ]
    cursor = first_page.json()["next_before_id"]
    assert cursor is not None
    older_page = client.get(
        f"/api/chat/messages?limit=2&before_id={cursor}"
    )
    assert [message["body"] for message in older_page.json()["messages"]] == [
        "first"
    ]
    assert older_page.json()["next_before_id"] is None
    assert client.get("/api/messages?limit=2").json() == first_page.json()


def test_chat_denies_other_user_live_mutations_and_broadcasts_tombstone(client):
    """Chroni wiadomości przed cudzą edycją i nie ujawnia treści tombstone."""
    owner_session = register(client, "chatowner")
    message = client.post(
        "/api/chat/messages",
        headers={"X-CSRF-Token": owner_session["csrf_token"]},
        json={"body": "do not leak this deleted text"},
    ).json()
    with TestClient(app) as other:
        other_session = register(other, "chatother")
        other_headers = {"X-CSRF-Token": other_session["csrf_token"]}
        assert other.patch(
            f"/api/chat/messages/{message['id']}",
            headers=other_headers,
            json={"body": "unauthorized edit"},
        ).status_code == 404
        assert other.delete(
            f"/api/chat/messages/{message['id']}",
            headers=other_headers,
        ).status_code == 404
        with other.websocket_connect(
            "/ws/chat", headers={"origin": ALLOWED_ORIGIN}
        ) as websocket:
            assert websocket.receive_json()["type"] == "history"
            websocket.send_json(
                {
                    "action": "edit",
                    "message_id": message["id"],
                    "body": "unauthorized live edit",
                    "csrf_token": other_session["csrf_token"],
                }
            )
            denied = websocket.receive_json()
            assert denied["type"] == "error"
            assert denied["status"] == 404

    deleted = client.delete(
        f"/api/chat/messages/{message['id']}",
        headers={"X-CSRF-Token": owner_session["csrf_token"]},
    )
    assert deleted.json()["body"] == "[deleted]"
    assert "do not leak this deleted text" not in deleted.text

    second_message = client.post(
        "/api/chat/messages",
        headers={"X-CSRF-Token": owner_session["csrf_token"]},
        json={"body": "also never leak this"},
    ).json()
    with client.websocket_connect(
        "/ws/chat", headers={"origin": ALLOWED_ORIGIN}
    ) as websocket:
        assert websocket.receive_json()["type"] == "history"
        websocket.send_json(
            {
                "action": "delete",
                "message_id": second_message["id"],
                "csrf_token": owner_session["csrf_token"],
            }
        )
        event = websocket.receive_json()
        assert event["type"] == "chat.deleted"
        assert event["message"]["body"] == "[deleted]"
        assert "also never leak this" not in str(event)


def test_game_round_event_shape_and_user_targeted_balance_events():
    """Sprawdza kontrakt zdarzenia rundy i prywatną dostawę zmiany salda."""
    add_round()
    state = _current_round_state()
    event_state = _round_event_state(state)
    assert set(event_state) == {
        "id",
        "number",
        "phase",
        "time_remaining",
        "winning_number",
    }
    assert event_state["phase"] == "betting"
    assert event_state["time_remaining"] > 0

    class Socket:
        def __init__(self):
            """Przechowuje zdarzenia odebrane przez atrapę gniazda."""
            self.events = []

        async def send_json(self, payload):
            """Rejestruje wysłany ładunek JSON do asercji testowych."""
            self.events.append(payload)

    async def verify_recipient_isolation():
        """Potwierdza, że saldo trafia wyłącznie do wskazanego użytkownika."""
        hub = ConnectionHub()
        winner = Socket()
        unrelated = Socket()
        await hub.add(winner, 10)
        await hub.add(unrelated, 11)
        await hub.send_to_user(
            10,
            {"type": "balance.updated", "round_id": 1, "balance": 650},
        )
        assert winner.events == [
            {"type": "balance.updated", "round_id": 1, "balance": 650}
        ]
        assert unrelated.events == []

    asyncio.run(verify_recipient_isolation())


def test_settlement_events_wait_until_result_display_ends(client, monkeypatch):
    """Odroczone zdarzenia salda i czatu nie przerywają prezentacji wyniku."""
    register(client, "delayedwinner")
    now = datetime.now(timezone.utc)
    with get_sessionmaker()() as db:
        user = db.scalar(select(User).where(User.username == "delayedwinner"))
        user.balance += 360
        settled = Round(
            status="settled",
            winning_number=7,
            created_at=now - timedelta(seconds=5),
            betting_ends_at=now - timedelta(seconds=5),
            settled_at=now - timedelta(seconds=5),
        )
        db.add(settled)
        db.flush()
        db.add(
            Bet(
                round_id=settled.id,
                user_id=user.id,
                bet_type="straight",
                selection=7,
                amount=10,
                payout=360,
            )
        )
        message = Message(
            user_id=None,
            round_id=settled.id,
            body="delayedwinner won 360 chips.",
        )
        db.add(message)
        db.commit()
        user_id = user.id
        round_id = settled.id
        state = {
            "id": round_id,
            "status": "settled",
            "winning_number": 7,
            "created_at": settled.created_at,
            "betting_ends_at": settled.betting_ends_at,
            "settled_at": settled.settled_at,
            "result_visible_until": datetime.now(timezone.utc) + timedelta(seconds=5),
        }

    round_events = []
    private_events = []
    chat_events = []

    async def record_round(payload):
        """Zbiera emisje rundy, aby sprawdzić jej stan widoczny dla klienta."""
        round_events.append(payload)

    async def record_user(target_user_id, payload):
        """Zbiera prywatne zdarzenia wraz z odbiorcą docelowym."""
        private_events.append((target_user_id, payload))

    async def record_chat(payload):
        """Zbiera rozgłoszenia czatu i komunikatów systemowych."""
        chat_events.append(payload)

    monkeypatch.setattr("app.game.game_connections.broadcast", record_round)
    monkeypatch.setattr("app.game.game_connections.send_to_user", record_user)
    monkeypatch.setattr("app.game.chat_connections.broadcast", record_chat)
    monkeypatch.setattr("app.game._pending_settlement_events", {})

    async def publish_before_and_after_deadline():
        """Porównuje emisje przed końcem animacji i po upływie terminu."""
        await _publish_game_state(state)
        assert private_events == []
        assert chat_events == []
        state["result_visible_until"] = datetime.now(timezone.utc) - timedelta(
            seconds=1
        )
        await _publish_game_state(state)

    asyncio.run(publish_before_and_after_deadline())
    assert private_events == [
        (
            user_id,
            {"type": "balance.updated", "round_id": round_id, "balance": 860},
        )
    ]
    assert chat_events[0]["type"] == "chat.system"
    assert chat_events[0]["message"]["body"] == "delayedwinner won 360 chips."
    assert round_events[0]["round"]["phase"] == "result"


def test_strategy_play_is_owner_only_and_atomic(client):
    """Sprawdza właściciela, łączną walidację salda i atomowość strategii."""
    session = register(client, "strategy_owner")
    add_round()
    headers = {"X-CSRF-Token": session["csrf_token"]}
    created = client.post(
        "/api/strategies",
        headers=headers,
        json={
            "name": "Opening",
            "bets": [
                {"bet_type": "straight", "selection": 11, "amount": 50},
                {"bet_type": "red", "selection": None, "amount": 50},
            ],
        },
    )
    assert created.status_code == 200
    strategy_id = created.json()["id"]
    assert len(client.get("/api/strategies").json()["strategies"]) == 1
    result = client.post(
        f"/api/strategies/{strategy_id}/play",
        headers=headers,
    )
    assert result.status_code == 200
    assert len(result.json()["bets"]) == 2
    assert user_balance("strategy_owner") == 400
    too_expensive = client.post(
        "/api/strategies",
        headers=headers,
        json={
            "name": "Too expensive",
            "bets": [
                {"bet_type": "straight", "selection": 11, "amount": 300},
                {"bet_type": "red", "selection": None, "amount": 300},
            ],
        },
    )
    assert too_expensive.status_code == 200
    assert client.post(
        f"/api/strategies/{too_expensive.json()['id']}/play",
        headers=headers,
    ).status_code == 400
    with get_sessionmaker()() as db:
        assert db.scalar(select(func.count(Bet.id))) == 2
    assert user_balance("strategy_owner") == 400
    with TestClient(app) as other:
        register(other, "strategy_other")
        assert other.get(f"/api/strategies/{strategy_id}").status_code == 404
        assert other.post(
            f"/api/strategies/{strategy_id}/play",
            headers={"X-CSRF-Token": other.get("/csrf").json()["csrf_token"]},
        ).status_code == 404


def test_public_strategies_are_visible_copyable_and_owner_limited(client):
    """Weryfikuje widoczność, niezależne kopie, limity i kontrolę właściciela."""
    owner_session = register(client, "publicauthor")
    owner_headers = {"X-CSRF-Token": owner_session["csrf_token"]}
    public = client.post(
        "/api/strategies",
        headers=owner_headers,
        json={
            "name": "Public opener",
            "is_public": True,
            "bets": [{"bet_type": "straight", "selection": 8, "amount": 10}],
        },
    )
    private = client.post(
        "/api/strategies",
        headers=owner_headers,
        json={
            "name": "Private opener",
            "bets": [{"bet_type": "red", "selection": None, "amount": 5}],
        },
    )
    assert public.status_code == private.status_code == 200
    assert public.json()["is_public"] is True
    assert private.json()["is_public"] is False

    with TestClient(app) as other:
        other_session = register(other, "publiccopy")
        other_headers = {"X-CSRF-Token": other_session["csrf_token"]}
        listed = other.get("/api/strategies/public")
        assert listed.status_code == 200
        assert len(listed.json()["strategies"]) == 1
        listed_source = listed.json()["strategies"][0]
        assert listed_source["id"] == public.json()["id"]
        assert listed_source["author_username"] == "publicauthor"
        assert "email" not in listed.text
        preview = other.get(
            f"/api/strategies/public/{public.json()['id']}"
        )
        assert preview.status_code == 200
        assert preview.json()["author_username"] == "publicauthor"
        assert other.get(
            f"/api/strategies/public/{private.json()['id']}"
        ).status_code == 404
        assert other.get(f"/api/strategies/{public.json()['id']}").status_code == 404
        assert other.put(
            f"/api/strategies/{public.json()['id']}",
            headers=other_headers,
            json={
                "name": "Tamper",
                "bets": [{"bet_type": "red", "selection": None, "amount": 1}],
            },
        ).status_code == 404
        assert other.delete(
            f"/api/strategies/{public.json()['id']}",
            headers=other_headers,
        ).status_code == 404

        copied = other.post(
            f"/api/strategies/public/{public.json()['id']}/copy",
            headers=other_headers,
        )
        assert copied.status_code == 200
        assert copied.json()["is_public"] is False
        assert copied.json()["name"] == "Public opener copy"
        assert copied.json()["bets"] == public.json()["bets"]
        assert other.put(
            f"/api/strategies/{copied.json()['id']}",
            headers=other_headers,
            json={
                "name": "Independent copy",
                "bets": [{"bet_type": "red", "selection": None, "amount": 5}],
                "is_public": False,
            },
        ).status_code == 200
        assert client.get(
            f"/api/strategies/{public.json()['id']}"
        ).json()["name"] == "Public opener"
        assert client.get(
            f"/api/strategies/{private.json()['id']}"
        ).status_code == 200
        own_update = client.put(
            f"/api/strategies/{private.json()['id']}",
            headers=owner_headers,
            json={
                "name": "Private renamed",
                "bets": [{"bet_type": "black", "selection": None, "amount": 5}],
                "is_public": False,
            },
        )
        assert own_update.status_code == 200
        assert own_update.json()["name"] == "Private renamed"
        own_delete = client.delete(
            f"/api/strategies/{private.json()['id']}",
            headers=owner_headers,
        )
        assert own_delete.status_code == 200
        assert client.get(
            f"/api/strategies/{private.json()['id']}"
        ).status_code == 404

        with get_sessionmaker()() as db:
            copy_owner = db.scalar(
                select(User).where(User.username == "publiccopy")
            )
            db.add_all(
                [
                    Strategy(user_id=copy_owner.id, name=f"filled{index}")
                    for index in range(9)
                ]
            )
            db.commit()
        assert other.post(
            f"/api/strategies/public/{public.json()['id']}/copy",
            headers=other_headers,
        ).status_code == 409
        assert other.post(
            "/api/strategies",
            headers=other_headers,
            json={
                "name": "Over limit",
                "bets": [{"bet_type": "red", "selection": None, "amount": 1}],
            },
        ).status_code == 409


def test_swagger_ui_uses_local_assets_with_scoped_security_headers(client):
    """Potwierdza dostępność zasobów Swagger lokalnie i ograniczenie CSP."""
    docs = client.get("/docs")
    assert docs.status_code == 200
    schema = client.get("/openapi.json")
    assert schema.status_code == 200
    assert schema.json()["openapi"] == "3.1.0"
    assert 'src="/docs-assets/swagger-ui-bundle.js"' in docs.text
    assert 'href="/docs-assets/swagger-ui.css"' in docs.text
    assert 'href="/docs-assets/favicon-32x32.png"' in docs.text
    assert "/openapi.json" in docs.text
    assert "cdn.jsdelivr.net" not in docs.text
    assert "fastapi.tiangolo.com" not in docs.text

    nonce = docs.text.split('<script nonce="', maxsplit=1)[1].split('"', maxsplit=1)[0]
    docs_csp = docs.headers["content-security-policy"]
    assert f"'nonce-{nonce}'" in docs_csp
    assert "'unsafe-inline'" not in docs_csp.split("script-src", maxsplit=1)[1].split(";", maxsplit=1)[0]
    assert docs.headers["x-content-type-options"] == "nosniff"
    assert docs.headers["x-frame-options"] == "DENY"

    for path, mime in (
        ("/docs-assets/swagger-ui-bundle.js", "javascript"),
        ("/docs-assets/swagger-ui.css", "text/css"),
        ("/docs-assets/favicon-32x32.png", "image/png"),
    ):
        asset = client.get(path)
        assert asset.status_code == 200
        assert mime in asset.headers["content-type"]
        assert asset.content

    health = client.get("/health")
    assert health.headers["content-security-policy"] == (
        "default-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
    )


def test_frontend_openapi_and_cors_contract(client):
    """Sprawdza schematy OpenAPI dla API frontendowego i allowlistę CORS."""
    schema = client.get("/openapi.json").json()
    components = schema["components"]
    assert components["securitySchemes"]["SessionCookie"] == {
        "type": "apiKey",
        "in": "cookie",
        "name": SESSION_COOKIE,
        "description": "Authenticated session cookie.",
    }

    register_operation = schema["paths"]["/api/auth/register"]["post"]
    request_schema = register_operation["requestBody"]["content"][
        "application/json"
    ]["schema"]
    assert request_schema["properties"]["username"]["minLength"] == 3
    assert request_schema["properties"]["password"]["maxLength"] == 128
    assert any(
        parameter["name"] == "X-CSRF-Token"
        and parameter["in"] == "header"
        and parameter["required"]
        for parameter in register_operation["parameters"]
    )
    assert "SessionCookie" not in register_operation.get("security", [{}])[0]

    me_operation = schema["paths"]["/api/me"]["get"]
    assert me_operation["security"] == [{"SessionCookie": []}]
    profile_operation = schema["paths"]["/api/profile/{username}"]["get"]
    assert profile_operation.get("security") is None
    assert "401" not in profile_operation["responses"]
    assert "401" in me_operation["responses"]
    assert "403" in schema["paths"]["/api/auth/email"]["post"]["responses"]
    copy_operation = schema["paths"][
        "/api/strategies/public/{strategy_id}/copy"
    ]["post"]
    assert copy_operation["requestBody"]["required"] is False
    assert "next_before_id" in schema["components"]["schemas"][
        "MessageHistoryResponse"
    ]["properties"]

    preflight = client.options(
        "/api/me",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "x-csrf-token",
        },
    )
    assert preflight.status_code == 200
    assert preflight.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert preflight.headers["access-control-allow-credentials"] == "true"
    assert "x-csrf-token" in preflight.headers["access-control-allow-headers"].lower()

    rejected = client.options(
        "/api/me",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert rejected.status_code == 400
    assert "access-control-allow-origin" not in rejected.headers


def test_production_hides_docs_and_returns_generic_500(popular_password_file):
    """Weryfikuje wyłączenie dokumentacji i odpowiedź 500 bez detali."""
    production = create_app(
        Settings(
            database_url=get_settings().database_url,
            environment="production",
            cookie_secure=True,
            popular_passwords_path=popular_password_file,
            game_loop_enabled=False,
        )
    )

    @production.get("/intentional-error")
    def intentional_error():
        """Wywołuje kontrolowany błąd do sprawdzenia ukrycia szczegółów."""
        raise RuntimeError("sensitive exception detail")

    assert production.docs_url is None
    assert production.openapi_url is None
    with TestClient(production, raise_server_exceptions=False) as production_client:
        assert production_client.get("/docs").status_code == 404
        assert production_client.get("/openapi.json").status_code == 404
        assert (
            production_client.get("/docs-assets/swagger-ui-bundle.js").status_code
            == 404
        )
        cors = production_client.options(
            "/health",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert "access-control-allow-origin" not in cors.headers
        response = production_client.get("/intentional-error")
    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error"}
    assert "sensitive exception detail" not in response.text


def test_no_default_game_accounts(client):
    """Potwierdza, że świeża baza nie zawiera kont wstępnie utworzonych."""
    with get_sessionmaker()() as db:
        assert db.scalar(select(func.count(User.id))) == 0

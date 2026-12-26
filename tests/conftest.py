import os
from pathlib import Path

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("TESTING", "true")
os.environ.setdefault("COOKIE_SECURE", "false")
os.environ.setdefault("GAME_LOOP_ENABLED", "false")
os.environ.setdefault("POPULAR_PASSWORDS_PATH", "/tmp/popular-passwords.txt")
os.environ.setdefault(
    "CORS_ALLOWED_ORIGINS",
    "http://localhost:5173,http://127.0.0.1:5173",
)
os.environ.setdefault(
    "WS_ALLOWED_ORIGINS",
    "http://localhost:8000,http://127.0.0.1:8000",
)

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.config import get_settings
from app.db import get_sessionmaker
from app.main import app
from app.models import (
    Bet,
    LoginFailure,
    Message,
    Round,
    Strategy,
    StrategyBet,
    User,
    UserSession,
)

get_settings().websocket_auth_recheck_seconds = 0.1


@pytest.fixture(scope="session", autouse=True)
def popular_password_file():
    """Tworzy tymczasową listę haseł wymaganą przez start aplikacji testowej."""
    path = Path(get_settings().popular_passwords_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("password\npassword123\n12345678\n", encoding="utf-8")
    yield path
    path.unlink(missing_ok=True)


@pytest.fixture(autouse=True)
def clean_test_database(popular_password_file):
    """Czyści tabele domenowe przed testem, zachowując bazę PostgreSQL."""
    with get_sessionmaker()() as db:
        for model in (
            Bet,
            Message,
            UserSession,
            LoginFailure,
            StrategyBet,
            Strategy,
            Round,
            User,
        ):
            db.execute(delete(model))
        db.commit()
    yield


@pytest.fixture
def client(clean_test_database):
    """Uruchamia klienta FastAPI po przygotowaniu izolowanego stanu testu."""
    with TestClient(app) as test_client:
        yield test_client

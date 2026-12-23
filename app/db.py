from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings


@lru_cache
def get_sessionmaker() -> sessionmaker[Session]:
    # pool_pre_ping replaces connections dropped by a database restart
    engine = create_engine(
        get_settings().database_url.get_secret_value(), pool_pre_ping=True
    )
    return sessionmaker(engine)


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one session per request.

    Endpoints commit explicitly; anything uncommitted is rolled back.
    """
    with get_sessionmaker()() as session:
        yield session

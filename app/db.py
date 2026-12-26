from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings


@lru_cache
def get_engine() -> Engine:
    """Tworzy współdzielony silnik PostgreSQL z kontrolą żywotności połączeń."""
    return create_engine(
        get_settings().database_url.get_secret_value(),
        pool_pre_ping=True,
    )


@lru_cache
def get_sessionmaker() -> sessionmaker[Session]:
    """Udostępnia fabrykę sesji bez wygaszania obiektów po commit."""
    # pool_pre_ping replaces connections dropped by a database restart
    return sessionmaker(get_engine(), expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """Udostępnia sesję bazy na żądanie HTTP i sprząta transakcję po błędzie.

    Endpointy zatwierdzają jawnie, a niezapisane zmiany są wycofywane.
    """
    with get_sessionmaker()() as session:
        try:
            yield session
        except Exception:
            session.rollback()
            raise


def dispose_engine() -> None:
    """Zamyka połączenia puli podczas kończenia cyklu życia aplikacji."""
    get_engine().dispose()

from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """Application settings, read from environment variables."""

    # SecretStr keeps the password out of logs and tracebacks
    database_url: SecretStr


@lru_cache
def get_settings() -> Settings:
    return Settings()

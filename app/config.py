from pathlib import Path
from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """Application settings, read from environment variables."""

    # SecretStr keeps credentials out of validation errors and reprs.
    database_url: SecretStr
    environment: str = "development"
    cookie_secure: bool = True
    forwarded_allow_ips: str = ""
    cors_allowed_origins: str = (
        "http://localhost:5173,http://127.0.0.1:5173"
    )
    ws_allowed_origins: str = ""
    popular_passwords_path: Path = Path("/run/config/popular-passwords.txt")
    game_loop_enabled: bool = True
    testing: bool = False
    websocket_auth_recheck_seconds: float = 10
    session_idle_minutes: int = 30
    session_max_hours: int = 12
    login_failure_limit: int = 5
    login_failure_window_minutes: int = 15

    @property
    def is_production(self) -> bool:
        """Rozpoznaje tryb produkcyjny bez rozróżniania wielkości liter."""
        return self.environment.casefold() == "production"

    @property
    def websocket_origins(self) -> frozenset[str]:
        """Łączy originy WS z frontendem, bez dev-originów w produkcji."""
        configured = self.ws_allowed_origins
        if not self.is_production:
            configured += "," + self.cors_allowed_origins
        return frozenset(
            origin.strip()
            for origin in configured.split(",")
            if origin.strip()
        )

    @property
    def cors_origins(self) -> tuple[str, ...]:
        """Zwraca jawne originy CORS tylko dla środowisk nieprodukcyjnych."""
        if self.is_production:
            return ()
        return tuple(
            origin.strip()
            for origin in self.cors_allowed_origins.split(",")
            if origin.strip()
        )


@lru_cache
def get_settings() -> Settings:
    """Wczytuje i buforuje konfigurację środowiskową aplikacji."""
    return Settings()

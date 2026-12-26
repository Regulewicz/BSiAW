from pathlib import Path

from app.config import Settings


def load_popular_passwords(settings: Settings) -> frozenset[str]:
    """Wymaga niepustej listy haseł, aby aplikacja nie startowała bez ochrony."""
    path: Path = settings.popular_passwords_path
    try:
        contents = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise RuntimeError(
            f"Required popular-password list is unavailable at {path}. "
            "Populate the configured file before starting the application."
        ) from exc
    passwords = frozenset(line.strip().casefold() for line in contents.splitlines() if line.strip())
    if not passwords:
        raise RuntimeError(f"Required popular-password list at {path} is empty.")
    return passwords


def is_popular_password(password: str, passwords: frozenset[str]) -> bool:
    """Porównuje hasło bez uwzględniania wielkości liter."""
    return password.casefold() in passwords

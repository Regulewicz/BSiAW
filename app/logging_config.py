import json
import logging
import sys
from datetime import datetime, timezone


class SecurityJSONFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        """Serializuje do JSON wyłącznie zatwierdzone pola zdarzenia bezpieczeństwa."""
        event = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "event": getattr(record, "security_event", "security_event"),
            "logger": record.name,
        }
        for field in (
            "client_ip",
            "user_id",
            "method",
            "path",
            "status_code",
            "error_type",
        ):
            value = getattr(record, field, None)
            if value is not None or (field == "user_id" and hasattr(record, field)):
                event[field] = value
        return json.dumps(event, separators=(",", ":"), sort_keys=True)


class SecurityStreamHandler(logging.StreamHandler):
    _security_json = True


def configure_security_logging() -> None:
    """Instaluje pojedynczy handler stdout bez propagowania sekretów."""
    logger = logging.getLogger("security")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if not any(getattr(handler, "_security_json", False) for handler in logger.handlers):
        handler = SecurityStreamHandler(sys.stdout)
        handler.setFormatter(SecurityJSONFormatter())
        logger.addHandler(handler)


def security_logger() -> logging.Logger:
    """Zwraca dedykowany logger zdarzeń bezpieczeństwa."""
    return logging.getLogger("security")

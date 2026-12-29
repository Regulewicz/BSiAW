from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

STATIC_DIR = Path(__file__).parent / "static"


def mount_frontend(app: FastAPI) -> None:
    """Serwuje frontend z tego samego originu co API, więc CORS nie jest potrzebny."""

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        """Zwraca statyczną stronę; dane użytkowników dokłada dopiero JavaScript."""
        return FileResponse(STATIC_DIR / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

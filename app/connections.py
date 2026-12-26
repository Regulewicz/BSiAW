import asyncio

from fastapi import WebSocket
from fastapi.encoders import jsonable_encoder
from starlette.websockets import WebSocketDisconnect


class ConnectionHub:
    def __init__(self) -> None:
        """Inicjuje zbiór gniazd i mapę odbiorców chronione wspólną blokadą."""
        self._connections: set[WebSocket] = set()
        self._user_ids: dict[WebSocket, int] = {}
        self._lock = asyncio.Lock()

    async def add(self, websocket: WebSocket, user_id: int | None = None) -> None:
        """Rejestruje gniazdo i opcjonalnie przypisuje je do użytkownika."""
        async with self._lock:
            self._connections.add(websocket)
            if user_id is not None:
                self._user_ids[websocket] = user_id

    async def remove(self, websocket: WebSocket) -> None:
        """Usuwa gniazdo i jego powiązanie z użytkownikiem."""
        async with self._lock:
            self._connections.discard(websocket)
            self._user_ids.pop(websocket, None)

    async def broadcast(self, payload: dict[str, object]) -> None:
        """Rozsyła zdarzenie wszystkim klientom i usuwa martwe połączenia."""
        async with self._lock:
            connections = tuple(self._connections)
        failed: list[WebSocket] = []
        for websocket in connections:
            try:
                await websocket.send_json(jsonable_encoder(payload))
            except (WebSocketDisconnect, RuntimeError):
                failed.append(websocket)
        if failed:
            async with self._lock:
                self._connections.difference_update(failed)
                for websocket in failed:
                    self._user_ids.pop(websocket, None)

    async def send_to_user(
        self,
        user_id: int,
        payload: dict[str, object],
    ) -> None:
        """Wysyła zdarzenie tylko do gniazd wskazanego użytkownika."""
        async with self._lock:
            connections = tuple(
                websocket
                for websocket, connected_user_id in self._user_ids.items()
                if connected_user_id == user_id
            )
        failed: list[WebSocket] = []
        for websocket in connections:
            try:
                await websocket.send_json(jsonable_encoder(payload))
            except (WebSocketDisconnect, RuntimeError):
                failed.append(websocket)
        if failed:
            async with self._lock:
                self._connections.difference_update(failed)
                for websocket in failed:
                    self._user_ids.pop(websocket, None)


game_connections = ConnectionHub()
chat_connections = ConnectionHub()

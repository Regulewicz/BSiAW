import asyncio
from datetime import datetime, timezone
from json import JSONDecodeError

from fastapi import APIRouter, Depends, HTTPException, Query, Request, WebSocket
from fastapi.encoders import jsonable_encoder
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload
from starlette.websockets import WebSocketDisconnect

from app.api_models import MessageHistoryResponse, MessageResponse
from app.auth import current_auth
from app.config import get_settings
from app.connections import chat_connections
from app.db import get_db, get_sessionmaker
from app.models import Message
from app.schemas import ChatSocketInput, MessageInput, parse_request_model
from app.security import AuthContext
from app.websocket_security import (
    open_authenticated_websocket,
    revalidate_websocket,
    valid_websocket_csrf,
)

router = APIRouter(tags=["chat"])
CHAT_HISTORY_LIMIT = 100
DELETED_PLACEHOLDER = "[deleted]"


def serialize_message(message: Message) -> dict[str, object]:
    """Serializuje wiadomość, zastępując treść usuniętej tombstonem."""
    deleted = message.deleted_at is not None
    body = DELETED_PLACEHOLDER if deleted else message.body
    if not deleted and message.edited_at is not None:
        body = f"{body} (edytowano)"
    return {
        "id": message.id,
        "user_id": message.user_id,
        "username": message.user.username if message.user else None,
        "round_id": message.round_id,
        "body": body,
        "deleted": deleted,
        "created_at": message.created_at,
        "edited_at": message.edited_at,
        "deleted_at": message.deleted_at,
    }


def create_message(db: Session, user_id: int, body: str) -> Message:
    """Zapisuje nową wiadomość użytkownika po przycięciu białych znaków."""
    record = Message(user_id=user_id, round_id=None, body=body.strip())
    db.add(record)
    db.commit()
    return record


def update_message(db: Session, user_id: int, message_id: int, body: str) -> Message:
    """Edytuje wyłącznie aktywną wiadomość jej autora."""
    record = db.get(Message, message_id)
    if record is None or record.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Message not found")
    if record.user_id is None:
        raise HTTPException(status_code=403, detail="System messages cannot be changed")
    if record.user_id != user_id:
        raise HTTPException(status_code=404, detail="Message not found")
    record.body = body.strip()
    record.edited_at = datetime.now(timezone.utc)
    db.commit()
    return record


def delete_message(db: Session, user_id: int, message_id: int) -> Message:
    """Oznacza wiadomość jako usuniętą, nie kasując jej śladu z bazy."""
    record = db.get(Message, message_id)
    if record is None or record.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Message not found")
    if record.user_id is None:
        raise HTTPException(status_code=403, detail="System messages cannot be changed")
    if record.user_id != user_id:
        raise HTTPException(status_code=404, detail="Message not found")
    record.deleted_at = datetime.now(timezone.utc)
    db.commit()
    return record


def _recent_messages() -> list[dict[str, object]]:
    """Pobiera ograniczoną historię i serializuje ją z ochroną tombstone'ów."""
    with get_sessionmaker()() as db:
        records = db.scalars(
            select(Message)
            .options(joinedload(Message.user))
            .order_by(Message.id.desc())
            .limit(CHAT_HISTORY_LIMIT)
        ).all()
        return [serialize_message(record) for record in reversed(records)]


@router.get("/api/messages", response_model=MessageHistoryResponse, deprecated=True)
@router.get("/api/chat/messages", response_model=MessageHistoryResponse)
def get_messages(
    limit: int = Query(default=CHAT_HISTORY_LIMIT, ge=1, le=CHAT_HISTORY_LIMIT),
    before_id: int | None = Query(default=None, gt=0),
    auth: AuthContext = Depends(current_auth),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Zwraca stronę historii; kursor wskazuje najstarszą pozycję strony."""
    query = select(Message).options(joinedload(Message.user))
    if before_id is not None:
        query = query.where(Message.id < before_id)
    messages = db.scalars(
        query.order_by(Message.id.desc()).limit(limit + 1)
    ).all()
    has_more = len(messages) > limit
    page = messages[:limit]
    return {
        "messages": [serialize_message(item) for item in reversed(page)],
        "next_before_id": page[-1].id if has_more and page else None,
    }


@router.post("/api/messages", response_model=MessageResponse, deprecated=True)
@router.post("/api/chat/messages", response_model=MessageResponse)
async def post_message(
    request: Request,
    auth: AuthContext = Depends(current_auth),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Tworzy wiadomość i rozsyła jej zdarzenie do aktywnych klientów."""
    payload = await parse_request_model(request, MessageInput)
    assert isinstance(payload, MessageInput)
    message = create_message(db, auth.user.id, payload.body)
    result = serialize_message(message)
    await chat_connections.broadcast({"type": "chat.created", "message": result})
    return result


@router.patch(
    "/api/messages/{message_id}",
    response_model=MessageResponse,
    deprecated=True,
)
@router.patch("/api/chat/messages/{message_id}", response_model=MessageResponse)
async def edit_message(
    message_id: int,
    request: Request,
    auth: AuthContext = Depends(current_auth),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Edytuje własną wiadomość i emituje osobne zdarzenie edycji."""
    payload = await parse_request_model(request, MessageInput)
    assert isinstance(payload, MessageInput)
    message = update_message(db, auth.user.id, message_id, payload.body)
    result = serialize_message(message)
    await chat_connections.broadcast({"type": "chat.edited", "message": result})
    return result


@router.delete(
    "/api/messages/{message_id}",
    response_model=MessageResponse,
    deprecated=True,
)
@router.delete("/api/chat/messages/{message_id}", response_model=MessageResponse)
async def remove_message(
    message_id: int,
    auth: AuthContext = Depends(current_auth),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Usuwa wiadomość miękko i rozsyła wyłącznie bezpieczny tombstone."""
    message = delete_message(db, auth.user.id, message_id)
    result = serialize_message(message)
    await chat_connections.broadcast({"type": "chat.deleted", "message": result})
    return result


def _handle_socket_action(
    context: AuthContext,
    payload: ChatSocketInput,
) -> dict[str, object]:
    """Wykonuje walidowaną akcję czatu w osobnej sesji bazy."""
    with get_sessionmaker()() as db:
        if payload.action == "create":
            if payload.body is None:
                raise HTTPException(status_code=422, detail="Message body is required")
            message = create_message(db, context.user.id, payload.body)
        elif payload.action == "edit":
            if payload.message_id is None or payload.body is None:
                raise HTTPException(status_code=422, detail="Message id and body are required")
            message = update_message(
                db, context.user.id, payload.message_id, payload.body
            )
        else:
            if payload.message_id is None:
                raise HTTPException(status_code=422, detail="Message id is required")
            message = delete_message(db, context.user.id, payload.message_id)
        return serialize_message(message)


@router.websocket("/ws/chat")
async def chat_websocket(websocket: WebSocket) -> None:
    """Obsługuje historię i mutacje czatu po weryfikacji sesji oraz CSRF."""
    context = await open_authenticated_websocket(websocket)
    if context is None:
        return
    await chat_connections.add(websocket)
    try:
        await websocket.send_json(
            jsonable_encoder(
                {
                    "type": "history",
                    "messages": await asyncio.to_thread(_recent_messages),
                }
            )
        )
        last_auth_check = asyncio.get_running_loop().time()
        interval = get_settings().websocket_auth_recheck_seconds
        while True:
            try:
                raw = await asyncio.wait_for(
                    websocket.receive_text(), timeout=interval
                )
            except asyncio.TimeoutError:
                raw = None
            except WebSocketDisconnect:
                break

            now = asyncio.get_running_loop().time()
            if now - last_auth_check >= interval or raw is not None:
                context = await revalidate_websocket(
                    websocket, context, user_activity=raw is not None
                )
                if context is None:
                    return
                last_auth_check = now
            if raw is None:
                continue
            try:
                payload = ChatSocketInput.model_validate_json(raw)
            except (JSONDecodeError, ValidationError):
                await websocket.send_json({"type": "error", "detail": "Invalid message"})
                continue
            if not valid_websocket_csrf(context, payload.csrf_token):
                await websocket.close(code=1008)
                return
            try:
                message = await asyncio.to_thread(_handle_socket_action, context, payload)
            except HTTPException as exc:
                await websocket.send_json(
                    {"type": "error", "status": exc.status_code, "detail": exc.detail}
                )
                continue
            event_type = {
                "create": "chat.created",
                "edit": "chat.edited",
                "delete": "chat.deleted",
            }[payload.action]
            await chat_connections.broadcast(
                {"type": event_type, "message": message}
            )
    finally:
        await chat_connections.remove(websocket)

import asyncio
import secrets
from datetime import datetime, timedelta, timezone
from math import ceil

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi import WebSocket
from fastapi.encoders import jsonable_encoder
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.websockets import WebSocketDisconnect

from app.auth import current_auth
from app.config import get_settings
from app.connections import chat_connections, game_connections
from app.db import get_db, get_sessionmaker
from app.game_config import (
    BETTING_SECONDS,
    BET_GROSS_MULTIPLIERS,
    DAILY_BONUS,
    RESULT_SECONDS,
    ValidatedBet,
    bet_wins,
    decode_selection,
    encode_selection,
    gross_payout,
)
from app.api_models import (
    BetsResponse,
    BonusResponse,
    RoundResponse,
)
from app.models import Bet, Message, Round, User
from app.schemas import BetInput, parse_request_model
from app.security import AuthContext
from app.websocket_security import open_authenticated_websocket, revalidate_websocket

router = APIRouter(tags=["game"])
BIGINT_MAX = 9_223_372_036_854_775_807
_pending_settlement_events: dict[int, datetime] = {}


def validate_bet(payload: BetInput) -> ValidatedBet:
    """Konwertuje wejście API na zakład z walidacją planszy ruletki."""
    try:
        selection = encode_selection(payload.bet_type, payload.selection)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ValidatedBet(
        bet_type=payload.bet_type,
        selection=selection,
        amount=payload.amount,
    )


def _serialize_bet(bet: Bet) -> dict[str, object]:
    """Przygotowuje publiczne pola zakładu i dekoduje jego wybór."""
    return {
        "id": bet.id,
        "round_id": bet.round_id,
        "bet_type": bet.bet_type,
        "selection": decode_selection(bet.bet_type, bet.selection),
        "amount": bet.amount,
        "payout": bet.payout,
        "created_at": bet.created_at,
    }


def _serialize_round(round_record: Round) -> dict[str, object]:
    """Buduje stan rundy wraz z granicą widoczności wyniku."""
    result_visible_until = (
        round_record.settled_at + timedelta(seconds=RESULT_SECONDS)
        if round_record.settled_at is not None
        else None
    )
    return {
        "id": round_record.id,
        "status": round_record.status,
        "winning_number": round_record.winning_number,
        "created_at": round_record.created_at,
        "betting_ends_at": round_record.betting_ends_at,
        "settled_at": round_record.settled_at,
        "result_visible_until": result_visible_until,
    }


def _active_round(db: Session, *, lock: bool = False) -> Round | None:
    """Pobiera jedyną niezakończoną rundę, opcjonalnie blokując jej wiersz."""
    query = select(Round).where(Round.status != "settled").order_by(Round.id.desc())
    if lock:
        query = query.with_for_update()
    return db.execute(query.limit(1)).scalar_one_or_none()


def _latest_settled_round(db: Session) -> Round | None:
    """Pobiera ostatnią rozliczoną rundę do wyświetlenia po jej zakończeniu."""
    return db.execute(
        select(Round)
        .where(Round.status == "settled")
        .order_by(Round.id.desc())
        .limit(1)
    ).scalar_one_or_none()


def _new_round(db: Session, now: datetime) -> Round:
    """Tworzy rundę z pełnym okresem przyjmowania zakładów."""
    record = Round(
        status="betting",
        betting_ends_at=now + timedelta(seconds=BETTING_SECONDS),
    )
    db.add(record)
    db.commit()
    return record


def ensure_round() -> tuple[dict[str, object], float]:
    """Odtwarza lub przesuwa cykl rund bez ponownego losowania wyniku."""
    now = datetime.now(timezone.utc)
    with get_sessionmaker()() as db:
        active = _active_round(db, lock=True)
        if active is not None:
            if active.betting_ends_at <= now:
                _settle_round(db, active, now)
                return _serialize_round(active), float(RESULT_SECONDS)
            return _serialize_round(active), max(
                0.1, (active.betting_ends_at - now).total_seconds()
            )

        latest = _latest_settled_round(db)
        if latest is not None and latest.settled_at is not None:
            remaining = (
                latest.settled_at + timedelta(seconds=RESULT_SECONDS) - now
            ).total_seconds()
            if remaining > 0:
                return _serialize_round(latest), remaining
        record = _new_round(db, now)
        return _serialize_round(record), float(BETTING_SECONDS)


def _settle_round(db: Session, record: Round, now: datetime) -> None:
    """Losuje raz, rozlicza zakłady atomowo i zapisuje wiadomość systemową."""
    if record.status == "settled":
        return
    if record.betting_ends_at > now:
        return
    record.winning_number = secrets.randbelow(37)
    record.status = "settled"
    record.settled_at = now
    bets = db.scalars(select(Bet).where(Bet.round_id == record.id)).all()
    winning_totals: dict[int, int] = {}
    for bet in bets:
        bet.payout = gross_payout(
            bet.bet_type,
            bet.amount,
            bet_wins(bet.bet_type, bet.selection, record.winning_number),
        )
        if bet.payout:
            winning_totals[bet.user_id] = (
                winning_totals.get(bet.user_id, 0) + bet.payout
            )
    users = db.scalars(
        select(User)
        .where(User.id.in_(sorted(winning_totals)))
        .order_by(User.id)
        .with_for_update()
    ).all()
    users_by_id = {user.id: user for user in users}
    for user_id, payout in winning_totals.items():
        user = users_by_id[user_id]
        if user.balance + payout > BIGINT_MAX:
            raise RuntimeError("Roulette payout would exceed the account balance limit")
        user.balance += payout
    if winning_totals:
        winner_id, payout = max(winning_totals.items(), key=lambda item: item[1])
        winner = users_by_id[winner_id]
        body = f"{winner.username} won {payout} chips."
    else:
        body = "No winning bets this round."
    db.add(Message(user_id=None, round_id=record.id, body=body))
    db.commit()


def _place_bets(
    db: Session,
    user_id: int,
    validated_bets: list[ValidatedBet],
) -> list[Bet]:
    """Blokuje rundę i saldo, by seria stawek nie przekroczyła dostępnych środków."""
    if not validated_bets:
        raise HTTPException(status_code=400, detail="At least one bet is required")
    now = datetime.now(timezone.utc)
    record = _active_round(db, lock=True)
    if record is None or record.status != "betting" or record.betting_ends_at <= now:
        db.rollback()
        raise HTTPException(status_code=409, detail="Betting is closed")
    user = db.execute(
        select(User).where(User.id == user_id).with_for_update()
    ).scalar_one_or_none()
    if user is None:
        db.rollback()
        raise HTTPException(status_code=401, detail="Authentication required")
    total_stake = sum(bet.amount for bet in validated_bets)
    if user.balance < total_stake:
        db.rollback()
        raise HTTPException(status_code=400, detail="Insufficient balance")
    existing_max_payout = sum(
        db.scalars(
            select(Bet.amount).where(
                Bet.round_id == record.id,
                Bet.user_id == user_id,
            )
        ).all()
    ) * BET_GROSS_MULTIPLIERS["straight"]
    new_max_payout = sum(
        bet.amount * BET_GROSS_MULTIPLIERS[bet.bet_type]
        for bet in validated_bets
    )
    if user.balance - total_stake + existing_max_payout + new_max_payout > BIGINT_MAX:
        db.rollback()
        raise HTTPException(status_code=400, detail="Potential payout exceeds account limit")

    created: list[Bet] = []
    user.balance -= total_stake
    for validated in validated_bets:
        bet = Bet(
            round_id=record.id,
            user_id=user_id,
            bet_type=validated.bet_type,
            selection=validated.selection,
            amount=validated.amount,
        )
        db.add(bet)
        created.append(bet)
    db.commit()
    return created


@router.get("/api/round", response_model=RoundResponse)
def current_round(db: Session = Depends(get_db)) -> dict[str, object]:
    """Zwraca bieżącą albo ostatnią rozliczoną rundę dla klienta."""
    record = _active_round(db) or _latest_settled_round(db)
    if record is None:
        raise HTTPException(status_code=503, detail="Game is not ready")
    return _serialize_round(record)


@router.post("/api/bets", response_model=BetsResponse)
async def place_bet(
    request: Request,
    auth: AuthContext = Depends(current_auth),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Waliduje pojedynczy zakład i przekazuje go do atomowego zapisu."""
    payload = await parse_request_model(request, BetInput)
    assert isinstance(payload, BetInput)
    created = _place_bets(db, auth.user.id, [validate_bet(payload)])
    return {"bets": [_serialize_bet(bet) for bet in created]}


@router.get("/api/bets/me", response_model=BetsResponse)
def my_bets(
    auth: AuthContext = Depends(current_auth),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Zwraca wyłącznie historię zakładów zalogowanego użytkownika."""
    bets = db.scalars(
        select(Bet)
        .where(Bet.user_id == auth.user.id)
        .order_by(Bet.id.desc())
        .limit(100)
    ).all()
    return {"bets": [_serialize_bet(bet) for bet in bets]}


@router.post("/api/bonus", response_model=BonusResponse)
def claim_daily_bonus(
    auth: AuthContext = Depends(current_auth),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Przyznaje dzienny bonus raz na dobę, blokując wiersz użytkownika."""
    user = db.execute(
        select(User).where(User.id == auth.user.id).with_for_update()
    ).scalar_one()
    today = datetime.now(timezone.utc).date()
    if user.last_bonus_on >= today:
        db.rollback()
        raise HTTPException(status_code=409, detail="Daily bonus already claimed")
    if user.balance + DAILY_BONUS > BIGINT_MAX:
        db.rollback()
        raise HTTPException(status_code=400, detail="Balance limit reached")
    user.balance += DAILY_BONUS
    user.last_bonus_on = today
    db.commit()
    return {"balance": user.balance, "bonus": DAILY_BONUS}


async def game_loop() -> None:
    """Napędza rundy i emituje stan z częstotliwością potrzebną interfejsowi."""
    while True:
        state, delay = await asyncio.to_thread(ensure_round)
        await _publish_game_state(state)
        await asyncio.sleep(min(1.0, max(0.1, delay)))


@router.websocket("/ws/game")
async def game_websocket(websocket: WebSocket) -> None:
    """Udostępnia stan gry zalogowanemu klientowi i okresowo odnawia sesję."""
    context = await open_authenticated_websocket(websocket)
    if context is None:
        return
    await game_connections.add(websocket, context.user.id)
    try:
        state = await asyncio.to_thread(_current_round_state)
        if state is not None:
            await websocket.send_json(
                jsonable_encoder(
                    {"type": "round", "round": _round_event_state(state)}
                )
            )
        last_auth_check = asyncio.get_running_loop().time()
        interval = get_settings().websocket_auth_recheck_seconds
        while True:
            try:
                await asyncio.wait_for(websocket.receive_text(), timeout=interval)
            except asyncio.TimeoutError:
                pass
            except WebSocketDisconnect:
                break
            now = asyncio.get_running_loop().time()
            if now - last_auth_check >= interval:
                context = await revalidate_websocket(
                    websocket, context, user_activity=False
                )
                if context is None:
                    return
                last_auth_check = now
    finally:
        await game_connections.remove(websocket)


def _current_round_state() -> dict[str, object] | None:
    """Czyta aktualny stan gry w krótkiej, niezależnej sesji bazy."""
    with get_sessionmaker()() as db:
        record = _active_round(db) or _latest_settled_round(db)
        return _serialize_round(record) if record is not None else None


def _round_event_state(state: dict[str, object]) -> dict[str, object]:
    """Przekształca rekord rundy w zwięzły, odliczany stan WebSocket."""
    now = datetime.now(timezone.utc)
    if state["status"] == "betting":
        deadline = state["betting_ends_at"]
        phase = "betting"
    else:
        deadline = state["result_visible_until"]
        phase = "result"
    assert isinstance(deadline, datetime)
    remaining = max(0, ceil((deadline - now).total_seconds()))
    return {
        "id": state["id"],
        "number": state["id"],
        "phase": phase,
        "time_remaining": remaining,
        "winning_number": state["winning_number"],
    }


async def _publish_game_state(state: dict[str, object]) -> None:
    """Rozsyła rundę i odracza prywatne wypłaty do końca prezentacji wyniku."""
    await game_connections.broadcast(
        {"type": "round", "round": _round_event_state(state)}
    )
    if state["status"] == "settled":
        visible_until = state.get("result_visible_until")
        if isinstance(visible_until, datetime):
            _pending_settlement_events[int(state["id"])] = visible_until
    now = datetime.now(timezone.utc)
    due_ids = [
        round_id
        for round_id, visible_until in _pending_settlement_events.items()
        if visible_until <= now
    ]
    for round_id in due_ids:
        await _publish_settlement_events(round_id)
        _pending_settlement_events.pop(round_id, None)


def _settlement_notifications(
    round_id: int,
) -> tuple[list[tuple[int, int]], dict[str, object] | None]:
    """Zbiera aktualne salda zwycięzców i bezpieczną wiadomość rundy."""
    with get_sessionmaker()() as db:
        message = db.scalar(
            select(Message).where(
                Message.round_id == round_id,
                Message.user_id.is_(None),
            )
        )
        balances = db.execute(
            select(User.id, User.balance)
            .join(Bet, Bet.user_id == User.id)
            .where(Bet.round_id == round_id, Bet.payout > 0)
            .distinct()
        ).all()
        if message is None:
            system_event = None
        else:
            system_event = {
                "id": message.id,
                "user_id": None,
                "username": None,
                "round_id": message.round_id,
                "body": message.body,
                "deleted": False,
                "created_at": message.created_at,
                "edited_at": None,
                "deleted_at": None,
            }
        return [(user_id, balance) for user_id, balance in balances], system_event


async def _publish_settlement_events(round_id: int) -> None:
    """Wysyła saldo tylko zwycięzcom i publikuje zdarzenie systemowe czatu."""
    balances, system_message = await asyncio.to_thread(
        _settlement_notifications, round_id
    )
    for user_id, balance in balances:
        await game_connections.send_to_user(
            user_id,
            {
                "type": "balance.updated",
                "round_id": round_id,
                "balance": balance,
            },
        )
    if system_message is not None:
        await chat_connections.broadcast(
            {"type": "chat.system", "message": system_message}
        )

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.auth import current_auth
from app.api_models import (
    PublicStrategyListResponse,
    PublicStrategyResponse,
    StrategyListResponse,
    StrategyResponse,
    StatusResponse,
    PlayedStrategyResponse,
)
from app.db import get_db
from app.game import _place_bets, _serialize_bet, validate_bet
from app.game_config import STRATEGY_LIMIT, ValidatedBet, decode_selection
from app.models import Strategy, StrategyBet, User
from app.schemas import (
    PublicStrategyCopyInput,
    StrategyInput,
    StrategyUpdateInput,
    parse_request_model,
)
from app.security import AuthContext

router = APIRouter(prefix="/api/strategies", tags=["strategies"])


def _validated_strategy_bets(payload: StrategyInput | StrategyUpdateInput) -> list[ValidatedBet]:
    """Waliduje każde wejście strategii wspólną regułą zakładów."""
    return [validate_bet(item) for item in payload.bets]


def _save_bets(strategy: Strategy, bets: list[ValidatedBet]) -> None:
    """Zastępuje zakłady strategii, nadając deterministyczne pozycje."""
    strategy.bets = [
        StrategyBet(
            position=position,
            bet_type=bet.bet_type,
            selection=bet.selection,
            amount=bet.amount,
        )
        for position, bet in enumerate(bets, start=1)
    ]


def _serialize_strategy(strategy: Strategy) -> dict[str, object]:
    """Serializuje strategię i jej zakłady bez ujawniania danych autora."""
    return {
        "id": strategy.id,
        "name": strategy.name,
        "is_public": strategy.is_public,
        "bets": [
            {
                "bet_type": bet.bet_type,
                "selection": decode_selection(bet.bet_type, bet.selection),
                "amount": bet.amount,
                "position": bet.position,
            }
            for bet in strategy.bets
        ],
        "created_at": strategy.created_at,
        "updated_at": strategy.updated_at,
    }


def _serialize_public_strategy(
    strategy: Strategy,
    author_username: str,
) -> dict[str, object]:
    """Dodaje do publicznego widoku wyłącznie nazwę autora."""
    return {
        **_serialize_strategy(strategy),
        "author_username": author_username,
    }


@router.get("", response_model=StrategyListResponse)
def list_strategies(
    auth: AuthContext = Depends(current_auth),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Zwraca strategie wyłącznie bieżącego właściciela."""
    strategies = db.scalars(
        select(Strategy)
        .where(Strategy.user_id == auth.user.id)
        .options(selectinload(Strategy.bets))
        .order_by(Strategy.id)
    ).all()
    return {"strategies": [_serialize_strategy(item) for item in strategies]}


@router.post("", response_model=StrategyResponse)
async def create_strategy(
    request: Request,
    auth: AuthContext = Depends(current_auth),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Tworzy strategię prywatną domyślnie po blokadzie limitu właściciela."""
    payload = await parse_request_model(request, StrategyInput)
    assert isinstance(payload, StrategyInput)
    validated_bets = _validated_strategy_bets(payload)
    user = db.execute(
        select(User).where(User.id == auth.user.id).with_for_update()
    ).scalar_one()
    count = db.scalar(
        select(func.count(Strategy.id)).where(Strategy.user_id == user.id)
    )
    if (count or 0) >= STRATEGY_LIMIT:
        db.rollback()
        raise HTTPException(status_code=409, detail="Strategy limit reached")
    strategy = Strategy(
        user_id=user.id,
        name=payload.name,
        is_public=payload.is_public,
    )
    _save_bets(strategy, validated_bets)
    db.add(strategy)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Strategy name already exists") from exc
    result = db.scalar(
        select(Strategy)
        .where(Strategy.id == strategy.id)
        .options(selectinload(Strategy.bets))
    )
    return _serialize_strategy(result)


@router.get("/public", response_model=PublicStrategyListResponse)
def list_public_strategies(
    limit: int = Query(default=50, ge=1, le=100),
    auth: AuthContext = Depends(current_auth),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Udostępnia ograniczoną listę strategii oznaczonych jako publiczne."""
    rows = db.execute(
        select(Strategy, User.username)
        .join(User, User.id == Strategy.user_id)
        .where(Strategy.is_public.is_(True))
        .options(selectinload(Strategy.bets))
        .order_by(Strategy.updated_at.desc(), Strategy.id.asc())
        .limit(limit)
    ).all()
    return {
        "strategies": [
            _serialize_public_strategy(strategy, username)
            for strategy, username in rows
        ]
    }


@router.get(
    "/public/{strategy_id}",
    response_model=PublicStrategyResponse,
)
def get_public_strategy(
    strategy_id: int,
    auth: AuthContext = Depends(current_auth),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Zwraca podgląd tylko wtedy, gdy strategia jest jawnie publiczna."""
    result = db.execute(
        select(Strategy, User.username)
        .join(User, User.id == Strategy.user_id)
        .where(Strategy.id == strategy_id, Strategy.is_public.is_(True))
        .options(selectinload(Strategy.bets))
    ).one_or_none()
    if result is None:
        raise HTTPException(status_code=404, detail="Strategy not found")
    strategy, username = result
    return _serialize_public_strategy(strategy, username)


@router.post(
    "/public/{strategy_id}/copy",
    response_model=StrategyResponse,
)
async def copy_public_strategy(
    strategy_id: int,
    request: Request,
    auth: AuthContext = Depends(current_auth),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Kopiuje publiczną strategię niezależnie i domyślnie jako prywatną."""
    payload = None
    if request.headers.get("content-type") or request.headers.get("content-length") not in (
        None,
        "0",
    ):
        payload = await parse_request_model(request, PublicStrategyCopyInput)
        assert isinstance(payload, PublicStrategyCopyInput)

    source = db.scalar(
        select(Strategy)
        .where(Strategy.id == strategy_id, Strategy.is_public.is_(True))
        .options(selectinload(Strategy.bets))
        .with_for_update()
    )
    if source is None:
        raise HTTPException(status_code=404, detail="Strategy not found")
    user = db.execute(
        select(User).where(User.id == auth.user.id).with_for_update()
    ).scalar_one()
    count = db.scalar(
        select(func.count(Strategy.id)).where(Strategy.user_id == user.id)
    )
    if (count or 0) >= STRATEGY_LIMIT:
        db.rollback()
        raise HTTPException(status_code=409, detail="Strategy limit reached")
    name = (
        payload.name
        if payload is not None and payload.name is not None
        else f"{source.name[:34]} copy"
    )
    copied = Strategy(user_id=user.id, name=name, is_public=False)
    _save_bets(
        copied,
        [
            ValidatedBet(bet.bet_type, bet.selection, bet.amount)
            for bet in source.bets
        ],
    )
    db.add(copied)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Strategy name already exists") from exc
    result = db.scalar(
        select(Strategy)
        .where(Strategy.id == copied.id)
        .options(selectinload(Strategy.bets))
    )
    return _serialize_strategy(result)


@router.get("/{strategy_id}", response_model=StrategyResponse)
def get_strategy(
    strategy_id: int,
    auth: AuthContext = Depends(current_auth),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Pobiera strategię właściciela, zwracając 404 dla cudzych danych."""
    strategy = db.scalar(
        select(Strategy)
        .where(
            Strategy.id == strategy_id,
            Strategy.user_id == auth.user.id,
        )
        .options(selectinload(Strategy.bets))
    )
    if strategy is None:
        raise HTTPException(status_code=404, detail="Strategy not found")
    return _serialize_strategy(strategy)


@router.put("/{strategy_id}", response_model=StrategyResponse)
async def replace_strategy(
    strategy_id: int,
    request: Request,
    auth: AuthContext = Depends(current_auth),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Zastępuje własną strategię; pominięta widoczność pozostaje bez zmian."""
    payload = await parse_request_model(request, StrategyUpdateInput)
    assert isinstance(payload, StrategyUpdateInput)
    validated_bets = _validated_strategy_bets(payload)
    strategy = db.scalar(
        select(Strategy)
        .where(
            Strategy.id == strategy_id,
            Strategy.user_id == auth.user.id,
        )
        .options(selectinload(Strategy.bets))
        .with_for_update()
    )
    if strategy is None:
        raise HTTPException(status_code=404, detail="Strategy not found")
    strategy.name = payload.name
    if payload.is_public is not None:
        strategy.is_public = payload.is_public
    _save_bets(strategy, validated_bets)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Strategy name already exists") from exc
    return _serialize_strategy(strategy)


@router.delete("/{strategy_id}", response_model=StatusResponse)
def delete_strategy(
    strategy_id: int,
    auth: AuthContext = Depends(current_auth),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Usuwa wyłącznie strategię właściciela."""
    strategy = db.scalar(
        select(Strategy).where(
            Strategy.id == strategy_id,
            Strategy.user_id == auth.user.id,
        )
    )
    if strategy is None:
        raise HTTPException(status_code=404, detail="Strategy not found")
    db.delete(strategy)
    db.commit()
    return {"status": "ok"}


@router.post("/{strategy_id}/play", response_model=PlayedStrategyResponse)
def play_strategy(
    strategy_id: int,
    auth: AuthContext = Depends(current_auth),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Stawia wszystkie zakłady strategii atomowo po sprawdzeniu właściciela."""
    strategy = db.scalar(
        select(Strategy)
        .where(
            Strategy.id == strategy_id,
            Strategy.user_id == auth.user.id,
        )
        .options(selectinload(Strategy.bets))
    )
    if strategy is None:
        raise HTTPException(status_code=404, detail="Strategy not found")
    validated = [
        ValidatedBet(
            bet_type=bet.bet_type,
            selection=bet.selection,
            amount=bet.amount,
        )
        for bet in strategy.bets
    ]
    created = _place_bets(db, auth.user.id, validated)
    return {"bets": [_serialize_bet(bet) for bet in created]}

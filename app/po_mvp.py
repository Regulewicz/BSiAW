from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api_models import (
    BalanceRankingResponse,
    MeResponse,
    PublicProfileResponse,
    WinRankingResponse,
)
from app.auth import current_auth
from app.db import get_db
from app.models import Bet, Round, User
from app.profile_data import me_payload, user_stats
from app.security import AuthContext

router = APIRouter(tags=["profiles", "rankings"])


@router.get("/api/rankings/balance", response_model=BalanceRankingResponse)
def balance_rankings(
    auth: AuthContext = Depends(current_auth),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Zwraca stabilnie posortowaną dziesiątkę sald bez danych prywatnych."""
    users = db.scalars(
        select(User)
        .order_by(User.balance.desc(), func.lower(User.username), User.id)
        .limit(10)
    ).all()
    return {
        "rankings": [
            {"rank": rank, "username": user.username, "balance": user.balance}
            for rank, user in enumerate(users, start=1)
        ]
    }


@router.get("/api/rankings/wins", response_model=WinRankingResponse)
def win_rankings(
    period: Literal["day", "week"] = Query(...),
    auth: AuthContext = Depends(current_auth),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Liczy dodatni wynik netto z rozliczonych zakładów w oknie UTC."""
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=24 if period == "day" else 24 * 7)
    net_winnings = func.sum(Bet.payout - Bet.amount).label("net_winnings")
    rows = db.execute(
        select(User.username, User.id, net_winnings)
        .join(Bet, Bet.user_id == User.id)
        .join(Round, Round.id == Bet.round_id)
        .where(
            Bet.payout.is_not(None),
            Round.settled_at >= cutoff,
            Round.settled_at <= now,
        )
        .group_by(User.id, User.username)
        .having(net_winnings > 0)
        .order_by(net_winnings.desc(), func.lower(User.username), User.id)
        .limit(10)
    ).all()
    return {
        "period": period,
        "rankings": [
            {
                "rank": rank,
                "username": username,
                "net_winnings": total,
            }
            for rank, (username, _user_id, total) in enumerate(rows, start=1)
        ],
    }


@router.get("/api/me", response_model=MeResponse)
def get_my_profile(
    response: Response,
    auth: AuthContext = Depends(current_auth),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Udostępnia profil właściciela z danymi bieżącej sesji bez cache."""
    response.headers["Cache-Control"] = "no-store"
    return me_payload(db, auth.user, auth.session)


@router.get("/api/profile/{username}", response_model=PublicProfileResponse)
def get_public_profile(
    username: str,
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Zwraca publiczne statystyki, pomijając e-mail i bieżące saldo."""
    user = db.scalar(
        select(User).where(func.lower(User.username) == username.casefold())
    )
    if user is None:
        raise HTTPException(status_code=404, detail="Profile not found")
    return {"username": user.username, "stats": user_stats(db, user.id)}

from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.game_config import DAILY_BONUS
from app.models import Bet, User, UserSession


def user_stats(db: Session, user_id: int) -> dict[str, int]:
    """Agreguje liczbę zakładów, największy zysk i wynik netto użytkownika."""
    bets_placed = db.scalar(
        select(func.count(Bet.id)).where(Bet.user_id == user_id)
    )
    largest_win = db.scalar(
        select(func.max(Bet.payout - Bet.amount)).where(
            Bet.user_id == user_id,
            Bet.payout > Bet.amount,
        )
    )
    net_balance = db.scalar(
        select(func.coalesce(func.sum(Bet.payout - Bet.amount), 0)).where(
            Bet.user_id == user_id,
            Bet.payout.is_not(None),
        )
    )
    return {
        "bets_placed": bets_placed or 0,
        "largest_win": largest_win or 0,
        "net_balance": net_balance or 0,
    }


def me_payload(db: Session, user: User, session: UserSession) -> dict[str, object]:
    """Składa prywatny profil z bonusem i tokenem CSRF bieżącej sesji."""
    today = datetime.now(timezone.utc).date()
    bonus_available_on = user.last_bonus_on + timedelta(days=1)
    return {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "balance": user.balance,
        "bonus": {
            "available": bonus_available_on <= today,
            "amount": DAILY_BONUS,
            "available_on": bonus_available_on if bonus_available_on > today else today,
        },
        "csrf_token": session.csrf_token,
        "stats": user_stats(db, user.id),
    }

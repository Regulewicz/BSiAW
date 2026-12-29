from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel


class ErrorResponse(BaseModel):
    detail: str | list[dict[str, object]]


class CsrfResponse(BaseModel):
    csrf_token: str


class UserSummary(BaseModel):
    id: int
    username: str
    balance: int


class SessionResponse(BaseModel):
    user: UserSummary
    csrf_token: str


class StatusResponse(BaseModel):
    status: str


class PasswordChangeResponse(StatusResponse):
    csrf_token: str


class EmailChangeResponse(StatusResponse):
    email: str
    csrf_token: str


class UserStats(BaseModel):
    bets_placed: int
    largest_win: int
    net_balance: int


class BonusStatus(BaseModel):
    available: bool
    amount: int
    available_on: date


class MeResponse(BaseModel):
    id: int
    username: str
    email: str
    balance: int
    bonus: BonusStatus
    csrf_token: str
    stats: UserStats


class PublicProfileResponse(BaseModel):
    username: str
    stats: UserStats


class BalanceRank(BaseModel):
    rank: int
    username: str
    balance: int


class BalanceRankingResponse(BaseModel):
    rankings: list[BalanceRank]


class WinRank(BaseModel):
    rank: int
    username: str
    net_winnings: int


class WinRankingResponse(BaseModel):
    period: Literal["day", "week"]
    rankings: list[WinRank]


class BetResponse(BaseModel):
    id: int
    round_id: int
    bet_type: str
    selection: int | list[int] | None
    amount: int
    payout: int | None
    created_at: datetime


class BetsResponse(BaseModel):
    bets: list[BetResponse]


class BonusResponse(BaseModel):
    balance: int
    bonus: int


class RoundResponse(BaseModel):
    id: int
    status: str
    winning_number: int | None
    created_at: datetime
    betting_ends_at: datetime
    settled_at: datetime | None
    result_visible_until: datetime | None


class MessageResponse(BaseModel):
    id: int
    user_id: int | None
    username: str | None
    round_id: int | None
    body: str
    deleted: bool
    created_at: datetime
    edited_at: datetime | None
    deleted_at: datetime | None


class MessageHistoryResponse(BaseModel):
    messages: list[MessageResponse]
    next_before_id: int | None


class StrategyBetResponse(BaseModel):
    bet_type: str
    selection: int | list[int] | None
    amount: int
    position: int


class StrategyResponse(BaseModel):
    id: int
    name: str
    is_public: bool
    bets: list[StrategyBetResponse]
    created_at: datetime
    updated_at: datetime


class StrategyListResponse(BaseModel):
    strategies: list[StrategyResponse]


class PublicStrategyResponse(StrategyResponse):
    author_username: str


class PublicStrategyListResponse(BaseModel):
    strategies: list[PublicStrategyResponse]


class PlayedStrategyResponse(BaseModel):
    bets: list[BetResponse]


class HealthResponse(BaseModel):
    status: str


REQUEST_MODELS = {
    ("/api/auth/register", "post"): "RegisterInput",
    ("/api/auth/login", "post"): "LoginInput",
    ("/api/auth/password", "post"): "PasswordChangeInput",
    ("/api/auth/email", "post"): "EmailChangeInput",
    ("/api/bets", "post"): "BetInput",
    ("/api/strategies", "post"): "StrategyInput",
    ("/api/strategies/{strategy_id}", "put"): "StrategyUpdateInput",
    ("/api/strategies/public/{strategy_id}/copy", "post"): "PublicStrategyCopyInput",
    ("/api/messages", "post"): "MessageInput",
    ("/api/messages/{message_id}", "patch"): "MessageInput",
    ("/api/chat/messages", "post"): "MessageInput",
    ("/api/chat/messages/{message_id}", "patch"): "MessageInput",
}

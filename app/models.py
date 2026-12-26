from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Identity,
    Index,
    LargeBinary,
    MetaData,
    SmallInteger,
    String,
    UniqueConstraint,
    func,
    literal_column,
)
from sqlalchemy.dialects.postgresql import INET, TIMESTAMP
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

# NULL needs explicit handling: a CHECK that evaluates to NULL passes
SELECTION_MATCHES_TYPE = """CASE
    WHEN bet_type = 'straight' THEN selection IS NOT NULL AND selection BETWEEN 0 AND 36
    WHEN bet_type = 'split' THEN selection IS NOT NULL AND selection BETWEEN 1 AND 1332
    WHEN bet_type = 'street' THEN selection IS NOT NULL AND selection BETWEEN 1 AND 12
    WHEN bet_type = 'corner' THEN selection IS NOT NULL AND selection BETWEEN 1 AND 22
    WHEN bet_type = 'six_line' THEN selection IS NOT NULL AND selection BETWEEN 1 AND 11
    WHEN bet_type IN ('dozen', 'column') THEN selection IS NOT NULL AND selection BETWEEN 1 AND 3
    WHEN bet_type IN ('red', 'black', 'even', 'odd', 'low', 'high') THEN selection IS NULL
    ELSE false
END"""


class Base(DeclarativeBase):
    # Predictable constraint names, so later migrations can refer to them
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )
    type_annotation_map = {
        int: BigInteger,
        datetime: TIMESTAMP(timezone=True),
    }


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("username ~ '^[A-Za-z0-9_]{3,20}$'", name="username_format"),
        # Bot messages are shown as "system", so nobody may take that name
        CheckConstraint("lower(username) <> 'system'", name="username_reserved"),
        CheckConstraint("balance >= 0", name="balance_not_negative"),
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    username: Mapped[str] = mapped_column(String(20))
    email: Mapped[str] = mapped_column(String(254))
    password_hash: Mapped[str] = mapped_column(String(255))
    balance: Mapped[int] = mapped_column(server_default="500")
    # Set to the registration date, so the first bonus comes the day after
    last_bonus_on: Mapped[date]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


# Unique regardless of letter case
Index("uq_users_username_lower", func.lower(User.username), unique=True)
Index("uq_users_email_lower", func.lower(User.email), unique=True)


class UserSession(Base):
    """Login session. The cookie holds the token, the database only its SHA-256."""

    __tablename__ = "sessions"
    __table_args__ = (
        CheckConstraint("octet_length(token_hash) = 32", name="token_hash_length"),
        CheckConstraint("expires_at > created_at", name="expires_after_creation"),
    )

    token_hash: Mapped[bytes] = mapped_column(LargeBinary, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    csrf_token: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(server_default=func.now())
    expires_at: Mapped[datetime]

    user: Mapped[User] = relationship()


class LoginFailure(Base):
    """Failed login attempts, counted per username and per IP."""

    __tablename__ = "login_failures"
    __table_args__ = (
        Index(None, "username_key", "attempted_at"),
        Index(None, "ip", "attempted_at"),
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    # Lowercase name as typed. Not a foreign key: unknown names are limited too,
    # otherwise the 429 response would reveal which accounts exist
    username_key: Mapped[str] = mapped_column(String(20))
    ip: Mapped[str] = mapped_column(INET)
    attempted_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Round(Base):
    __tablename__ = "rounds"
    __table_args__ = (
        CheckConstraint("status IN ('betting', 'closed', 'settled')", name="status"),
        CheckConstraint("winning_number BETWEEN 0 AND 36", name="winning_number"),
        CheckConstraint(
            "(status = 'settled') = (winning_number IS NOT NULL)",
            name="number_when_settled",
        ),
        CheckConstraint(
            "(status = 'settled') = (settled_at IS NOT NULL)",
            name="time_when_settled",
        ),
        # One shared table: at most one round may be in progress
        Index(
            "uq_rounds_one_active",
            literal_column("(true)"),
            unique=True,
            postgresql_where=literal_column("status <> 'settled'"),
        ),
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    status: Mapped[str] = mapped_column(String(10), server_default="betting")
    winning_number: Mapped[int | None] = mapped_column(SmallInteger)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    betting_ends_at: Mapped[datetime]
    settled_at: Mapped[datetime | None]


class Bet(Base):
    __tablename__ = "bets"
    __table_args__ = (
        CheckConstraint(SELECTION_MATCHES_TYPE, name="selection"),
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint("payout >= 0", name="payout_not_negative"),
        Index(None, "user_id", "id"),
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    round_id: Mapped[int] = mapped_column(ForeignKey("rounds.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    bet_type: Mapped[str] = mapped_column(String(10))
    selection: Mapped[int | None] = mapped_column(SmallInteger)
    amount: Mapped[int]
    # Includes the returned stake; NULL = not settled yet, 0 = lost
    payout: Mapped[int | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())

    round: Mapped[Round] = relationship()
    user: Mapped[User] = relationship()


class Message(Base):
    """Chat message. Bot messages have a round and no author."""

    __tablename__ = "messages"
    __table_args__ = (
        CheckConstraint(r"body ~ '\S'", name="body_not_blank"),
        CheckConstraint(
            "(user_id IS NULL) = (round_id IS NOT NULL)", name="author_or_round"
        ),
        CheckConstraint(
            "user_id IS NOT NULL OR (edited_at IS NULL AND deleted_at IS NULL)",
            name="bot_message_unchanged",
        ),
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    # Unique: one bot message per round
    round_id: Mapped[int | None] = mapped_column(ForeignKey("rounds.id"), unique=True)
    body: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    edited_at: Mapped[datetime | None]
    deleted_at: Mapped[datetime | None]

    user: Mapped[User | None] = relationship()


class Strategy(Base):
    __tablename__ = "strategies"
    __table_args__ = (
        CheckConstraint(r"name ~ '\S'", name="name_not_blank"),
        UniqueConstraint("user_id", "name"),
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(40))
    is_public: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        server_default=func.now(), onupdate=func.now()
    )

    bets: Mapped[list["StrategyBet"]] = relationship(
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="StrategyBet.position",
    )


class StrategyBet(Base):
    __tablename__ = "strategy_bets"
    __table_args__ = (
        # Together with the primary key: at most 10 bets per strategy
        CheckConstraint("position BETWEEN 1 AND 10", name="position"),
        CheckConstraint(SELECTION_MATCHES_TYPE, name="selection"),
        CheckConstraint("amount > 0", name="amount_positive"),
    )

    strategy_id: Mapped[int] = mapped_column(
        ForeignKey("strategies.id", ondelete="CASCADE"), primary_key=True
    )
    position: Mapped[int] = mapped_column(
        SmallInteger, primary_key=True, autoincrement=False
    )
    bet_type: Mapped[str] = mapped_column(String(10))
    selection: Mapped[int | None] = mapped_column(SmallInteger)
    amount: Mapped[int]

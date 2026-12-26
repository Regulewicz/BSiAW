"""Support layout bets and narrow application privileges.

Revision ID: 0002
Revises: 0001
"""
from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

BET_SELECTION_CHECK = """CASE
    WHEN bet_type = 'straight' THEN selection IS NOT NULL AND selection BETWEEN 0 AND 36
    WHEN bet_type = 'split' THEN selection IS NOT NULL AND selection BETWEEN 1 AND 1332
    WHEN bet_type = 'street' THEN selection IS NOT NULL AND selection BETWEEN 1 AND 12
    WHEN bet_type = 'corner' THEN selection IS NOT NULL AND selection BETWEEN 1 AND 22
    WHEN bet_type = 'six_line' THEN selection IS NOT NULL AND selection BETWEEN 1 AND 11
    WHEN bet_type IN ('dozen', 'column') THEN selection IS NOT NULL AND selection BETWEEN 1 AND 3
    WHEN bet_type IN ('red', 'black', 'even', 'odd', 'low', 'high') THEN selection IS NULL
    ELSE false
END"""

APP_TABLES = (
    "public.users",
    "public.sessions",
    "public.login_failures",
    "public.rounds",
    "public.bets",
    "public.messages",
    "public.strategies",
    "public.strategy_bets",
)


def upgrade() -> None:
    """Rozszerza walidację pól układowych i ogranicza uprawnienia roli aplikacji."""
    op.drop_constraint(op.f("ck_bets_selection"), "bets", type_="check")
    op.create_check_constraint(
        op.f("ck_bets_selection"), "bets", BET_SELECTION_CHECK
    )
    op.drop_constraint(
        op.f("ck_strategy_bets_selection"), "strategy_bets", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_strategy_bets_selection"), "strategy_bets", BET_SELECTION_CHECK
    )

    op.execute(
        sa.schema.DDL(
            "ALTER DEFAULT PRIVILEGES FOR ROLE ruletka_owner IN SCHEMA public "
            "REVOKE UPDATE ON TABLES FROM ruletka_app"
        )
    )
    op.execute(sa.schema.DDL(f"GRANT UPDATE ON TABLE {', '.join(APP_TABLES)} TO ruletka_app"))
    op.execute(
        sa.schema.DDL(
            "REVOKE UPDATE ON TABLE public.alembic_version FROM ruletka_app"
        )
    )


def downgrade() -> None:
    """Przywraca wcześniejsze ograniczenia zakładów i uprawnienia migracji."""
    op.execute(
        sa.schema.DDL(
            "ALTER DEFAULT PRIVILEGES FOR ROLE ruletka_owner IN SCHEMA public "
            "GRANT UPDATE ON TABLES TO ruletka_app"
        )
    )
    op.execute(sa.schema.DDL(f"GRANT UPDATE ON TABLE {', '.join(APP_TABLES)} TO ruletka_app"))
    op.execute(
        sa.schema.DDL(
            "GRANT UPDATE ON TABLE public.alembic_version TO ruletka_app"
        )
    )
    op.drop_constraint(op.f("ck_bets_selection"), "bets", type_="check")
    op.create_check_constraint(
        op.f("ck_bets_selection"),
        "bets",
        """CASE
            WHEN bet_type = 'straight' THEN selection IS NOT NULL AND selection BETWEEN 0 AND 36
            WHEN bet_type IN ('dozen', 'column') THEN selection IS NOT NULL AND selection BETWEEN 1 AND 3
            WHEN bet_type IN ('red', 'black', 'even', 'odd', 'low', 'high') THEN selection IS NULL
            ELSE false
        END""",
    )
    op.drop_constraint(
        op.f("ck_strategy_bets_selection"), "strategy_bets", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_strategy_bets_selection"),
        "strategy_bets",
        """CASE
            WHEN bet_type = 'straight' THEN selection IS NOT NULL AND selection BETWEEN 0 AND 36
            WHEN bet_type IN ('dozen', 'column') THEN selection IS NOT NULL AND selection BETWEEN 1 AND 3
            WHEN bet_type IN ('red', 'black', 'even', 'odd', 'low', 'high') THEN selection IS NULL
            ELSE false
        END""",
    )

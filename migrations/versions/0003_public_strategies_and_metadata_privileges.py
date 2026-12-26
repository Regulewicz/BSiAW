"""Add strategy visibility and restrict Alembic metadata access.

Revision ID: 0003
Revises: 0002
"""
from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

APPLICATION_TABLES = (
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
    """Dodaje prywatną domyślnie widoczność strategii i odbiera dostęp Alembicowi."""
    op.add_column(
        "strategies",
        sa.Column(
            "is_public",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    op.execute(
        sa.schema.DDL(
            "ALTER DEFAULT PRIVILEGES FOR ROLE ruletka_owner IN SCHEMA public "
            "REVOKE ALL ON TABLES FROM ruletka_app"
        )
    )
    op.execute(
        sa.schema.DDL(
            f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE "
            f"{', '.join(APPLICATION_TABLES)} TO ruletka_app"
        )
    )
    op.execute(
        sa.schema.DDL(
            "REVOKE ALL PRIVILEGES ON TABLE public.alembic_version FROM ruletka_app"
        )
    )


def downgrade() -> None:
    """Usuwa widoczność strategii i odtwarza bazowe uprawnienia schematu."""
    op.execute(
        sa.schema.DDL(
            "ALTER DEFAULT PRIVILEGES FOR ROLE ruletka_owner IN SCHEMA public "
            "GRANT SELECT, INSERT, DELETE ON TABLES TO ruletka_app"
        )
    )
    op.drop_column("strategies", "is_public")

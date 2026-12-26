"""initial schema

Revision ID: 0001
Revises:
Create Date: 2026-12-23 15:53:54.303180
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0001'
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Tworzy podstawowy schemat kont, rund, zakładów, czatu i strategii."""
    op.create_table('login_failures',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('username_key', sa.String(length=20), nullable=False),
    sa.Column('ip', postgresql.INET(), nullable=False),
    sa.Column('attempted_at', postgresql.TIMESTAMP(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_login_failures'))
    )
    op.create_index(op.f('ix_login_failures_ip_attempted_at'), 'login_failures', ['ip', 'attempted_at'], unique=False)
    op.create_index(op.f('ix_login_failures_username_key_attempted_at'), 'login_failures', ['username_key', 'attempted_at'], unique=False)
    op.create_table('rounds',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('status', sa.String(length=10), server_default='betting', nullable=False),
    sa.Column('winning_number', sa.SmallInteger(), nullable=True),
    sa.Column('created_at', postgresql.TIMESTAMP(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('betting_ends_at', postgresql.TIMESTAMP(timezone=True), nullable=False),
    sa.Column('settled_at', postgresql.TIMESTAMP(timezone=True), nullable=True),
    sa.CheckConstraint("(status = 'settled') = (settled_at IS NOT NULL)", name=op.f('ck_rounds_time_when_settled')),
    sa.CheckConstraint("(status = 'settled') = (winning_number IS NOT NULL)", name=op.f('ck_rounds_number_when_settled')),
    sa.CheckConstraint("status IN ('betting', 'closed', 'settled')", name=op.f('ck_rounds_status')),
    sa.CheckConstraint('winning_number BETWEEN 0 AND 36', name=op.f('ck_rounds_winning_number')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_rounds'))
    )
    op.create_index('uq_rounds_one_active', 'rounds', [sa.literal_column('(true)')], unique=True, postgresql_where=sa.text("status <> 'settled'"))
    op.create_table('users',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('username', sa.String(length=20), nullable=False),
    sa.Column('email', sa.String(length=254), nullable=False),
    sa.Column('password_hash', sa.String(length=255), nullable=False),
    sa.Column('balance', sa.BigInteger(), server_default='500', nullable=False),
    sa.Column('last_bonus_on', sa.Date(), nullable=False),
    sa.Column('created_at', postgresql.TIMESTAMP(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("lower(username) <> 'system'", name=op.f('ck_users_username_reserved')),
    sa.CheckConstraint("username ~ '^[A-Za-z0-9_]{3,20}$'", name=op.f('ck_users_username_format')),
    sa.CheckConstraint('balance >= 0', name=op.f('ck_users_balance_not_negative')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_users'))
    )
    op.create_index('uq_users_email_lower', 'users', [sa.literal_column('lower(email)')], unique=True)
    op.create_index('uq_users_username_lower', 'users', [sa.literal_column('lower(username)')], unique=True)
    op.create_table('bets',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('round_id', sa.BigInteger(), nullable=False),
    sa.Column('user_id', sa.BigInteger(), nullable=False),
    sa.Column('bet_type', sa.String(length=10), nullable=False),
    sa.Column('selection', sa.SmallInteger(), nullable=True),
    sa.Column('amount', sa.BigInteger(), nullable=False),
    sa.Column('payout', sa.BigInteger(), nullable=True),
    sa.Column('created_at', postgresql.TIMESTAMP(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("CASE\n    WHEN bet_type = 'straight' THEN selection IS NOT NULL AND selection BETWEEN 0 AND 36\n    WHEN bet_type IN ('dozen', 'column') THEN selection IS NOT NULL AND selection BETWEEN 1 AND 3\n    WHEN bet_type IN ('red', 'black', 'even', 'odd', 'low', 'high') THEN selection IS NULL\n    ELSE false\nEND", name=op.f('ck_bets_selection')),
    sa.CheckConstraint('amount > 0', name=op.f('ck_bets_amount_positive')),
    sa.CheckConstraint('payout >= 0', name=op.f('ck_bets_payout_not_negative')),
    sa.ForeignKeyConstraint(['round_id'], ['rounds.id'], name=op.f('fk_bets_round_id_rounds')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_bets_user_id_users')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_bets'))
    )
    op.create_index(op.f('ix_bets_round_id'), 'bets', ['round_id'], unique=False)
    op.create_index(op.f('ix_bets_user_id_id'), 'bets', ['user_id', 'id'], unique=False)
    op.create_table('messages',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('user_id', sa.BigInteger(), nullable=True),
    sa.Column('round_id', sa.BigInteger(), nullable=True),
    sa.Column('body', sa.String(length=500), nullable=False),
    sa.Column('created_at', postgresql.TIMESTAMP(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('edited_at', postgresql.TIMESTAMP(timezone=True), nullable=True),
    sa.Column('deleted_at', postgresql.TIMESTAMP(timezone=True), nullable=True),
    sa.CheckConstraint("body ~ '\\S'", name=op.f('ck_messages_body_not_blank')),
    sa.CheckConstraint('(user_id IS NULL) = (round_id IS NOT NULL)', name=op.f('ck_messages_author_or_round')),
    sa.CheckConstraint('user_id IS NOT NULL OR (edited_at IS NULL AND deleted_at IS NULL)', name=op.f('ck_messages_bot_message_unchanged')),
    sa.ForeignKeyConstraint(['round_id'], ['rounds.id'], name=op.f('fk_messages_round_id_rounds')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_messages_user_id_users')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_messages')),
    sa.UniqueConstraint('round_id', name=op.f('uq_messages_round_id'))
    )
    op.create_table('sessions',
    sa.Column('token_hash', sa.LargeBinary(), nullable=False),
    sa.Column('user_id', sa.BigInteger(), nullable=False),
    sa.Column('csrf_token', sa.String(length=64), nullable=False),
    sa.Column('created_at', postgresql.TIMESTAMP(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('last_seen_at', postgresql.TIMESTAMP(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('expires_at', postgresql.TIMESTAMP(timezone=True), nullable=False),
    sa.CheckConstraint('expires_at > created_at', name=op.f('ck_sessions_expires_after_creation')),
    sa.CheckConstraint('octet_length(token_hash) = 32', name=op.f('ck_sessions_token_hash_length')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_sessions_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('token_hash', name=op.f('pk_sessions'))
    )
    op.create_index(op.f('ix_sessions_user_id'), 'sessions', ['user_id'], unique=False)
    op.create_table('strategies',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('user_id', sa.BigInteger(), nullable=False),
    sa.Column('name', sa.String(length=40), nullable=False),
    sa.Column('created_at', postgresql.TIMESTAMP(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', postgresql.TIMESTAMP(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("name ~ '\\S'", name=op.f('ck_strategies_name_not_blank')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_strategies_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_strategies')),
    sa.UniqueConstraint('user_id', 'name', name=op.f('uq_strategies_user_id_name'))
    )
    op.create_table('strategy_bets',
    sa.Column('strategy_id', sa.BigInteger(), nullable=False),
    sa.Column('position', sa.SmallInteger(), autoincrement=False, nullable=False),
    sa.Column('bet_type', sa.String(length=10), nullable=False),
    sa.Column('selection', sa.SmallInteger(), nullable=True),
    sa.Column('amount', sa.BigInteger(), nullable=False),
    sa.CheckConstraint("CASE\n    WHEN bet_type = 'straight' THEN selection IS NOT NULL AND selection BETWEEN 0 AND 36\n    WHEN bet_type IN ('dozen', 'column') THEN selection IS NOT NULL AND selection BETWEEN 1 AND 3\n    WHEN bet_type IN ('red', 'black', 'even', 'odd', 'low', 'high') THEN selection IS NULL\n    ELSE false\nEND", name=op.f('ck_strategy_bets_selection')),
    sa.CheckConstraint('amount > 0', name=op.f('ck_strategy_bets_amount_positive')),
    sa.CheckConstraint('position BETWEEN 1 AND 10', name=op.f('ck_strategy_bets_position')),
    sa.ForeignKeyConstraint(['strategy_id'], ['strategies.id'], name=op.f('fk_strategy_bets_strategy_id_strategies'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('strategy_id', 'position', name=op.f('pk_strategy_bets'))
    )


def downgrade() -> None:
    """Usuwa obiekty schematu początkowego w kolejności zgodnej z FK."""
    op.drop_table('strategy_bets')
    op.drop_table('strategies')
    op.drop_index(op.f('ix_sessions_user_id'), table_name='sessions')
    op.drop_table('sessions')
    op.drop_table('messages')
    op.drop_index(op.f('ix_bets_user_id_id'), table_name='bets')
    op.drop_index(op.f('ix_bets_round_id'), table_name='bets')
    op.drop_table('bets')
    op.drop_index('uq_users_username_lower', table_name='users')
    op.drop_index('uq_users_email_lower', table_name='users')
    op.drop_table('users')
    op.drop_index('uq_rounds_one_active', table_name='rounds', postgresql_where=sa.text("status <> 'settled'"))
    op.drop_table('rounds')
    op.drop_index(op.f('ix_login_failures_username_key_attempted_at'), table_name='login_failures')
    op.drop_index(op.f('ix_login_failures_ip_attempted_at'), table_name='login_failures')
    op.drop_table('login_failures')

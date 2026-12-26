# Database schema

PostgreSQL 17. The tables are defined in [app/models.py](../app/models.py) and created by the migrations in [migrations/versions](../migrations/versions).

## Diagram

```mermaid
erDiagram
    users ||--o{ sessions : "logs in"
    users ||--o{ bets : places
    users |o--o{ messages : writes
    users ||--o{ strategies : owns
    rounds ||--o{ bets : contains
    rounds |o--o| messages : "bot message"
    strategies ||--o{ strategy_bets : contains

    users {
        bigint id PK
        varchar(20) username UK
        varchar(254) email UK
        varchar(255) password_hash
        bigint balance
        date last_bonus_on
        timestamptz created_at
    }
    sessions {
        bytea token_hash PK
        bigint user_id FK
        varchar(64) csrf_token
        timestamptz created_at
        timestamptz last_seen_at
        timestamptz expires_at
    }
    login_failures {
        bigint id PK
        varchar(20) username_key
        inet ip
        timestamptz attempted_at
    }
    rounds {
        bigint id PK
        varchar(10) status
        smallint winning_number
        timestamptz created_at
        timestamptz betting_ends_at
        timestamptz settled_at
    }
    bets {
        bigint id PK
        bigint round_id FK
        bigint user_id FK
        varchar(10) bet_type
        smallint selection
        bigint amount
        bigint payout
        timestamptz created_at
    }
    messages {
        bigint id PK
        bigint user_id FK
        bigint round_id FK, UK
        varchar(500) body
        timestamptz created_at
        timestamptz edited_at
        timestamptz deleted_at
    }
    strategies {
        bigint id PK
        bigint user_id FK
        varchar(40) name
        timestamptz created_at
        timestamptz updated_at
    }
    strategy_bets {
        bigint strategy_id PK, FK
        smallint position PK
        varchar(10) bet_type
        smallint selection
        bigint amount
    }
```

`login_failures` is deliberately not linked to any table.

## Tables

### users

Player accounts and their chip balance.

| Column | Type | NULL | Default | Description |
|---|---|---|---|---|
| `id` | bigint | no | generated | Primary key |
| `username` | varchar(20) | no |  | Unique ignoring case; 3–20 letters, digits or `_`; `system` is reserved |
| `email` | varchar(254) | no |  | Unique ignoring case |
| `password_hash` | varchar(255) | no |  | Argon2id hash, never the password |
| `balance` | bigint | no | `500` | Chips; never below 0 |
| `last_bonus_on` | date | no |  | Date of the last daily bonus; set to the registration date at sign-up |
| `created_at` | timestamptz | no | `now()` |  |

### sessions

Logged-in sessions. Logging out deletes the row.

| Column | Type | NULL | Default | Description |
|---|---|---|---|---|
| `token_hash` | bytea | no |  | Primary key. SHA-256 of the cookie token, exactly 32 bytes |
| `user_id` | bigint | no |  | → `users.id`, deleted with it |
| `csrf_token` | varchar(64) | no |  | CSRF token tied to this session |
| `created_at` | timestamptz | no | `now()` |  |
| `last_seen_at` | timestamptz | no | `now()` | For the 30-minute inactivity limit |
| `expires_at` | timestamptz | no |  | For the 12-hour limit; must be after `created_at` |

### login_failures

Failed logins, counted for the limit of 5 per 15 minutes.

| Column | Type | NULL | Default | Description |
|---|---|---|---|---|
| `id` | bigint | no | generated | Primary key |
| `username_key` | varchar(20) | no |  | Lowercase name as typed. Not a foreign key, because unknown names are limited too |
| `ip` | inet | no |  | Client address, IPv4 or IPv6 |
| `attempted_at` | timestamptz | no | `now()` |  |

### rounds

Rounds of the shared table. Only one may be unsettled at a time.

| Column | Type | NULL | Default | Description |
|---|---|---|---|---|
| `id` | bigint | no | generated | Primary key |
| `status` | varchar(10) | no | `betting` | `betting` → `closed` → `settled` |
| `winning_number` | smallint | yes |  | 0–36; set only when settled |
| `created_at` | timestamptz | no | `now()` |  |
| `betting_ends_at` | timestamptz | no |  | Bets are rejected after this time |
| `settled_at` | timestamptz | yes |  | Set only when settled |

### bets

Bets placed by players.

| Column | Type | NULL | Default | Description |
|---|---|---|---|---|
| `id` | bigint | no | generated | Primary key |
| `round_id` | bigint | no |  | → `rounds.id` |
| `user_id` | bigint | no |  | → `users.id` |
| `bet_type` | varchar(10) | no |  | See [Bet types](#bet-types) |
| `selection` | smallint | yes |  | See [Bet types](#bet-types) |
| `amount` | bigint | no |  | Stake; greater than 0 |
| `payout` | bigint | yes |  | Includes the returned stake. NULL = not settled, 0 = lost |
| `created_at` | timestamptz | no | `now()` |  |

### messages

Table chat. A message has either an author (player) or a round (bot), never both.

| Column | Type | NULL | Default | Description |
|---|---|---|---|---|
| `id` | bigint | no | generated | Primary key |
| `user_id` | bigint | yes |  | → `users.id`. Author; NULL for bot messages |
| `round_id` | bigint | yes |  | → `rounds.id`. Only for bot messages; unique, so one per round |
| `body` | varchar(500) | no |  | 1–500 characters, not blank |
| `created_at` | timestamptz | no | `now()` |  |
| `edited_at` | timestamptz | yes |  | Set when edited; always NULL for bot messages |
| `deleted_at` | timestamptz | yes |  | Soft delete; always NULL for bot messages |

### strategies

Named sets of bets saved by a player.

| Column | Type | NULL | Default | Description |
|---|---|---|---|---|
| `id` | bigint | no | generated | Primary key |
| `user_id` | bigint | no |  | → `users.id`, deleted with it |
| `name` | varchar(40) | no |  | 1–40 characters, not blank; unique per player |
| `created_at` | timestamptz | no | `now()` |  |
| `updated_at` | timestamptz | no | `now()` |  |

### strategy_bets

Bets inside a strategy, at most 10.

| Column | Type | NULL | Default | Description |
|---|---|---|---|---|
| `strategy_id` | bigint | no |  | Part of the primary key. → `strategies.id`, deleted with it |
| `position` | smallint | no |  | Part of the primary key. 1–10, order within the strategy |
| `bet_type` | varchar(10) | no |  | See [Bet types](#bet-types) |
| `selection` | smallint | yes |  | See [Bet types](#bet-types) |
| `amount` | bigint | no |  | Stake; greater than 0 |

## Bet types

The database rejects any other combination.

| `bet_type` | `selection` |
|---|---|
| `straight` | 0–36, the number |
| `dozen`, `column` | 1–3 |
| `red`, `black`, `even`, `odd`, `low`, `high` | NULL |

## Indexes

Besides primary keys and unique constraints:

| Index | Purpose |
|---|---|
| `uq_users_username_lower` | Unique nick, ignoring case |
| `uq_users_email_lower` | Unique e-mail, ignoring case |
| `ix_sessions_user_id` | Delete a player's other sessions after a password change |
| `ix_login_failures_username_key_attempted_at` | Count recent failures per name |
| `ix_login_failures_ip_attempted_at` | Count recent failures per IP |
| `uq_rounds_one_active` | At most one unsettled round |
| `ix_bets_round_id` | Settle a round |
| `ix_bets_user_id_id` | A player's bet history, newest first |

## Rules the application must enforce

The database cannot check these on its own:

- **Placing a bet:** in one transaction, lock the round (`FOR SHARE`), check its status and deadline, lock the player (`FOR UPDATE`), then insert the bet and deduct the stake.
- **Settling a round:** save the number, payouts, balances and bot message in one transaction.
- **Ownership:** players may change only their own messages and strategies.
- **Strategy limit:** at most 10 per player; lock the player's row before counting.
- **Session expiry and login limits:** the tables store the times; the application compares them.

## Database roles

| Role | Used by | Rights |
|---|---|---|
| `ruletka_owner` | Migrations | Owns the schema |
| `ruletka_app` | Application | SELECT, INSERT, UPDATE, DELETE only |

Names are set in `.env`; the roles are created by [db/init/01-roles.sql](../db/init/01-roles.sql).

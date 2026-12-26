# Frontend API contract

The HTTP API is served by the FastAPI application. JSON is the canonical request
format. `GET /openapi.json` is available only outside production and describes
the HTTP request/response models, session cookie, CSRF header, and documented
error responses. The WebSocket protocol is documented below because OpenAPI
does not describe it.

## Session, authentication, and CSRF

| Method and path | Access | Request | Success |
|---|---|---|---|
| `GET /csrf` | Public; also refreshes an authenticated session token | — | `{csrf_token}` |
| `POST /api/auth/register` | Pre-session CSRF | `{username, email, password}` | `{user: {id, username, balance}, csrf_token}` |
| `POST /api/auth/login` | Pre-session CSRF | `{username, password}` | Same session response as registration |
| `POST /api/auth/logout` | Session + CSRF | — | `{status: "ok"}` |
| `POST /api/auth/password` | Session + CSRF | `{current_password, new_password}` | `{status, csrf_token}` |
| `POST /api/auth/email` | Session + CSRF | `{current_password, email}` | `{status, email, csrf_token}` |
| `GET /api/me` | Session | — | Own profile, email, current balance, bonus status, CSRF token, and statistics |
| `GET /api/auth/me` | Session; compatibility alias | — | Same response as `/api/me` |

Send `X-CSRF-Token` on every mutating HTTP request. Fetch it from `GET /csrf`;
register/login use the pre-session cookie established by that endpoint. Form
encoded requests may send `csrf_token` as a form field instead. Session state is
held in the HttpOnly `ruletka_session` cookie. The own-profile responses set
`Cache-Control: no-store`.

Authentication errors use `401`; missing/invalid CSRF uses `403`; invalid input
uses `422`. Register and email conflicts use `409`; incorrect current password
uses `400`; login throttling uses `429`.

## Game and rankings

| Method and path | Access | Request | Success |
|---|---|---|---|
| `GET /api/round` | Public | — | Current round state |
| `POST /api/bets` | Session + CSRF | `{bet_type, selection, amount}` | `{bets: [...]}` |
| `GET /api/bets/me` | Session | — | `{bets: [...]}` for the current user |
| `POST /api/bonus` | Session + CSRF | — | `{balance, bonus}` |
| `GET /api/rankings/balance` | Session | — | Top 10 `{rank, username, balance}` |
| `GET /api/rankings/wins?period=day|week` | Session | — | Top 10 positive net winnings in the rolling UTC period |

Bet selection is a number for straight/dozen/column, a list of board numbers for
split/street/corner/six-line, and null for even-money bets. Insufficient balance
or invalid betting phase returns `400` or `409`, respectively.

## Profiles

`GET /api/profile/{username}` is public and returns `{username, stats}` only.
Statistics include placed-bet count, largest settled winning profit, and net
settled profit. It never includes email or current balance.

## Chat

| Method and path | Access | Request | Success |
|---|---|---|---|
| `GET /api/chat/messages?limit=100&before_id=...` | Session | Bounded page, `limit` 1–100 | `{messages, next_before_id}` |
| `POST /api/chat/messages` | Session + CSRF | `{body}` | Message |
| `PATCH /api/chat/messages/{message_id}` | Session + CSRF | `{body}` | Edited message |
| `DELETE /api/chat/messages/{message_id}` | Session + CSRF | — | Deleted tombstone |

The older `/api/messages` GET/POST/PATCH/DELETE paths remain compatibility
aliases. History is ordered oldest-to-newest within each page. A deleted message
is represented as `body: "[deleted]"`; its original content is never included
in HTTP or WebSocket output. Missing or another user's messages return `404`;
system messages cannot be changed and return `403`.

## Strategies

All strategy routes require a session; mutations also require CSRF.

| Method and path | Request | Success |
|---|---|---|
| `GET /api/strategies` | — | Current user's strategies |
| `POST /api/strategies` | `{name, bets, is_public?}` | Created private-by-default strategy |
| `GET /api/strategies/{strategy_id}` | — | Own strategy |
| `PUT /api/strategies/{strategy_id}` | `{name, bets, is_public?}` | Replaced own strategy; omitted visibility is preserved |
| `DELETE /api/strategies/{strategy_id}` | — | `{status: "ok"}` |
| `POST /api/strategies/{strategy_id}/play` | — | `{bets: [...]}` placed atomically |
| `GET /api/strategies/public?limit=50` | — | Public strategies with author username |
| `GET /api/strategies/public/{strategy_id}` | — | Public preview |
| `POST /api/strategies/public/{strategy_id}/copy` | Optional `{name}` | Independent private copy |

Strategies contain 1–10 validated bets. The owner may keep at most 10. Private
strategies are not discoverable; any other user's private or public strategy
returns `404` on owner-only GET/PUT/DELETE/play routes.

## CORS and WebSockets

In development, `CORS_ALLOWED_ORIGINS` is a comma-separated allowlist defaulting
to `http://localhost:5173,http://127.0.0.1:5173`. Credentials are enabled only
for those explicit origins. Production disables this development CORS policy;
same-origin HTTP needs no CORS. WebSocket origins accept the same configured
frontend origins plus explicitly configured `WS_ALLOWED_ORIGINS`; same-origin
connections are also accepted. No WebSocket token query parameter is supported.

Connect to `/ws/game` or `/ws/chat` using the session cookie and an allowed
`Origin`. Unauthenticated, expired, wrong-origin, query-token, or invalid-chat
CSRF connections close with code `1008`. Live connections revalidate the session.

`/ws/game` events:

```json
{"type":"round","round":{"id":53,"number":53,"phase":"betting","time_remaining":18,"winning_number":null}}
{"type":"balance.updated","round_id":53,"balance":725}
```

`round` is sent with current state and refreshed during the round. `phase` is
`betting` or `result`; `time_remaining` is seconds. A winner's
`balance.updated` is sent only to that user's game socket and only after the
five-second result-display window, so the wheel result can be shown first.

`/ws/chat` first sends `{"type":"history","messages":[...]}`. Client actions are
JSON objects with `action` (`create`, `edit`, or `delete`), `csrf_token`, and the
required `body`/`message_id`. Server events are:

```json
{"type":"chat.created","message":{"id":1,"body":"hello","deleted":false}}
{"type":"chat.edited","message":{"id":1,"body":"hello (edytowano)","deleted":false}}
{"type":"chat.deleted","message":{"id":1,"body":"[deleted]","deleted":true}}
{"type":"chat.system","message":{"id":2,"body":"alice won 900 chips.","deleted":false}}
```

The event names are stable; message records also include author/round IDs and
timestamps. A system event is published after the result-display delay.

# Przewodnik po projekcie BSiAW

Jest to jedyny przewodnik po backendzie w repozytorium. Zawiera architekturę,
uruchomienie, konfigurację, schemat bazy, kontrakt HTTP/WebSocket, reguły
domenowe, bezpieczeństwo, testy i wskazówki operacyjne. Źródłem prawdy dla
zachowania pozostają implementacja w `app/` i migracje w `migrations/`.

## Cel i architektura

Repozytorium zawiera backend FastAPI dla wspólnej europejskiej ruletki.
Udostępnia konta i sesje, saldo oraz zakłady, cykl rund, czat, strategie,
profile i rankingi. Frontend (`app/static/`) jest serwowany przez tę samą aplikację
pod `/`, więc działa same-origin i nie potrzebuje CORS; `/docs` udostępnia
Swagger UI do ręcznego sprawdzania HTTP w środowisku deweloperskim.

```mermaid
flowchart LR
    Browser[Frontend lub Swagger UI] -->|HTTP + cookie + CSRF| API[FastAPI]
    Browser <-->|WebSocket + cookie| API
    API -->|ruletka_app| DB[(PostgreSQL 17)]
    API -->|odczyt wymaganej listy| Passwords[config/popular-passwords.txt]
    Migrate[Kontener migrate / ruletka_owner] -->|Alembic| DB
    Compose[Docker Compose] --> DB
    Compose --> Migrate
    Compose --> API
    Tests[test-runner, profil test] -->|test DB: app role| DB
```

W normalnym uruchomieniu `db` musi przejść healthcheck, `migrate` musi
zakończyć się sukcesem, a dopiero potem Compose uruchamia `app`. Migracje i
żądania aplikacji używają różnych ról PostgreSQL. Pętla gry działa jako task
wewnątrz procesu aplikacji, nie jako osobny kontener.

### Usługi Docker Compose

| Usługa | Rola w systemie | Ważne szczegóły |
|---|---|---|
| `db` | PostgreSQL 17 Alpine | Nazwany wolumen `db-data`; healthcheck `pg_isready`; port bazy nie jest publikowany na hoście. |
| `migrate` | Jednorazowe `alembic upgrade head` | Czeka na zdrową bazę, używa `ruletka_owner`, kończy pracę po migracji; jego sukces jest warunkiem startu `app`. |
| `app` | Serwer FastAPI/Uvicorn | Używa `ruletka_app`, publikuje `127.0.0.1:8000`, montuje `./config` read-only. Obraz uruchamia UID 10001 (`app`); kontener read-only, z `/tmp` jako tmpfs, bez dodatkowych capabilities i z `no-new-privileges`. |
| `test-runner` | Środowisko testowe, profil `test` | Nie startuje domyślnie; długotrwały proces oczekujący pozwala wykonać komendy przez `docker compose exec`. Używa osobnej bazy, wyłączonej pętli gry i obrazu z pytest. |

## Układ repozytorium

| Ścieżka | Odpowiedzialność |
|---|---|
| `app/main.py` | Fabryka FastAPI, lifespan, routery, CORS, Swagger, obsługa błędów i `/health`. |
| `app/auth.py` | Rejestracja, logowanie, wylogowanie, zmiana hasła/e-maila i `/csrf`. |
| `app/security.py` | Cookie sesyjne, uwierzytelnianie, timeouty, CSRF, zaufane proxy i nagłówki ochronne. |
| `app/schemas.py`, `app/api_models.py` | Walidacja wejścia i typowane odpowiedzi API. |
| `app/openapi_contract.py` | Uzupełnia OpenAPI o request body, cookie, CSRF i typowe błędy. |
| `app/game.py` | Pętla rund, zakłady, bonus, rozliczenie, HTTP gry i WebSocket gry. |
| `app/game_config.py` | Układ stołu, walidacja wyboru, reguły wygranej i mnożniki. |
| `app/chat.py` | Historia, zapis/edycja/usunięcie wiadomości, HTTP i WebSocket czatu. |
| `app/connections.py` | Rejestr połączeń WebSocket, broadcast i wysyłka do jednego użytkownika. |
| `app/websocket_security.py` | Origin, cookie sesyjne, ponowna walidacja sesji i CSRF WebSocket. |
| `app/strategies.py` | Własne i publiczne strategie, kopie oraz atomowe zagranie strategią. |
| `app/po_mvp.py`, `app/profile_data.py` | Profile, statystyki i rankingi. |
| `app/web.py`, `app/static/` | Frontend bez kroku budowania: HTML, CSS i moduły JavaScript. |
| `app/models.py`, `app/db.py` | Modele SQLAlchemy i zarządzanie pulą/sesją bazy. |
| `app/popular_passwords.py` | Wczytanie wymaganej listy popularnych haseł podczas startu. |
| `app/logging_config.py` | Strukturalne logi zdarzeń bezpieczeństwa na stdout. |
| `migrations/versions/` | Historia schematu: początkowa baza, zakłady układowe/uprawnienia, publiczne strategie. |
| `db/init/01-roles.sql` | Role i domyślne uprawnienia tworzone przy pierwszej inicjalizacji wolumenu PostgreSQL. |
| `docker-compose.yaml`, `Dockerfile` | Usługi, obrazy, porty, healthchecki i ograniczenia kontenerów. |
| `tests/` | Testy integracyjne FastAPI/PostgreSQL uruchamiane w kontenerze testowym. |
| `docs/project-guide.md` | Ten samodzielny przewodnik po backendzie. |

## Uruchomienie lokalne

Wymagane są Docker Engine i Docker Compose. Compose publikuje API wyłącznie na
`127.0.0.1:8000`; PostgreSQL nie publikuje portu na hoście.

1. Jeśli nie ma lokalnego `.env`, utwórz go z przykładu:

   ```sh
   cp .env.example .env
   ```

   Ustaw różne, silne wartości dla `POSTGRES_PASSWORD`,
   `DB_OWNER_PASSWORD` i `DB_APP_PASSWORD`. Przykład podaje sposób generowania
   hex bez znaków problematycznych w URL:

   ```sh
   openssl rand -hex 32
   ```

   `.env` jest ignorowany przez Git. Nie umieszczaj sekretów w dokumentacji ani
   w commicie; jeśli `.env` już istnieje, nie nadpisuj go.

2. Sprawdź, że plik bloklisty istnieje i nie jest pusty. Domyślna ścieżka
   wewnątrz kontenera to `/run/config/popular-passwords.txt`, montowana z
   `./config` jako tylko do odczytu:

   ```sh
   test -s config/popular-passwords.txt
   ```

   W bieżącym środowisku roboczym lokalny starter ma 50 wpisów. To próbka, nie
   zweryfikowany ani częstotliwościowo uporządkowany korpus. Plik jest
   ignorowany przez Git, więc świeży checkout musi otrzymać go osobno.
   Przed produkcją zastąp go większą, sprawdzoną listą. Brak pliku lub pusty
   plik powoduje niepowodzenie startu aplikacji.

3. Zbuduj obrazy i uruchom podstawowy stack:

   ```sh
   docker compose up -d --build
   docker compose ps
   curl -fsS http://127.0.0.1:8000/health
   ```

   W trybie innym niż produkcyjny Swagger UI jest dostępny pod
   `http://127.0.0.1:8000/docs`; jego JavaScript i CSS są serwowane lokalnie.
   `/health` zwraca `{"status":"ok"}` i jest liveness endpointem procesu, nie
   pełnym testem połączenia z bazą.

`ENVIRONMENT=development` to ustawienie przykładowe. `COOKIE_SECURE=true` jest
domyślne również w konfiguracji aplikacji. Jeśli lokalny frontend działa po
zwykłym HTTP i przeglądarka nie wysyła ciasteczka Secure, w lokalnym `.env`
ustaw `COOKIE_SECURE=false`, a potem odtwórz kontener aplikacji. Nie wyłączaj
tego ustawienia w produkcji; produkcja wymaga HTTPS.

Przydatne polecenia diagnostyczne:

```sh
docker compose logs --tail=100 app
docker compose logs --tail=100 migrate
docker compose exec app whoami
docker compose exec -T db psql -U postgres -d ruletka -c '\du'
docker compose exec -T db psql -U postgres -d ruletka -c '\dt'
docker compose exec -T db psql -U postgres -d ruletka -c '\dp'
docker compose exec -T db psql -U postgres -d ruletka -c 'SELECT version_num FROM alembic_version;'
```

Powyższe polecenia bazy zakładają nazwy z `.env.example`; po zmianie
`POSTGRES_USER` lub `POSTGRES_DB` użyj skonfigurowanych wartości. `app` działa
jako nieuprzywilejowany użytkownik `app`; role DB i granty są osobnym
zagadnieniem od UID kontenera.

`docker compose stop` zatrzymuje usługi bez usuwania danych. Zwykłe
`docker compose down` usuwa kontenery i sieć, ale zachowuje nazwany wolumen
`db-data`; **nie używaj `docker compose down -v`, jeśli chcesz zachować bazę**.

## Konfiguracja środowiska

`.env.example` jest mapą wartości Compose, nie źródłem sekretów. Compose
składa `DATABASE_URL` dla roli aplikacji i `MIGRATION_DATABASE_URL` dla roli
migracyjnej wewnątrz sieci Compose.

| Zmienna | Znaczenie i wartość używana domyślnie |
|---|---|
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | Konto administracyjne obrazu PostgreSQL oraz początkowa baza; przykład używa `postgres` i `ruletka`, hasło jest puste do uzupełnienia. |
| `DB_OWNER_USER`, `DB_OWNER_PASSWORD` | Rola właściciela schematu dla Alembic; nazwa w przykładzie `ruletka_owner`. |
| `DB_APP_USER`, `DB_APP_PASSWORD` | Ograniczona rola aplikacji; nazwa w przykładzie `ruletka_app`. |
| `ENVIRONMENT` | `development` w przykładzie; tryb `production` wyłącza dokumentację, OpenAPI i dev-CORS. |
| `COOKIE_SECURE` | W Compose `true`; w aplikacji również domyślnie `true`. Ustawienie dotyczy ciasteczek. |
| `FORWARDED_ALLOW_IPS` | Lista zaufanych adresów/CIDR dla `X-Forwarded-For`; Compose przykładowo `127.0.0.1`. |
| `CORS_ALLOWED_ORIGINS` | Rozdzielona przecinkami lista originów dev; domyślnie localhost:5173 i 127.0.0.1:5173. W produkcji ten middleware nie jest aktywowany. |
| `WS_ALLOWED_ORIGINS` | Dodatkowe dozwolone originy WebSocket; domyślnie puste. Same-origin jest także dozwolony. |
| `POPULAR_PASSWORDS_PATH` | Ścieżka pliku w kontenerze; domyślnie `/run/config/popular-passwords.txt`. |
| `GAME_LOOP_ENABLED` | Pętla gry; domyślnie `true`, test-runner ustawia `false`. |
| `TEST_DATABASE_NAME` | Baza testowa; domyślnie `ruletka_test`. Compose jej nie tworzy automatycznie. |
| `SESSION_IDLE_MINUTES`, `SESSION_MAX_HOURS` | Aplikacyjne timeouty sesji; domyślnie 30 minut bezczynności i 12 godzin maksymalnie. |
| `LOGIN_FAILURE_LIMIT`, `LOGIN_FAILURE_WINDOW_MINUTES` | Limit logowań; domyślnie 5 nieudanych prób w 15 minut. |
| `WEBSOCKET_AUTH_RECHECK_SECONDS` | Odstęp ponownej walidacji sesji WebSocket; domyślnie 10 sekund. |
| `TESTING` | Flaga ustawiana na `true` przez usługę testową; fixture testowy tworzy bloklistę w `/tmp`. |

Ostatnie cztery pozycje są ustawieniami `pydantic-settings` aplikacji; nie
wszystkie występują w `.env.example`. `DATABASE_URL` jest wymagane przez
aplikację, a migracje wymagają `MIGRATION_DATABASE_URL`. Nie zapisuj tych URL-i
z hasłami w dokumentacji. W produkcji skonfiguruj adresy proxy faktycznie
widoczne jako peer; nie ufaj `X-Forwarded-For` od dowolnego klienta.

## Kontrakt HTTP

JSON jest formatem wejściowym kanonicznym. `GET /openapi.json` i lokalny
Swagger UI `/docs` są dostępne poza produkcją. Wszystkie mutacje HTTP wymagają
CSRF: nagłówka `X-CSRF-Token` albo pola `csrf_token` w obsługiwanym formularzu.

### Konto i sesja

| Metoda i ścieżka | Dostęp | Żądanie | Sukces |
|---|---|---|---|
| `GET /csrf` | Publiczne; działa też dla aktywnej sesji | — | `{csrf_token}` |
| `POST /api/auth/register` | CSRF przed sesją | `{username, email, password}` | `{user: {id, username, balance}, csrf_token}` |
| `POST /api/auth/login` | CSRF przed sesją | `{username, password}` | Taki sam kształt jak rejestracja |
| `POST /api/auth/logout` | Sesja + CSRF | — | `{status: "ok"}` |
| `POST /api/auth/password` | Sesja + CSRF | `{current_password, new_password}` | `{status, csrf_token}` |
| `POST /api/auth/email` | Sesja + CSRF | `{current_password, email}` | `{status, email, csrf_token}` |
| `GET /api/me` | Sesja | — | Profil własny z e-mailem, saldem, bonusem, CSRF i statystykami |
| `GET /api/auth/me` | Sesja; alias zgodności | — | Taki sam kształt jak `/api/me` |

### Gra, profil i rankingi

| Metoda i ścieżka | Dostęp | Żądanie | Sukces |
|---|---|---|---|
| `GET /api/round` | Publiczne | — | Aktualna/ostatnia runda |
| `POST /api/bets` | Sesja + CSRF | `{bet_type, selection, amount}` | `{bets: [...]}` |
| `GET /api/bets/me` | Sesja | — | `{bets: [...]}` tylko dla zalogowanego gracza |
| `POST /api/bonus` | Sesja + CSRF | — | `{balance, bonus}` |
| `GET /api/rankings/balance` | Sesja | — | Top 10 `{rank, username, balance}` |
| `GET /api/rankings/wins?period=day\|week` | Sesja | `period` wymagany | Top 10 dodatnich wyników netto z okresu UTC |
| `GET /api/profile/{username}` | Publiczne | Nazwa użytkownika w ścieżce | `{username, stats}` bez e-maila i salda |

`selection` jest liczbą dla straight/dozen/column, listą numerów planszy dla
split/street/corner/six-line i `null` dla zakładów even-money. Stawka jest
dodatnią liczbą całkowitą. Walidacja wszystkich układów jest opisana w
[regułach ruletki](#ruletka-rundy-i-saldo).

### Czat

| Metoda i ścieżka | Dostęp | Żądanie | Sukces |
|---|---|---|---|
| `GET /api/chat/messages?limit=100&before_id=...` | Sesja | `limit` 1–100, opcjonalny kursor | `{messages, next_before_id}` |
| `POST /api/chat/messages` | Sesja + CSRF | `{body}` | Wiadomość |
| `PATCH /api/chat/messages/{message_id}` | Sesja + CSRF | `{body}` | Edytowana wiadomość |
| `DELETE /api/chat/messages/{message_id}` | Sesja + CSRF | — | Tombstone |

Ścieżki `/api/messages` z tymi samymi metodami pozostają aliasami
zgodnościowymi. Każda strona historii jest w kolejności od najstarszej do
najnowszej. Wiadomość ma 1–500 znaków i nie może zawierać wyłącznie spacji.
Cudzy/niedostępny wpis zwraca `404`, systemowego nie można zmienić (`403`).

### Strategie

Wszystkie endpointy strategii wymagają sesji, a mutacje także CSRF.

| Metoda i ścieżka | Żądanie | Sukces |
|---|---|---|
| `GET /api/strategies` | — | Strategie bieżącego użytkownika |
| `POST /api/strategies` | `{name, bets, is_public?}` | Utworzona strategia |
| `GET /api/strategies/{strategy_id}` | — | Własna strategia |
| `PUT /api/strategies/{strategy_id}` | `{name, bets, is_public?}` | Zastąpiona strategia; pominięta widoczność pozostaje bez zmian |
| `DELETE /api/strategies/{strategy_id}` | — | `{status: "ok"}` |
| `POST /api/strategies/{strategy_id}/play` | — | `{bets: [...]}` postawione atomowo |
| `GET /api/strategies/public?limit=50` | — | Lista publicznych strategii z nazwą autora; `limit` 1–100, domyślnie 50 |
| `GET /api/strategies/public/{strategy_id}` | — | Podgląd publicznej strategii |
| `POST /api/strategies/public/{strategy_id}/copy` | Opcjonalne `{name}` | Niezależna prywatna kopia |

Nazwa strategii ma 1–40 znaków, lista zakładów 1–10 elementów, a limit to 10
strategii na użytkownika. Cudze strategie — także publiczne — zwracają `404`
na endpointach GET/PUT/DELETE/play właściciela; publiczne mają oddzielne
endpointy listy, podglądu i kopii.

### CORS, zdrowie i dokumentacja

| Metoda i ścieżka | Dostęp | Znaczenie |
|---|---|---|
| `GET /health` | Publiczne | Zwraca `{"status":"ok"}`; nie wykonuje zapytania do bazy. |
| `GET /openapi.json` | Poza produkcją | Schemat HTTP, request/response, cookie sesyjne, CSRF i typowe błędy. |
| `GET /docs` | Poza produkcją | Lokalny Swagger UI; zasoby są serwowane spod `/docs-assets/`. |

W trybie nieprodukcyjnym CORS dopuszcza `CORS_ALLOWED_ORIGINS` (domyślnie
`http://localhost:5173,http://127.0.0.1:5173`), poświadczenia oraz metody
GET/POST/PUT/PATCH/DELETE; nagłówki wejściowe to `Content-Type` i
`X-CSRF-Token`. W produkcji middleware CORS nie jest instalowany, nawet gdy
zmienna jest ustawiona. WebSocket wymaga `Origin`; akceptuje same-origin
albo origin z `WS_ALLOWED_ORIGINS`, a poza produkcją również originy CORS.
Nie obsługuje tokenów w query stringu.

Kluczowe odpowiedzi:

- Runda: `{id, status, winning_number, created_at, betting_ends_at, settled_at, result_visible_until}`.
- Zakład: `{id, round_id, bet_type, selection, amount, payout, created_at}`; `selection` jest zwracane w formie wygodnej dla API (liczba/lista/null).
- Wiadomość: `{id, user_id, username, round_id, body, deleted, created_at, edited_at, deleted_at}`.
- Strategia: `{id, name, is_public, bets, created_at, updated_at}`; bet zawiera `{bet_type, selection, amount, position}`, publiczny widok dodaje `author_username`.
- Własny profil: `{id, username, email, balance, bonus, csrf_token, stats}`; statystyki to `{bets_placed, largest_win, net_balance}`.
- Publiczny profil: `{username, stats}`; nie zawiera e-maila ani salda.

### Błędy HTTP

Walidacja wejścia zwraca `422`; brak sesji lub błędne hasło logowania `401`;
brak/błędny CSRF `403`; konflikt nazwy/e-maila, limitu lub dziennego bonusu
zwykle `409`; za dużo prób logowania `429`. Nieprawidłowy układ zakładu,
brak środków lub błędne aktualne hasło zwraca `400`. Nieznane i cudze
zasoby właściciela zwracają `404`. Konkretne szczegóły błędów zależą od
endpointu. Przykładowo brak rundy daje `503`, popularne hasło `422`, a
powtórna wypłata bonusu `409`. Ogólny błąd serwera to `500`.

## Baza, role i migracje

PostgreSQL 17 przechowuje osiem tabel domenowych: `users`, `sessions`,
`login_failures`, `rounds`, `bets`, `messages`, `strategies` i
`strategy_bets`. Alembic dodaje tabelę metadanych `alembic_version` (dziewięć
tabel łącznie po migracji). Zdarzenia bezpieczeństwa są logami stdout, nie
osobną tabelą.

- `ruletka_owner` tworzy/zmienia schemat przez Alembic.
- `ruletka_app` ma `USAGE` schematu, operacje `SELECT/INSERT/UPDATE/DELETE` na
  tabelach aplikacji i uprawnienia potrzebne do sekwencji. Nie ma DDL ani praw
  do `alembic_version`.
- Skrypt inicjalizacyjny odbiera `PUBLIC` prawa do bazy i schematu `public`,
  ustawia właściciela schematu i daje `CONNECT` tylko ownerowi/app. App dostaje
  wyłącznie `USAGE` schematu; granty CRUD dotyczą tabel domenowych.
- Skrypt `db/init/01-roles.sql` działa tylko przy inicjalizacji pustego
  `db-data`. Zmiana tego skryptu nie aktualizuje automatycznie ról już
  istniejącego wolumenu. Granty dla tabel aplikacyjnych ustanawiają migracje.
- `migrations/env.py` działa w trybie online i wymaga
  `MIGRATION_DATABASE_URL`; tryb `alembic --sql` jest jawnie nieobsługiwany.
- Baza aplikacji i baza testowa używają tych samych ról, ale oddzielnych
  baz/URL-i. Nie zmieniaj `DATABASE_URL` test-runnera na bazę deweloperską.
- Rozszerzenia schematu wprowadzaj migracją Alembic, nie ręcznym `create_all`.
  Nie przerabiaj już istniejących rewizji (w szczególności `0001`); dodaj
  nową migrację addytywną i najpierw sprawdź jej wpływ na istniejące dane.

Historia migracji:

1. `0001_initial_schema` tworzy tabele i podstawowe ograniczenia.
2. `0002_bet_layout_and_app_grants` dopuszcza zakłady split/street/corner/six-line
   oraz koryguje prawa aplikacji.
3. `0003_public_strategies_and_metadata_privileges` dodaje
   `strategies.is_public` (domyślnie `false`) i odbiera app role prawa do
   `alembic_version`.

### Tabele, klucze i ograniczenia

Po migracji są osiem tabel domenowych i `alembic_version` zarządzana przez
Alembic. Poniżej podano kluczowe kolumny oraz ograniczenia; pełne typy i
indeksy są w `app/models.py`.

| Tabela | Kluczowe kolumny i relacje | Ograniczenia/znaczenie |
|---|---|---|
| `users` | `id bigint` PK, `username varchar(20)`, `email varchar(254)`, `password_hash varchar(255)`, `balance bigint`, `last_bonus_on date`, `created_at timestamptz` | Username 3–20 ASCII, `system` zarezerwowane; username i email unikalne bez rozróżniania wielkości liter; saldo nieujemne, początkowo 500. |
| `sessions` | `token_hash bytea` PK, `user_id bigint` → `users`, `csrf_token varchar(64)`, `created_at/last_seen_at/expires_at timestamptz` | `token_hash` to 32-bajtowy SHA-256; usunięcie użytkownika usuwa sesje; wygaśnięcie musi być po utworzeniu. |
| `login_failures` | `id bigint` PK, `username_key varchar(20)`, `ip inet`, `attempted_at timestamptz` | Celowo bez FK, aby liczyć próby także dla nieistniejących nazw; indeksy po nazwie/czasie i IP/czasie. |
| `rounds` | `id bigint` PK, `status varchar(10)`, `winning_number smallint`, `created_at`, `betting_ends_at`, `settled_at` (`timestamptz`) | Status DB: `betting`, `closed` lub `settled`; numer 0–36 i `settled_at` są ustawione wyłącznie dla rundy rozliczonej; częściowy indeks unikalny dopuszcza najwyżej jedną rundę o statusie innym niż `settled`. |
| `bets` | `id bigint` PK, `round_id bigint` → `rounds`, `user_id bigint` → `users`, `bet_type varchar(10)`, `selection smallint`, `amount bigint`, `payout bigint`, `created_at timestamptz` | `amount > 0`, `payout >= 0`; `payout=NULL` to nierozliczony, `0` to przegrany, wartość dodatnia jest brutto ze stawką. Indeksy służą rozliczeniu rundy i historii użytkownika. |
| `messages` | `id bigint` PK, `user_id bigint` → `users` albo `round_id bigint` → `rounds`, `body varchar(500)`, `created_at/edited_at/deleted_at timestamptz` | Dokładnie autor albo runda systemowa; najwyżej jedna wiadomość systemowa na rundę; body niepuste, do 500 znaków; systemowych wiadomości nie wolno edytować ani usuwać. |
| `strategies` | `id bigint` PK, `user_id bigint` → `users`, `name varchar(40)`, `is_public boolean`, `created_at`, `updated_at` (`timestamptz`) | Usunięcie właściciela usuwa strategię; nazwa niepusta i unikalna per właściciel; `is_public` NOT NULL, domyślnie `false`. |
| `strategy_bets` | Klucz złożony (`strategy_id bigint`, `position smallint`), `bet_type varchar(10)`, `selection smallint`, `amount bigint` | FK do strategii z kaskadą; pozycja 1–10, dodatnia stawka i te same reguły pól co dla zakładu. |
| `alembic_version` | `version_num` PK | Metadane aktualnej rewizji, utrzymywane wyłącznie przez Alembic/owner; rola aplikacji nie ma do niej uprawnień. |

W `bets.selection` i `strategy_bets.selection` są zapisywane zwarte kody:
straight 0–36, split 1–1332, street 1–12, corner 1–22, six-line 1–11,
dozen/column 1–3, a zakłady red/black/even/odd/low/high używają `NULL`.
Baza sprawdza poprawność typu i zakres kodu; aplikacja dodatkowo weryfikuje
geometrię split/street/corner/six-line względem rzeczywistej planszy.

Ważne indeksy: `uq_users_username_lower`, `uq_users_email_lower`,
`ix_sessions_user_id`, `ix_login_failures_username_key_attempted_at`,
`ix_login_failures_ip_attempted_at`, `uq_rounds_one_active`,
`ix_bets_round_id` i `ix_bets_user_id_id`. Chronią unikalność nazw/e-maili,
zapewniają jedną aktywną rundę i przyspieszają limity/logowanie, rozliczanie
oraz historię. `login_failures` nie jest powiązane relacją z `users`.

Niezmienniki transakcyjne egzekwowane w aplikacji: przy stawianiu zakładów
blokowana jest runda i wiersz użytkownika, a saldo i wszystkie zakłady serii
zapisywane są w jednej transakcji; strategia blokuje wiersz właściciela przed
sprawdzeniem limitu 10; rozliczenie zapisuje wynik, wypłaty, salda i wiadomość
systemową atomowo. Baza ma też ograniczenie `balance >= 0`, ale nie zastępuje
tych blokad.

### Bezpieczny workflow testowej bazy

Usługa `test-runner` jest w profilu Compose `test`, nie startuje w zwykłym
`docker compose up`. Domyślnie jej URL-e kierują migracje jako owner i testy
API jako app do `ruletka_test`. Baza musi istnieć wcześniej. Przy nazwach z
przykładowego `.env`, utwórz ją jednorazowo, tylko jeśli jeszcze jej nie ma:

```sh
docker compose up -d db
docker compose exec -T db psql -U postgres -d ruletka -c '\l ruletka_test'
docker compose exec -T db psql -U postgres -d ruletka \
  -c 'CREATE DATABASE ruletka_test OWNER ruletka_owner;'
```

Pierwsze polecenie sprawdza, czy baza już istnieje; wykonaj `CREATE DATABASE`
tylko wtedy, gdy jej nie ma. Jeśli role lub nazwa bazy zostały zmienione,
podstaw skonfigurowane nazwy.
Następnie uruchom usługę testową, wykonaj migracje w bazie testowej i testy
wyłącznie wewnątrz kontenera:

```sh
docker compose --profile test up -d --build test-runner
docker compose exec test-runner alembic upgrade head
docker compose exec test-runner pytest -q
```

Można zawęzić suite, np.:

```sh
docker compose exec test-runner pytest -q tests/test_backend.py -k chat
```

Testy czyszczą dane tabel aplikacyjnych w `ruletka_test`; nie są bezpieczne
dla bazy deweloperskiej. Nie uruchamiaj pytest, Alembic ani `psql` na hoście
dla tego projektu. Usługa testowa ma wyłączoną pętlę gry, testowy plik haseł
w `/tmp`, kontener read-only i użytkownika nie-root.

## Konta i bezpieczeństwo

- Nazwa użytkownika ma 3–20 znaków ASCII `[A-Za-z0-9_]`; `system` jest
  zarezerwowane. E-mail jest walidowany i porównywany bez rozróżniania
  wielkości liter. Hasło ma 8–128 znaków.
- Rejestracja rozpoczyna saldo 500 żetonów. Hasła są haszowane Argon2id;
  hasła z bloklisty powodują `422`. Lista jest wczytywana przy starcie i musi
  istnieć oraz zawierać co najmniej jeden wpis.
- Błędne dane logowania dają ogólne `401 Invalid username or password`.
  Nieudane próby są ograniczane niezależnie po znormalizowanej nazwie i IP:
  pięć prób w 15 minut, następna objęta limitem zwraca `429`.
- Surowy losowy token sesji trafia tylko do cookie `ruletka_session`; baza
  przechowuje jego SHA-256. Sesja wygasa po 30 minutach bezczynności lub po
  maksymalnie 12 godzinach. Cookie jest `HttpOnly`, `SameSite=Lax`, ma
  `Secure` sterowane przez `COOKIE_SECURE` i maksymalny czas życia 12 godzin.
- `GET /csrf` wydaje token przed sesją (cookie `ruletka_pre_csrf`, ważne
  10 minut) albo odświeża dostęp do tokena aktualnej sesji. Każde
  `POST/PUT/PATCH/DELETE` wymaga `X-CSRF-Token`; register/login porównują go z
  cookie przed sesją, pozostałe mutacje z tokenem sesji. Token formularza
  `csrf_token` jest obsługiwany dla formularzy.
- Zmiana hasła wymaga aktualnego hasła, ponownie sprawdza bloklistę i
  unieważnia inne sesje, pozostawiając bieżącą. Zmiana e-maila najpierw
  weryfikuje aktualne hasło, następnie sprawdza unikalność i również
  unieważnia pozostałe sesje.
- Logger `security` emituje JSON na stdout. Dozwolone pola obejmują typ
  zdarzenia, czas, poziom, IP klienta, ID użytkownika, metodę, ścieżkę, kod
  odpowiedzi i typ wyjątku. Hasła, tokeny, cookie i treści wiadomości nie są
  częścią schematu loggera. Rejestrowane są m.in. rejestracje, sukcesy/błędy/
  limity logowania, zmiany hasła/e-maila oraz odmowy HTTP 401/403.
- `X-Forwarded-For` jest używany tylko wtedy, gdy adres peer znajduje się w
  `FORWARDED_ALLOW_IPS`. Można podać adresy/CIDR; wartość `*` ufa każdemu
  peerowi, więc nie ustawiaj jej przy bezpośrednio osiągalnej aplikacji.
- Middleware ustawia m.in. `X-Content-Type-Options`, `X-Frame-Options`,
  `Referrer-Policy`, `Permissions-Policy`, CSP i `Cache-Control: no-store`.
  W produkcji dodaje HSTS.

## Ruletka, rundy i saldo

Reguły są centralnie zdefiniowane w `app/game_config.py`:

| Zakład | Wybór | Wypłata brutto przy wygranej |
|---|---|---:|
| Straight | jeden numer 0–36 | 36× stawka |
| Split | dwa sąsiadujące pola | 18× |
| Street | poprawna trójka z planszy | 12× |
| Corner | cztery sąsiadujące pola | 9× |
| Six-line | dwie sąsiednie ulice | 6× |
| Dozen / column | numer grupy 1–3 | 3× |
| Red/black, even/odd, low/high | bez wyboru | 2× |

Wypłata brutto zawiera zwrot stawki. Zero nie wygrywa zakładów even-money,
dozen ani column. Split/street/corner/six-line są sprawdzane względem
faktycznego układu europejskiej planszy; lista numerów nie wystarcza, jeśli
układ nie jest legalny.

W normalnej pracy runda przyjmuje zakłady przez 30 sekund, a wynik jest
pokazywany przez 5 sekund. Pętla `game_loop()` wywołuje `ensure_round()` i
emituje stan mniej więcej co sekundę. Wynik losowany jest jednym wywołaniem
`secrets.randbelow(37)`. PostgreSQL pozwala na najwyżej jedną nierozliczoną
aktywną rundę; runtime używa statusów `betting` i `settled` bez osobnego etapu
`closed` (baza dopuszcza również `closed`).

Stan rundy jest trwały w PostgreSQL:

- Po restarcie runda, której termin jeszcze nie minął, jest kontynuowana.
- Otwarta runda po terminie jest rozliczana raz, bez utraty zakładów.
- Rozliczona runda zachowuje wylosowany numer; nie jest losowana ponownie.
- Gdy wynik jest starszy niż 5-sekundowy okres ekspozycji, tworzona jest nowa
  runda.

Zakład musi mieć dodatnią całkowitą stawkę i prawidłowy typ/wybór. W jednej
transakcji aplikacja blokuje rundę, sprawdza status i termin, blokuje wiersz
użytkownika, sprawdza łączne saldo, odejmuje stawkę i zapisuje zakład(y).
Zamknięte okno daje `409`, niewystarczające saldo lub nieprawidłowy układ
`400`; niepoprawne typy i kształty wejścia są walidowane jako `422`.

Bonus wynosi 50 żetonów raz na dzień UTC. Dzień rejestracji jest zapisany jako
ostatni dzień wypłaty, więc pierwszy bonus jest dostępny następnego dnia.
Wiersz użytkownika jest blokowany przy wypłacie, a ponowne żądanie tego samego
dnia zwraca `409`.

Rozliczenie zapisuje numer, wypłaty, zmiany sald oraz systemową wiadomość
wyniku w jednej transakcji. Zwycięska suma komunikatu to suma wypłat brutto
danego użytkownika w rundzie; przy braku wygranych powstaje informacja o braku
wygranych. Wiadomości i prywatne zdarzenia salda są publikowane po
pięciosekundowym oknie wyniku.

## Czat i WebSocket

Czat jest trwały w tabeli `messages`; historia HTTP jest ograniczona do 100
wiadomości na stronę (domyślnie 100), z kursorem `before_id`. Wiadomość ma
1–500 znaków po odrzuceniu treści z samych białych znaków. Autor może edytować
lub miękko usuwać tylko własną wiadomość; edycja dodaje `(edytowano)`.
Cudzy/niedostępny wpis daje `404`, wiadomości systemowej nie można zmienić
(`403`). Soft-delete ustawia znacznik `deleted_at`; wszędzie poza bazą zwraca
placeholder `[deleted]`, nigdy pierwotną treść.

Połączenia `/ws/chat` i `/ws/game` wymagają cookie sesyjnego, nagłówka
`Origin` i dozwolonego originu; token w query stringu jest zabroniony. Sesja
jest ponownie sprawdzana co 10 sekund, a odrzucone połączenie zamyka się
kodem `1008`. Dla mutacji czatu klient przesyła token CSRF w komunikacie
WebSocket. W czasie rewalidacji bezczynna sesja nie jest odświeżana; akcja
użytkownika na czacie odświeża `last_seen_at`.

Po podłączeniu `/ws/game` klient dostaje stan aktualny; następnie serwer
rozgłasza rundę w czasie pracy pętli gry:

```json
{"type":"round","round":{"id":53,"number":53,"phase":"betting","time_remaining":18,"winning_number":null}}
{"type":"balance.updated","round_id":53,"balance":725}
```

`phase` ma wartość `betting` lub `result`. `balance.updated` trafia wyłącznie
do gniazda gracza z wypłatą i dopiero po pięciosekundowym oknie prezentacji
wyniku.

Po podłączeniu `/ws/chat` pierwszym komunikatem jest historia ostatnich do
100 wiadomości:

```json
{"type":"history","messages":[{"id":1,"user_id":7,"round_id":null,"body":"hello","deleted":false,"created_at":"...","edited_at":null,"deleted_at":null}]}
```

Klient wysyła JSON zawierający `action`, `csrf_token` oraz pole zależne od
akcji:

```json
{"action":"create","body":"hello","csrf_token":"<token sesji>"}
{"action":"edit","message_id":1,"body":"updated","csrf_token":"<token sesji>"}
{"action":"delete","message_id":1,"csrf_token":"<token sesji>"}
```

Zdarzenia serwera to:

```json
{"type":"chat.created","message":{"id":1,"body":"hello","deleted":false}}
{"type":"chat.edited","message":{"id":1,"body":"hello (edytowano)","deleted":false}}
{"type":"chat.deleted","message":{"id":1,"body":"[deleted]","deleted":true}}
{"type":"chat.system","message":{"id":2,"body":"alice won 900 chips.","deleted":false}}
```

Rekordy zawierają też ID autora/rundy i znaczniki czasu. Usunięcie rozgłasza
wyłącznie tombstone; pierwotna treść nie jest wysyłana w historii ani
zdarzeniu. `chat.system` jest publikowany po opóźnieniu wyniku.

## Strategie, profile i rankingi

Strategia zawiera 1–10 zakładów z tymi samymi regułami walidacji co zwykły
zakład. Użytkownik może przechowywać maksymalnie 10 strategii. Nowa strategia
jest prywatna, chyba że właściciel jawnie ustawi `is_public=true`. Publiczne
strategie można listować, podglądać i kopiować do niezależnej, prywatnej kopii.
Odczyt/edycja/usunięcie/zagranie prywatnej strategii należącej do innego
użytkownika zwraca `404`; publiczność nie daje prawa do zmiany źródła.
Zagranie strategią weryfikuje właściciela, fazę rundy i sumę stawek i zapisuje
wszystkie zakłady atomowo.

`GET /api/me` (oraz zgodnościowy alias `/api/auth/me`) zwraca dane właściciela,
e-mail, saldo, bonus, token CSRF i statystyki, z `Cache-Control: no-store`.
Publiczny profil zawiera tylko nazwę i statystyki: liczbę wszystkich
postawionych zakładów, największy pojedynczy zysk na rozliczonym zakładzie
oraz sumę netto rozliczonych zakładów. Nie zawiera e-maila ani aktualnego
salda.

Ranking sald pokazuje 10 najwyższych sald z deterministycznym rozstrzyganiem
remisów nazwą i ID. Ranking wygranych obejmuje rolling UTC 24 godziny (`day`)
lub 7 dni (`week`), sumuje `payout - amount` ze wszystkich rozliczonych
zakładów, uwzględnia straty i pokazuje użytkowników tylko z dodatnim wynikiem
netto.

## Tryb produkcyjny i wymagania przed wdrożeniem

Przy `ENVIRONMENT=production` aplikacja ma wyłączone debug, `/docs`, `/redoc`,
`/openapi.json` i dev-CORS. Swagger assety są montowane tylko poza produkcją.
Błędy serwera zwracają ogólne `500 Internal server error`; nie pokazują
szczegółów wyjątku. Same-origin WebSocket pozostaje obsługiwany, a dodatkowe
originy WS można podać przez `WS_ALLOWED_ORIGINS`.

Przed wdrożeniem produkcyjnym:

1. Zabezpiecz sekrety `.env` i użyj odrębnych losowych haseł DB.
2. Zapewnij HTTPS; pozostaw `COOKIE_SECURE=true` i ustaw rzeczywistą listę
   adresów zaufanego reverse proxy.
3. Zastąp starter 50 haseł sprawdzoną, utrzymywaną listą popularnych haseł i
   zamontuj ją pod ścieżką `POPULAR_PASSWORDS_PATH`.
4. Wybierz architekturę same-origin przez reverse proxy dla frontendowego
   HTTP API. Aktualna aplikacja celowo nie włącza produkcyjnego CORS;
   `CORS_ALLOWED_ORIGINS` nie zmienia tego trybu. Obsługa frontendowego
   originu cross-site wymaga przyszłej zmiany i weryfikacji polityki CORS.
5. Zdecyduj o polityce kopii zapasowych PostgreSQL i monitoringu logów;
   aplikacja nie konfiguruje tych usług zewnętrznych.

Kontrakt nie obejmuje
odzyskiwania hasła przez e-mail ani wysyłki poczty; nie zakładaj, że te
funkcje są dostępne.

## Typowe problemy

| Objaw | Co sprawdzić |
|---|---|
| `app` nie startuje, brak pliku haseł | Upewnij się, że `config/popular-passwords.txt` istnieje, jest niepusty i wskazuje ścieżkę wewnątrz montowanego `/run/config`. |
| `app` nie startuje po `migrate` | `docker compose ps` i `docker compose logs migrate`; aplikacja zależy od sukcesu migracji. Sprawdź role/URL-e, nie uruchamiaj migracji jako `ruletka_app`. |
| API działa, ale brak nowej rundy | Sprawdź `GAME_LOOP_ENABLED=true` i log startu `app`. W testach pętla jest celowo wyłączona. Bez pętli `/api/round` zwraca ostatnią rundę albo `503`, jeśli żadnej nie ma. |
| Logowanie działa, ale przeglądarka nie wysyła cookie | W dev po HTTP sprawdź `COOKIE_SECURE`; w produkcji używaj HTTPS i nie wyłączaj Secure. |
| `403` przy mutacji | Pobierz aktualny token z `GET /csrf` i przekaż `X-CSRF-Token`; dla WS dodaj `csrf_token` do akcji czatu. |
| WebSocket zamyka się kodem `1008` | Sprawdź cookie sesyjne, `Origin`, `WS_ALLOWED_ORIGINS` i to, czy sesja nie wygasła. Nie dodawaj tokena do query stringu. |
| Testy zgłaszają brak bazy | Utwórz `ruletka_test` osobno, uruchom usługę profilu `test` i zastosuj migracje ownerem, zgodnie z workflow powyżej. |
| Granty nie pasują do zmienionego init SQL | Init SQL uruchamia się tylko dla pustego wolumenu; sprawdź aktualne role/uprawnienia i zastosuj kontrolowaną migrację/operację administracyjną. Nie kasuj wolumenu, by „naprawić” uprawnienia. |

## CI i skany bezpieczeństwa

Workflowy z `.github/workflows/` uruchamiają się na każdym pull requeście i po merge'u do `main`.

| Check | Co sprawdza | Kiedy blokuje |
| --- | --- | --- |
| Tests | pytest na prawdziwym PostgreSQL z Compose, po migracjach | nieudany test |
| Image scan (Trivy) | obraz produkcyjny i to, że kontener nie działa jako root | podatność CRITICAL albo root |
| Dependency audit (pip-audit) | przypięte biblioteki Pythona | każda znana podatność |
| Secret scan (gitleaks) | cała historia gita | znaleziony sekret |
| CodeQL | kod Pythona, JavaScriptu i workflowów | błąd analizy; wyniki są w zakładce Security |

Podatności HIGH w obrazie są tylko raportowane, bo większość dotyczy pakietów Debiana
bez dostępnej poprawki. Hasła do bazy testowej są losowane przy każdym przebiegu.
Akcje są przypięte do commitów, a obrazy skanerów do digestów; Dependabot co tydzień
proponuje aktualizacje bibliotek, akcji i obrazu bazowego.

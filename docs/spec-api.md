# Spec: api

Module `api`, phase 10 of `docs/plan-r1.md`, release R1. Status: **waiting for the owner's review**.
Builds on `accounts`, `operations`, ADR-10 and ADR-13.

## 1. Scope

An HTTP API over the operations the bot calls, so other programs of the owner can read and change the same data.
No integration is fixed yet; it is tried with Home Assistant and with a script of the owner's own.

Decided by the owner on 2026-12-27:

| # | Question | Decision |
|---|---|---|
| Q1 | What connects first | Nothing specific: a general API |
| Q2 | What it may do | Everything the bot does, money, editing, deleting and settings included |
| Q3 | Private items | Hidden, unless the key was created with permission to see them |
| Q4 | Reach | This machine only; the home network is a switch the owner turns on |
| Q5 | Keys | Created in the terminal; listed and cancelled in the terminal or Telegram |

Not here: a public address (R2), a web app (`screens`), an MCP server (after R1), webhooks, several users' keys managed
by someone else, API keys made by the API, the backup account, the Google sign-in and the backup screen.

## 2. Data

| Table | Field | Rule |
|---|---|---|
| `api_key` | `id`, `user_id` | follows the isolation contract of `accounts` section 3 |
| | `name` | unique among the user's keys that are not revoked: «casa», «visa» |
| | `key_hash` | SHA-256 of the key, unique. The key itself is never stored |
| | `can_see_private` | set at creation, never changed |
| | `created_at`, `last_used_at`, `revoked_at` | |

- A key is `brain_` and 32 random bytes in base64url. It is printed once, when created. Losing it means making another.
- `app` can read and insert, and update only `last_used_at` and `revoked_at`. It cannot delete.
- New pre-login function, **which needs the owner's approval** (`accounts` section 8):
  `resolve_api_key(hash)` returns `user_id`, key id and `can_see_private` of a key that is not revoked, of an active
  user. `SECURITY DEFINER`, owned by `resolver`, executable by `app` only.

## 3. Running

- A new Compose service `api`, the same image, database role `app`. Its `config/api/` holds its own file. It mounts no
  `state/` folder that holds backup files; the plan mounts only what its health report needs.
- The `data` network is internal and publishes no port, so `api` is also on a second network.
- It listens on `127.0.0.1:8765`. A value in `BRAIN_HOME` changes the address to the home network and the port; it takes
  effect when `deploy.sh` recreates the service. **On the home network the key travels as plain HTTP**: anyone on that
  Wi-Fi who can capture traffic can read it. The README says so beside the switch.
- `deploy.sh status`, `logs`, `restart`, `stop` and the `vivo` check cover `api`.

## 4. Rules for every request

- `Authorization: Bearer <key>`. Missing, wrong or revoked: 401, with no difference between them.
- The user comes from the key, never from the request. It is set through the one function of `accounts`.
- JSON in and out, under `/v1`. Dates are `YYYY-MM-DD`; instants carry an offset. Money is a decimal string with its
  currency, never a float.
- Ids are parsed to UUIDs before any query, so a database error cannot quote the input.
- A request that changes something needs `Idempotency-Key`. Where the operation takes a `request_key` it is
  `api:<key id>:<value>`, so a client can never write a `ledger:` key; `capture` builds its source key from it. Sending
  the same request again has one effect.
- Where an operation checks what the caller last saw (`seen`, `seen_revision`, `seen_day`, `seen_anchor`), the read
  returns that value and the client sends it back. The API never fills it in itself.
- Lists take `limit` and `offset`; the default and the maximum are named settings.
- Errors are `{"error": "<code>"}`, with no database text and no titles:

| Status | When |
|---|---|
| 401 | no usable key |
| 403 | the key may not do this (private items) |
| 404 | it does not exist, is not the user's, or is private and the key may not see it |
| 409 | something changed since it was read, or the request conflicts with the item's state |
| 422 | a value cannot be accepted |

## 5. Private items

For a key without `can_see_private`, a private item does not exist:

- It is left out of every list, of today, of every count, of the money totals, open balances, money held and each
  item's linked items and mentions.
- Reading or changing it, its money, its history or its captured parts by id: 404.
- Creating a private item, making an item private («🔒», «privado», or the field) or removing the mark: 403.

The totals and balances have no private filter today, so this needs new code in `ledger` and `views`, not only in `api`.
With such a key, totals can differ from the bot's.

## 6. Endpoints

In four groups; each becomes its own phase and pull request. Paths are under `/v1`.

### 6.1 Keys, process and reading

| Request | Does | Operations |
|---|---|---|
| `GET /health` | says it is up; needs no key and tells nothing else | |
| `GET /today` | what «Hoy» shows | `views.today`, `views.count_today` |
| `GET /items` | open, done or dropped; by category, project, person, dates | `views.listing`, `views.count` |
| `GET /items/{id}` | one item: dates, people with their contact links, money, links, repeat, next reminder | `views.get`, `ledger.balance`, `follow_up.next_reminder`, `follow_up.rhythm` |
| `GET /items/{id}/history` | money entries | `ledger.history` |
| `GET /money` | totals and open balances | `ledger.totals`, `ledger.open_balances` |
| `GET /categories`, `/projects`, `/people` | the lists | `lists.entries` |

### 6.2 Capture, done and snooze

| Request | Does | Operations |
|---|---|---|
| `POST /capture` | a text in plain Spanish, as if written to the bot; returns what was made and what it asks | `capture.capture` |
| `POST /capture/parts/{id}` | answers or removes what capture asked | `capture.confirm_part`, `capture.remove_part` |
| `POST /items/{id}/done`, `/drop` | with the balance choice for money items | `ledger.done`, `ledger.drop` |
| `POST /items/{id}/undo-done`, `/undo-drop` | | `ledger.undo_done`, `ledger.undo_drop` |
| `GET /items/{id}/snooze-choices`, `POST /items/{id}/snooze`, `/undo-snooze` | | `follow_up.snooze_choices`, `snooze`, `undo_snooze` |
| `POST /items/{id}/keep`, `/reschedule`, `/skip-once`, `/swap-turn` | | `follow_up.*` |

### 6.3 Editing and money

| Request | Does | Operations |
|---|---|---|
| `POST /items`, `PATCH /items/{id}` | title, note, category, project, urgent, private | `items.create`, `items.edit` |
| `PUT`/`DELETE /items/{id}/dates`, `/people`, `/links` | | `items.set_date`, `add_person`, `remove_person`, `link`, `unlink` |
| `PUT /items/{id}/pace`, `/repeat`, `/turns`, `/waits-for`, `/on-ignore`, `/moment`, `/needs-home` | | `follow_up.set_*`, `availability.set_moment`, `set_needs_home` |
| `PUT`/`DELETE /items/{id}/money` | direction, currency, total, usual amount | `ledger.set_money`, `remove_money`, `set_usual_amount` |
| `POST /items/{id}/entries`, `POST /entries/{id}/reverse` | | `ledger.record`, `reverse` |
| `POST`/`PATCH /categories`, `/projects`, `/people`; `DELETE`, `/restore` | a delete is what the bot does: a category is removed, the others archived | `lists.*` |

Where the bot joins several operations in one tap (held money, a payment above the balance), the API calls the same
function; if it lives in a Telegram screen module, it moves to a plain one first.

### 6.4 Settings, week and trips

| Request | Does | Operations |
|---|---|---|
| `GET /settings`, `PUT`/`DELETE /settings/{key}` | every setting; delete restores the default | `Registry` |
| `PUT /timezone` | | `accounts.set_timezone` |
| `GET /week`, `PUT /week/{kind}` | the whole set of blocks of one kind | `availability.week`, `set_blocks` |
| `POST /days-off`, `DELETE /days-off/{id}` | | `availability.add_day`, `remove_day` |
| `GET`/`POST /trips`, `PATCH`/`DELETE /trips/{id}` | with the review of what a trip pauses | `availability.add_trip`, `edit_trip`, `remove_trip`, `review` |

Before this group lands, two faults that are harmless while the bot is the only writer are fixed (`plan-r1.md`):
the week buttons read the blocks before taking the schedule lock, and «Cambiar fechas…» locks in the reverse order of
removing a trip.

## 7. Keys

| Where | Command or screen |
|---|---|
| Terminal | `deploy.sh admin create-api-key --name casa [--private]`, `list-api-keys`, `revoke-api-key --name casa` |
| Telegram | `/ajustes`, «Llaves de la API», owner only: name, «ve privados», created, last used; «Revocar» asks once |

A revoked key stops working on its next request. A key is never shown or sent in a chat.

## 8. Privacy and safety

- Logs carry `user_id`, the key id, method, route pattern and status. Never the key, a body, a query string, a title,
  an amount or a phone number.
- A request body has a size limit, a named value.
- No cross-origin headers: a web page cannot use the API from a browser.
- **A key is as powerful as the owner in the bot.** It can change money records, settings and items. Without
  `--private` it still reads money, people and their phone numbers of items that are not private.
- The tables of an API test include a private item with money, a person, a link and a mention, so a new read cannot
  forget the filter unnoticed.

## 9. Acceptance

Each is an automated test against a real PostgreSQL.

| # | Given | Then |
|---|---|---|
| R1 | no key, a wrong one, a revoked one | 401, the same body |
| R2 | a disabled user's key | 401 |
| R3 | two users with data | a key reads and changes only its user's rows |
| R4 | a key without `--private` and a private item | absent from every read in section 5, totals included; 404 by id |
| R5 | that key, «🔒 cita médica el viernes» | 403, nothing stored |
| R6 | the same request twice with one `Idempotency-Key` | one effect |
| R7 | a change without `Idempotency-Key` | 422 |
| R8 | an entry written after the item was read, then `done` with the old `seen` | 409 |
| R9 | «pagar la luz mañana» to `/capture` | the item the bot would make |
| R10 | a request that fails in the database | no input or database text in the answer or the log |
| R11 | the default configuration | the port is published on `127.0.0.1` only |
| R12 | `app`, as any user | changing `can_see_private` or `key_hash` fails |
| R13 | «Revocar» in Telegram | the next request with that key gets 401 |

## 10. Boundaries

- **Always:** an endpoint calls an operation; rules live in the module that owns them, never only in `api`.
- **Ask first:** a new dependency, role, pre-login function or grant; an endpoint outside section 6.
- **Never:** store or log a key; answer anything but `/health` without one; publish a public address.

## 11. Decided unless you change it

| # | Choice |
|---|---|
| D1 | FastAPI with `uvicorn` (two new dependencies): it checks input and writes the API's description from the code |
| D2 | Its `/docs` page is off by default; a value turns it on |
| D3 | No rate limit: the keys are too long to guess, and only this machine reaches the API |
| D4 | Keys do not expire; revoke them |
| D5 | Old `failed` outbox rows stay, and `delivery.failed` and `retry` get no endpoint: the bot has no screen for them |
| D6 | Home Assistant uses its own REST sensor and command; no add-on is written |

Trying it with Home Assistant needs the app installed on this machine (the postponed install), or a disposable copy
started for development with no real data.

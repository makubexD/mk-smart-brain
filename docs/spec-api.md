# Spec: api

Module `api`, phase 10 of `docs/plan-r1.md`, release R1. Status: **approved** by the owner on 2026-12-27.
Builds on `accounts`, `operations`, ADR-10 and ADR-13.

## 1. Scope

An HTTP API over what the bot does, so other programs of the owner can read and change the same data. No integration
is fixed yet; it is tried with Home Assistant and with a script of the owner's own.

Decided by the owner on 2026-12-27:

| # | Question | Decision |
|---|---|---|
| Q1 | What connects first | Nothing specific: a general API |
| Q2 | What it may do | Everything the bot does, money, editing, deleting and settings included |
| Q3 | Private items | Hidden, unless the key was created with permission to see them |
| Q4 | Reach | This machine only; the home network is a switch the owner turns on |
| Q5 | Keys | Created in the terminal; listed and cancelled in the terminal or Telegram |

Not here: a public address (R2), a web app (`screens`), an MCP server (after R1), webhooks, API keys made by the API,
the backup account and schedule, the Google sign-in and the backup screen.

## 2. Data

Both tables follow the isolation contract of `accounts` section 3.

| Table | Field | Rule |
|---|---|---|
| `api_key` | `name` | unique among the user's keys that are not revoked: «casa», «visa» |
| | `key_hash` | SHA-256 of the key, unique. The key itself is never stored |
| | `can_see_private` | set at creation, never changed |
| | `created_at`, `last_used_at`, `revoked_at` | |
| `api_request` | `key_id`, `idempotency_key` | unique together; the value has a length and character limit |
| | `request_hash`, `status`, `result` | hash of method, route and body; the ids the answer is rebuilt from |
| | `created_at` | rows are kept for a named number of days |

- A key is `brain_` and 32 random bytes in base64url. It is printed once. Losing it means making another.
- Only `owner` inserts keys, from the `admin` container; `create-api-key` finds the owner through the `app` connection.
- `app` reads every column of `api_key` except `key_hash`, and updates only `last_used_at` and `revoked_at`. A policy
  or trigger makes revoking one-way.
- `items` gain a **version**: `updated_at`, set by a change to the item's own fields, dates, people, links, money and
  entries, repeat, turns, wait, pace, availability, snooze or state. Computed values (next reminder, unpaid dates, snooze
  choices) and the names of other records do not change it. It is compared for equality only.
- `app` can read, insert and delete its `api_request` rows, and deletes the old ones during a later write.
- New pre-login function, **which needs the owner's approval** (`accounts` section 8):
  `resolve_api_key(hash)` returns user id, key id and `can_see_private` of a key that is not revoked, of an active
  user. `SECURITY DEFINER`, owned by `resolver`, executable by `app` only.

## 3. Running

- A new Compose service `api`, the same image, database role `app`, with its own `config/api/`. It mounts no `state/`.
- It is on `data` and on a network of its own that publishes its port; it needs no other way out.
- The published address is `127.0.0.1:8765` (inside the container it listens on all addresses). The home network is
  turned on in `$BRAIN_HOME/network.env`, with **one** address of the machine and a port, and a `deploy.sh` command
  that recreates only `api`. Only a private IPv4 address is taken (section 10); `0.0.0.0`, `::` and public ones are refused. If that address is gone, only `api` fails to start, and an
  update still succeeds.
- **On the home network the key travels as plain HTTP**, and Docker's published ports are not filtered by `ufw`. The
  README says both beside the switch.
- `deploy.sh status`, `logs`, `restart` and `stop` cover `api`. It is started apart from the other services, so
  `update` only warns if it did not start.
- `api` is not part of `vivo`, whose alarm means reminders stopped. `jobs` calls `/health` over `data` and pings an
  optional `ping_api` check (`operations` section 5 gains the row).

## 4. Rules for every request

- `Authorization: Bearer <key>`. Missing, malformed, wrong or revoked: 401, with no difference between them. A
  malformed key is refused without asking the database. `last_used_at` is written apart, at most once a minute.
- The user comes from the key, never from the request. It is set through the one function of `accounts`.
- JSON in and out, under `/v1`. Dates are `YYYY-MM-DD`; instants carry an offset. Money is a decimal string with its
  currency, never a float.
- Ids are parsed to UUIDs before any query. A body has a size limit, applied before it is read.
- **One effect.** A request that changes something needs `Idempotency-Key`. The `api_request` row is written in the
  operation's own transaction, after a lock on the key. A repeat returns the same status and ids, with their current content and
  through the private filter again; the same key with another body is 409. A `request_key` given to `ledger` and the
  source key of `capture` hold both the key id and the value (`api:<key id>:<value>`), never `ledger:`.
- **Nothing changes unseen.** Every change to an existing item sends the item's version, read before the rest of the
  item. The operation compares it after taking its locks, in its usual order (waits, then items by id); otherwise 409. The week has a version of its own. `seen` is required with
  «forgive», «the rest» and a payment above the balance.
- **Telegram stays right.** Every change to an item marks its sent messages to be edited, in one shared place.
- One database connection per request, with lock and statement timeouts. A deadlock is retried once, then 503. At
  most `max_connections` are open at once (20), so that requests, with a key or without, leave PostgreSQL to the other
  processes; one more is 503.
- Lists take `limit` and `offset`; the default and the maximum are named settings.
- Errors are `{"error": "<code>"}`, with named fields where the client needs them (the balance left, the people to
  choose from, the day to confirm), and no database text, input or titles:

| Status | When |
|---|---|
| 401 | no usable key |
| 403 | the key may not do this (private items) |
| 404 | it does not exist, is not the user's, or is private and the key may not see it |
| 409 | stale version, reused `Idempotency-Key`, or the item's state refuses it |
| 422 | a value cannot be accepted |
| 503 | busy; try again |

The framework's own answers for a bad body and an unexpected error are replaced, its access log is off, and tracebacks
are not logged.

## 5. Private items

For a key without `can_see_private`, a private item does not exist:

- It is left out of every list, of today, of every count, of money totals, open balances and money held, of each
  item's links, mentions and «waits for», and of what a trip would pause.
- An answer to a capture question («¿cuánto me debe Ana?») does not count it, and capture never offers a payment or a
  deposit on it, nor makes another item wait for it. It does not save a person it needs under a name, or other word,
  only private items use.
- Every item id in a request (path, body, part choice, the item of an entry) is checked in the same transaction:
  404 if private. No answer carries its id, a refusal included.
- People, projects and categories used only by private items are left out, as in the export of `operations`: no list,
  answer or choice offers them, and their id is 404. Creating the same name is refused as taken without saying more,
  which does show that the name exists; this is accepted. Nor does capture offer to create a project of that name.
- Two refusals also show that something private exists, without naming it, and are accepted: a wait refused as a
  cycle that goes through a private item, and money kept for a person refused because a private item already holds
  theirs. Capture then keeps the line without recording the money, and the client is told it was not recorded.
- Capture offers neither to add nor to pick a person whom only private items use, which shows that the name exists;
  this is accepted.
- Taking a person, project or category off a public item shows whether a private item uses it: if it does and no
  public item still does, the entry leaves the lists and the key cannot put it back. This is accepted.
- Creating a private item, making one private («🔒», «privado» or the field) or removing the mark: 403, nothing stored.

This is one value passed through `views`, `ledger`, `capture`, `availability` and `follow_up`, none of which filters
today. It is not a database policy: that would stop private items' reminders. With such a key, totals can differ from
the bot's.

## 6. Endpoints

Five phases, each its own pull request, in this order. Paths are under `/v1`.

### 6.0 Groundwork, no endpoint

Many rules live in the Telegram modules, so calling the plain operations would skip them. They move to plain modules,
the bot calls them, and its tests do not change. Then the item version and the private filter.

| Rule | Now in |
|---|---|
| Only an open item is edited, paid or rescheduled | `view_taps`, `answers` |
| Only a reversible entry is reversed | `view_money` |
| «✓» on a bill asks the amount and records the payment of that date | `item_taps` |
| A repeating item cannot be done twice from one old view | `item_taps` |
| Changing a date keeps its hour or range; which roles are allowed | `view_taps` |
| Replacing the other side of money; removing the last «with» person ends turns | `view_taps` |
| The same turn length does not restart turns; a trip choice keeps a confirmed pause | `view_taps` |
| Changing direction or currency keeps an advance's total | `view_money` |
| Undoing a snooze works out the earlier state itself | `item_taps` |
| Two trips never share days | `trip_taps` |

### 6.1 Keys, process and reading

| Request | Does | Operations |
|---|---|---|
| `GET /health` | says it is up; needs no key and tells nothing else | |
| `GET /today` | what «Hoy» shows: overdue, then dated today, then the rest, each by date | `views.today`, `views.count_today` |
| `GET /items` | open, done or dropped; by category, project, person, dates | `views.listing`, `views.count` |
| `GET /items/{id}` | version, dates, people with contact links, money, links, repeat, next reminder, unpaid dates, snooze choices | `views.get`, `ledger.balance`, `follow_up.next_reminder`, `rhythm`, `owed` |
| `GET /items/{id}/history` | money entries | `ledger.history` |
| `GET /money`, `/money/held` | totals and open balances; money kept for others | `ledger.totals`, `open_balances` |
| `GET /categories`, `/projects`, `/people` | the lists | `lists.entries` |

Today, the lists and totals leave out held money, as the bot does.

### 6.2 Capture, done and snooze

| Request | Does |
|---|---|
| `POST /capture` | a text in plain Spanish, as if written to the bot; returns what was made, answered or proposed; a person the item needs is saved and comes back as a `person` part (`spec-capture.md` section 5) |
| `POST /capture/parts/{id}` | answers or removes what capture asked, with its `choice`, `above`, `seen`; a date needs `choice`, and one changed since is 409 `changed`; a `choice` that was not offered is 422, or 409 with the people when several share the name; a `new_project` part is confirmed with no `choice` |
| `POST /items/{id}/done`, `/drop` | with `done_on` for «ayer», and the balance choice for money items |
| `POST /items/{id}/undo-done`, `/undo-drop` | |
| `POST /items/{id}/snooze`, `/undo-snooze`, `/keep`, `/reschedule`, `/skip-once`, `/swap-turn` | |

### 6.3 Editing and money

| Request | Does |
|---|---|
| `POST /items`, `PATCH /items/{id}` | title, note (replaced, or a line added), category, project, urgent, private |
| `PUT`/`DELETE /items/{id}/dates`, `/people`, `/links` | |
| `PUT /items/{id}/pace`, `/repeat`, `/turns`, `/waits-for`, `/on-ignore`, `/moment`, `/needs-home` | |
| `PUT`/`DELETE /items/{id}/money` | direction, currency, total, usual amount |
| `POST /money/held` | money kept for someone |
| `POST /items/{id}/entries`, `POST /entries/{id}/reverse` | |
| `POST /categories`, `/projects`, `/people`; `DELETE`, `/restore` | a new name is checked as the bot checks it; a delete removes a category and archives the others |

### 6.4 Settings, week and trips

| Request | Does |
|---|---|
| `GET /settings`, `PUT`/`DELETE /settings/{key}` | the settings the bot shows, without the backup ones; delete restores the default |
| `PUT /timezone` | |
| `GET /week`, `PUT /week/{kind}` | the whole set of blocks of one kind, with the week's version |
| `POST /days-off`, `DELETE /days-off/{id}` | |
| `GET`/`POST /trips`, `PATCH`/`DELETE /trips/{id}` | the coming trips; one that has ended is not found |
| `GET /trips/{id}` | the review of what the trip does to each open item: due in it, paused, or going on |
| `PUT /items/{id}/needs-home` with `trip_id`, `confirm_day` | the choice in a review; to pause a dated item, `confirm_day` is the due's last day, else 409 `needs_confirmation` with `due` |

Before this phase, two faults that are harmless while the bot is the only writer are fixed (`plan-r1.md`): the week
buttons read the blocks before taking the schedule lock, and «Cambiar fechas…» locks in the reverse order of removing a
trip.

## 7. Keys

| Where | Command or screen |
|---|---|
| Terminal | `deploy.sh admin create-api-key --name casa [--private]`, `list-api-keys`, `revoke-api-key --name casa` |
| Telegram | `/ajustes`, «Llaves de la API», owner only: name, «ve privados», created, last used; «Revocar» asks once |

A revoked key stops working on its next request. A key is never shown or sent in a chat.

## 8. Privacy and safety

- Logs carry `user_id`, the key id, method, route pattern and status. Never the key, a body, a query string, a title,
  an amount or a phone number.
- No cross-origin headers: a web page cannot use the API from a browser.
- **A key is as powerful as the owner in the bot.** It can change money records, settings and items. Without
  `--private` it still reads the money, people and phone numbers of items that are not private.
- The data of the API tests includes a private item with money, a person, a link and a mention, so a new read cannot
  forget the filter unnoticed.

## 9. Acceptance

Each is an automated test against a real PostgreSQL.

| # | Given | Then |
|---|---|---|
| R1 | no key, a malformed, wrong or revoked one | 401, the same body |
| R2 | a disabled user's key | 401 |
| R3 | two users with data | a key reads and changes only its user's rows |
| R4 | a key without `--private` and a private item | absent from every read in section 5, a capture question, a payment, a trip review, «waits for», `/people` and a question about a person only private items use included; 404 by id |
| R5 | that key, «🔒 cita médica el viernes» | 403, nothing stored |
| R6 | the same request twice with one `Idempotency-Key`, a new person or a snooze included | one effect, the same status and ids |
| R7 | a change without `Idempotency-Key`, or the same key with another body | 422; 409 |
| R8 | a repeating item done in Telegram, then `done` with the old version | 409, one completion |
| R9 | «pagar la luz mañana» to `/capture` | the item the bot would make |
| R10 | a bad body, and a request that fails in the database | no input or database text in the answer or the log |
| R11 | the default configuration; `0.0.0.0` in `network.env` | published on `127.0.0.1` only; refused |
| R12 | `app`, as any user | inserting a key, reading `key_hash`, changing `can_see_private` or undoing a revocation fails |
| R13 | «Revocar» in Telegram | the next request with that key gets 401 |
| R14 | an item renamed through the API after its reminder was sent | the message is edited |

## 10. Boundaries

- **Always:** an endpoint calls an operation; rules live in the module that owns them, never only in `api` or in a
  Telegram module.
- **Ask first:** a new dependency, role, pre-login function or grant; an endpoint outside section 6.
- **Never:** store or log a key; answer anything but `/health` without one; publish a public address.

## 11. Decided unless you change it

| # | Choice |
|---|---|
| D1 | FastAPI with `uvicorn` (two new dependencies): it checks input and writes the API's description from the code |
| D2 | `/docs` and `/openapi.json` are off; a value turns them on |
| D3 | No rate limit: keys cannot be guessed, and by default only this machine reaches the API |
| D4 | Keys do not expire; revoke them |
| D5 | Old `failed` outbox rows stay, with no endpoint: the bot has no screen for them |
| D6 | Home Assistant uses its own REST sensor and command; no add-on is written |
| D7 | Archiving people and projects and removing a category have no bot screen; the API offers them, with restore, as additions. No rename |

Trying it with Home Assistant needs the app installed on this machine (the postponed install), or a disposable copy
started for development with no real data.

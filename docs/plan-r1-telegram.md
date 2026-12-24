# Plan: R1 phase 8a, the Telegram bot

Phase 8a of `docs/plan-r1.md`. Spec: `docs/spec-telegram.md`. Branch: `feat/r1-telegram`, from `main`.

Covers G1-G6, G8-G13 and accounts A10 and A14, against a fake Bot API: the adapter, the `bot` and `sender` commands,
what a typed message gets back, and the buttons of replies, reminders and the morning check.

Left to phase 8b (`plan-r1-telegram-screens.md`, written after this one is merged): `bot_prompt` and every question
the bot asks (G7), swipe-replies to reminders (G14, G15), the bottom buttons, the commands and lists (G16), settings,
the week, money screens and the replay of the 17 examples.

## Rules for every step

- Claude only: nothing goes to `mk-exec`. Commit trailer: `Route: inline:worker unavailable`.
- Test first. Data is invented; no secrets or personal data in any file (the repository is public).
- Logs and error messages carry ids and codes only: never titles, names, message text, the token, a URL that holds it,
  or provider text.
- No `now()`, `current_date` or `current_timestamp` in SQL; Python passes the instant in. Only `brain/clock.py` reads
  the time.
- No test calls the real Telegram: every test uses `tests/fake_bot_api.py`.
- A step runs its own tests only. The whole suite runs once, at the finish.
- New tests use the shared `database` fixture with their own user ids where they can, as CI has a time limit.
- The bot holds no rules: a button or a message calls an operation of its module. An operation used inside another
  transaction is its `_in` form, called under `as_user`.
- A module that shows text declares its keys in `brain.texts`, adds itself to `texts.MODULES` and adds the keys to
  `src/brain/text/es.toml` in the same step; `tests/test_texts.py` stays green.
- No migration, no new role and no new grant.

## Modules

| Module | Holds |
|---|---|
| `brain/bot_api.py` | one call to the Bot API and its errors. No database, no words |
| `brain/callbacks.py` | pure: `callback_data` to an action and back |
| `brain/layout.py` | pure: a `channel.Message` and its facts to text and keyboard |
| `brain/line_facts.py` | reads what the buttons of a line need |
| `brain/telegram_channel.py` | the `channel.Channel` of Telegram |
| `brain/bot.py` | the update loop, who sent it, and where it goes |
| `brain/replies.py` | what a message captured gets back, and the taps on its parts |
| `brain/item_taps.py` | the buttons of reminders and the morning check |

## Decisions made in this plan

What the specs leave open. Change any of them here before `/next`.

| Choice | Value |
|---|---|
| HTTP | `httpx`; tests use `httpx.MockTransport`. The `httpx` and `httpcore` loggers are set to `CRITICAL`, as they log the URL, which holds the token |
| Token | `bot_token` in `bot.toml` and in `sender.toml`; the variable `BRAIN_BOT_TOKEN` wins |
| `callback_data` | `code:part:part…`; a uuid is its 16 bytes in URL-safe base64 without padding (22 characters); a day is `date.toordinal()` |
| An edit after a tap | the tap's transaction marks the message (`outbox.stale_at`) and the bot then runs `delivery.edit_next` at once; the sender covers what fails |
| Undo of a snooze | stays on the line, built from `follow_up`: the previous pause is taken as none, so undoing a second snooze leaves the item not snoozed |
| Undo of a skip | none, as the specs name done, snooze and drop only |
| Morning check | its text is never rebuilt. Its items are those of the keyboard the tap came with; each button is drawn again from the database: «☐ title», or «Deshacer: title» once ticked |
| Old morning check | each tick carries the day it would close (a one-off: the item's own date). If that moved, `bot.gone` and nothing is written. A done of today does not move it, except for a repeat counted from the day it was done, where today's done stands for yesterday too |
| Done with money left | the bot asks «Pagado» / «Me lo perdonaron»; the balance written is the one at that second tap, and the reply shows it. **Owner: confirm** (or refuse the tap when it changed) |
| A repeating bill | no ✓ until 8b can ask the amount (nothing sets `usual_amount` yet) |
| «Otra fecha», «Editar» | 8b, with the questions |
| A trip's return, a day of the month | 8b; until then the part has no button |
| A typed command | `/start`, `/ayuda` and any other `/…` show the help; a command is never captured |
| When a message is read | dates are read from `message.date`, so «mañana» sent while the machine was off keeps its day; writes and taps use `clock.now()` |
| Refusals on a tap | `ValueError` and `NotFound` answer `bot.gone`, remove or redraw the buttons, and are never counted as a failed update |
| A reply that Telegram refuses | logged and the update confirmed: what was saved is never reported as not saved |
| A reply to a reminder | captured as a new item until 8b |
| Repeated `update_id` | skipped while the process runs; after a crash the operations' own keys give one effect |
| Undated items after a wait; an edit after an old question | unchanged (remind as soon as the wait ends; remind at once). **Owner: confirm** |

## Texts (**owner: check the wording**)

| Key | Text |
|---|---|
| `bot.done` / `bot.tick` | `✓ Hecho` / `☐ {title}` |
| `bot.hour` / `bot.later` / `bot.tomorrow` | `1 hora` / `Más tarde` / `Mañana` |
| `bot.more` / `bot.back` / `bot.undo` | `Más` / `Volver` / `Deshacer` |
| `bot.drop` / `bot.keep` / `bot.skip` / `bot.swap` | `Dejar` / `Mantener` / `Saltar esta vez` / `Cambiar turno` |
| `bot.snooze_all` | `Posponer todo` |
| `bot.write_whatsapp` / `bot.write_telegram` | `Escribirle (WhatsApp)` / `Escribirle (Telegram)` |
| `bot.undo_named` | `Deshacer: {title}` |
| `bot.not_close` / `bot.forgave` / `bot.returned` | `No cerrar` / `Lo perdoné` / `Devolví` |
| `bot.kept` / `bot.swapped` | `Se mantiene` / `Turno cambiado` |
| `bot.settled` | `Con ese pago queda cerrado: {title}` |
| `bot.released` | `Ya no esperan a «{title}»: {titles}` |
| `bot.above_balance` | `El pago es mayor que el saldo: quedan {amount} {currency}` |
| `bot.tap_failed` | `No pude hacer eso. Inténtalo otra vez.` |
| `bot.done_group` / `bot.more_group` | `✓ {title}` / `⏰ {title}` |
| `bot.undone` / `bot.saved` (added at the review) | `Deshecho` / `Guardado` |
| `bot.late` | `(atrasado: era para las {time})` |
| `bot.late_many` | `(atrasado: era para las {time}; se juntaron {count} avisos)` |
| `bot.below` | `↓ recordado más abajo` |
| `bot.state_done` / `bot.state_dropped` | `✓ Hecho` / `Dejado` |
| `bot.state_snoozed` / `bot.state_skipped` | `⏰ Pospuesto` / `Saltado` |
| `bot.owed` | `Debes: {dates}` |
| `bot.ask` | `Sigue pendiente, ¿qué hago?` |
| `bot.check_top` / `bot.check_bottom` | `Ayer quedó pendiente:` / `Toca lo que sí hiciste.` |
| `bot.turn` | `Te toca: {title}` |
| `bot.already` / `bot.gone` | `Ya estaba hecho` / `Eso ya no aplica` |
| `bot.money_left` | `Queda un saldo de {amount} {currency}. ¿Qué pasó?` |
| `bot.paid` / `bot.forgiven` / `bot.keep_money` | `Pagado` / `Me lo perdonaron` / `Dejar y mantener saldo` |
| `bot.recorded` | `Anotado: {amount} {currency}` |
| `bot.not_saved` | `No pude guardar ese mensaje. Vuelve a escribirlo.` |
| `bot.no_files` | `Todavía no guardo archivos` |
| `bot.help` | `Escribe lo que quieras recordar, por ejemplo: «pagar la luz el viernes», «llamar a mamá cada 3 días», «Ana me debe 50 soles».` |

Step 3 declares every `bot.*` key above; later steps only use them. Step 9 adds the `reply.*` texts, listed there.

## Step 1: The Bot API client `[inline: worker unavailable]`

Files: `pyproject.toml`, `uv.lock`, `src/brain/bot_api.py`, `tests/fake_bot_api.py`, `tests/test_bot_api.py`.

`uv add httpx`. `BotApi(token, client: httpx.Client)` with `call(method, params=None, timeout=10.0)`, a `POST` with a
JSON body to `https://api.telegram.org/bot<token>/<method>` that returns `result`. It raises `Refused(code: int,
retry_after: int | None, not_modified: bool)` for a `{"ok": false}` answer and `Unreachable(code: str)` for a
transport error, a 5xx or a body that is not the JSON expected (`code` is the class name or the status). Neither
message, `repr` nor `__cause__` holds the token or Telegram's description (`raise … from None`). The module sets the
`httpx` and `httpcore` loggers to `CRITICAL`. `FakeBotApi` is a `MockTransport` handler: records `(method, params)`,
answers queued replies, else `ok` with increasing `message_id`, and serves `getUpdates` from a list by `offset`.

Cases: success returns `result`; 429 gives `Refused(429, retry_after=n)`; 401, 403 and 400 give `Refused` with that
code; «message is not modified» sets `not_modified`; 502, a timeout and a non-JSON body give `Unreachable`; no
exception text, `repr` or captured log at `DEBUG` contains the token.

Test: `uv run pytest -q tests/test_bot_api.py`

## Step 2: The button codec `[inline: worker unavailable]`

Files: `src/brain/callbacks.py`, `tests/test_callbacks.py`.

`pack(code: str, *parts: uuid.UUID | int | str) -> str` and `unpack(data: str) -> tuple[str, list[str]]`, with
`to_id(text) -> uuid.UUID` and `to_int(text)`. A uuid is 22 characters of URL-safe base64. `pack` raises `ValueError`
over 64 bytes or for a part that holds `:`. `to_id` and `to_int` raise `ValueError` on anything else, and their
message does not quote the input.

The codes, one per action, are constants here with the parts of each:
`d` item count · `dp` `df` item count (done, paid or forgiven) · `du` item completion · `s` item `h|l|t` revision ·
`su` item revision · `n` item (do not close) · `tu` outbox item day · `sa` (show «Posponer todo») · `sA` `h|l|t` · `m` item · `b` · `x` item · `xk` `xf` item · `xu`
item · `k` item revision · `sk` item day · `w` item day · `t` outbox item count day · `pr` part · `pc` part choice.

Cases: each code round-trips; the longest of each is at most 64 bytes with a count of 999999 and a day of 3000000
(G8); 65 bytes raises; a short, long or non-base64 id raises; a non-number raises.

Test: `uv run pytest -q tests/test_callbacks.py`

## Step 3: Laying out a reminder `[inline: worker unavailable]`

Files: `src/brain/layout.py`, `src/brain/text/es.toml`, `src/brain/texts.py`, `tests/test_layout.py`.

Pure. `Facts(count, revision, day, repeats, bill, turn_anchor, completion_id, closing, ticked)` (`day` is 0, `turn_anchor`
and `closing` None when there is none) and `render(message: channel.Message, facts: Mapping[uuid.UUID, Facts], tick_counts, zone) ->
tuple[str, list[list[dict]]]`. A button is `{"text", "callback_data"}` or `{"text", "url"}`. No `parse_mode`: text is
sent as it is.

- A line is its title, then the late notice (`late_since` shown as `HH:MM` in `zone`, with `count` when above 1), then
  `owed` dates, then its state. An `ask` line adds `bot.ask`.
- `live`, message of one line: `[✓ Hecho] [1 hora] [Mañana] [Más]`; of several: `[✓ title] [⏰ title]` per line, the
  title cut to 20 characters, and `[Posponer todo]` when `snooze_all`. A `bill` has no ✓.
- `ask`: `[Mantener] [Dejar]`. `turn`: `[✓ Hecho] [Cambiar turno]`.
- `done`: `[Deshacer]` (`du`), none without a `completion_id`. `dropped`: always `xu`, which also reverses a
  write-off made by the drop. `snoozed`: `[Deshacer]` (`su`). `below` and `skipped`: none.
- Contact links: one row of `url` buttons per line that is `live`, labelled by `Link.kind`.
- `check`: the two check texts around the titles, one button per line, no links: `☐ title` (`t`), or `Deshacer: title` (`tu`) when `ticked`. `render` takes
  `check_days: Mapping[item, int]`, which wins over `closing` for the day in both buttons. A `bill` has no button.
- `options(line, facts)`: the «Más» keyboard: `[1 hora] [Más tarde] [Mañana]`, then `[Dejar] [Saltar esta vez if
  repeats and not bill] [Volver]`.
- `fits(text) -> bool`: at most 4096 UTF-16 code units.

Cases: one test per bullet above with the exact buttons; a title of `<b>*_` appears unchanged; a grouped message of 8
lines at the longest ids keeps every `callback_data` within 64 bytes; `tests/test_texts.py` passes.

Test: `uv run pytest -q tests/test_layout.py tests/test_texts.py`

## Step 4: What the buttons need `[inline: worker unavailable]`

Files: `src/brain/line_facts.py`, `tests/test_line_facts.py`.

`facts(conn, user_id, message) -> tuple[dict[uuid.UUID, Facts], dict]` under the caller's `as_user`, reading only:

- `count`: completions of the item whose `request_key` does not hold `tg:tick:`, undone ones included.
- the tick count: all completions of the item (`render`'s `tick_counts`).
- `revision`: `follow_up.snooze_revision`. `day`: the occurrence day's ordinal
  (`occurrences.occurrence_of`), else 0. `repeats`; `bill`: repeats and has a `money` row.
- `turn_anchor`.
- `completion_id`: of the completions not undone that make the line's `outbox` row done (the rule of
  `messages._was_done`), the latest one that is not a tick, else the latest.
- For a check row only: `closing`, the day a tick would close (`states.closing_of` with `done_on` the day before the
  check, except that a `repeat_from = 'done'` repeat gives its occurrence day; a one-off: the first day of its date in
  the order of `occurrences.ROLES`, 0 when it has none), and `ticked`, a completion not undone with a tick key: one starting `tg:tick:<outbox>:<item>:`, or
  `ledger:rest:tg:tick:<outbox>:<item>:` when the tick recorded the rest of the money. `count` leaves both out.

Every query filters by `user_id`. No lock is taken.

Cases: a new item gives zeros; after a done and its undo `count` is 1 and `completion_id` None; a tick key counts for
ticks only; after today's done and yesterday's tick the reminder's `completion_id` is today's; `closing` is the same
before and after today's done; a repeating item with money is a `bill`; a turn item gives its anchor; another user's
item is not read.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_line_facts.py`

## Step 5: The Telegram channel `[inline: worker unavailable]`

Files: `src/brain/telegram_channel.py`, `tests/test_telegram_channel.py`.

`TelegramChannel(api, open_conn: Callable[[], ContextManager[Connection]], timeout: float)`, `name = "telegram"`.
It opens its own `app` connection per call, so it never shares the sender's transaction. `can_send(user_id)`: a
`telegram` identity exists. `send` and `edit` read the chat id, the time zone and the facts, call `layout.render`,
then `sendMessage` or `editMessageText` with `reply_markup` and `timeout`. `fits` renders with the longest facts and
checks `layout.fits`. A morning check is never edited, as `delivery` never asks.

| Answer of the API | `channel` answer |
|---|---|
| `message_id` | `Sent(str(message_id))` |
| 429 | `Wait(retry_after or 30)` |
| 401, 404 | `Misconfigured(code)` |
| 403 | `Blocked()` |
| «message is not modified» | `Sent` (edit only) |
| other 4xx | `Rejected(code)` |
| `Unreachable` | `Transient(code)` |

Cases: one per row; an edit sends the given `message_id` and the user's chat id; no identity gives `can_send` False;
`delivery.send_next` with this channel and the fake API sends a due reminder and marks the row `sent`.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_telegram_channel.py`

## Step 6: The `sender` command `[inline: worker unavailable]`

Files: `src/brain/sender.py`, `src/brain/__main__.py`, `sender.example.toml`, `tests/test_sender.py`.

`sender.Config` gains `bot_token` (`repr=False`): the variable `BRAIN_BOT_TOKEN`, else the key `bot_token` of
`sender.toml`. `python -m brain sender [--once]` sets logging as `ticker` does, silences `psycopg`, builds
`TelegramChannel` with `send_timeout` and runs `sender.run`.

Cases: the variable wins over the file; neither gives `ConfigError` naming `bot_token` and no value; `--once` with the
fake API prints `sent: 1` for one due row; the file's other DSNs are not read.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_sender.py`

## Step 7: The update loop `[inline: worker unavailable]`

Files: `src/brain/bot.py`, `tests/test_bot_updates.py`.

`Bot(api, connect, clock, chat, holidays, settings, handlers)` with `poll_once(offset) -> offset` and `run()`;
`connect()` opens the `app` connection, again after it breaks. `handlers.message(conn, user_id, message)` and
`handlers.tap(conn, user_id, callback)` are injected. They commit, then return what to send (messages, edits, the
toast), which the bot sends.

- `getUpdates` with `offset`, `timeout=long_poll`, `allowed_updates=["message", "callback_query"]`, HTTP timeout ten
  seconds above it.
- Only a private chat. The sender is `from.id`, resolved with `accounts.resolve_identity`. None (stranger, disabled):
  confirmed with no reply and nothing stored. Edited messages and other kinds: confirmed, ignored.
- An update of a known user sets `blocked_at` to NULL for `telegram`.
- A tap is always answered with `answerCallbackQuery`; an error from that call alone is ignored.
- Confirmed (`offset = update_id + 1`) only after it is handled. A repeated `update_id` of this process is skipped.
- A connection that is broken or cannot be opened, `Unreachable`, 401 or 404: nothing is confirmed; `run` reconnects
  and backs off (1 s doubling to 60 s). `Refused(429)`: wait `retry_after`, not counted. Another
  `psycopg.OperationalError` on a live connection (deadlock, cancelled query) is counted as below.
- Any refusal of `getUpdates` itself (400, 409 for a second bot or a webhook): back off and log the code.
- A `Refused` of a send or edit after the handler committed (other than 429, 401 and 404): logged by code, the update confirmed.
- `Refused(403)`: confirmed.
- Any other exception: counted by `update_id`; on the `update_tries`th it is confirmed, logged by id and error type,
  and the user gets `bot.not_saved` for a message, `bot.tap_failed` for a tap. Later updates carry on. Under the limit, the loop stops at that update and tries
  it again next poll.

Cases: G5 (three tries, told once, the next update handled), G6 and A10 (stranger, group, disabled user: no API call
but `getUpdates`), G10 (`blocked_at` cleared), G13 (the connection broken or refused: offset unchanged, then each
update handled once), a handler that always raises `QueryCanceled` is given up after three tries, 409 backs off, a
refused reply confirms the update and sends no `bot.not_saved`, G4 (a new `Bot` with the same offset handles it again), a repeated `update_id` handled once,
429 not counted, logs hold no message text.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_bot_updates.py`

## Step 8: The `bot` command `[inline: worker unavailable]`

Files: `src/brain/bot.py`, `src/brain/__main__.py`, `bot.example.toml`, `tests/test_bot_config.py`.

`bot.load_config()` reads `bot.toml` only: `app_dsn`, the token as in step 6, and the numbers `long_poll_seconds` (30),
`update_tries` (3, a whole number), `send_timeout_seconds` (10). `python -m brain bot [--once]` checks the DSN with
`check_dsn` and `connect_as(..., "app", ...)`, silences `psycopg`, and runs. `--once` and a clean stop end
with `getUpdates(offset, timeout=0)`, or the last update is delivered again. Until steps 10 and 11 the handlers do
nothing but `bot.help`.

Cases: a missing token or DSN is a `ConfigError` without values; `bot.toml` with `superuser_dsn` does not have it
read; `update_tries = 2.5` is refused; `--once` handles the fake's updates, confirms them with a last `getUpdates` and exits.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_bot_config.py`

## Step 9: What a captured message gets back `[inline: worker unavailable]`

Files: `src/brain/replies.py`, `src/brain/text/es.toml`, `src/brain/texts.py`, `tests/test_replies.py`.

`reply(conn, user_id, result) -> tuple[str, keyboard]` for `Captured`, `Proposed` and `Answer`, and
`of_source(conn, user_id, source_key)`, which renders `Captured` and `Proposed` from the stored item and parts, so an
edited reply and the first one come from one function. Titles are cut at `line_max_chars`, and lines that would not
`layout.fits` are left off. Under the caller's `as_user`; reads only.

- `Captured`: `Guardado: {title}`, one line per part not removed, then a `[✕ …]` (`pr`) button per `applied` part and
  the confirm buttons (`pc`) of each `offered` one.
- Lines and remove labels by kind: date `📅 {role} {day}` («vence», «aviso», «es el», «desde»), person `👤 {name}`,
  category `🏷 {name}`, project `📁 {name}`, urgent `❗ urgente`, lock `🔒 privado`, repeat `🔁 {words}`, pace
  `⏱ {words}`, on_ignore («insistir», «no preguntar»), turn `🔄 por turnos`, moment `🕒 {words}`, money `💰 {direction}`, amount
  `💰 {amount} {currency} ({direction}), sin confirmar`, wait `⏳ espera a {title}`. Days are written `vie 15 ene`,
  with the year when it is not the current one.
- Offered: amount `[Confirmar monto] [Cambiar moneda]` (the choice is a currency of `[currencies]`); direction
  `[Lo debo] [Me deben] [Lo guardo] [Adelanté]`; person, one button per name; new_person `[Agregar {name}]`; pay_item,
  one button per pay item and none without one; payment, one per offered item title; deposit, week, day_off and
  timezone, `[Confirmar]`; trip, no button.
- `day_off` applied with an `id`: `[✕ Día libre]`; with none, no button.
- A `date` with `other` adds `[Era {time}]` (`pc`): whichever of the part's two times the item does not have now, read
  from the item; the choice is that time as `HHMM`.
- `{words}` of repeat, pace and moment are keys too: «cada {n} días|semanas|meses|años», «cada {n} horas», «cuando
  esté libre» and the like, one key per stored value (**owner: check the wording**).
- `Answer`: `balance` and `totals` as one line per currency, `missing amount` items by title; `no_one`: `No tengo a
  nadie con ese nombre`; `which_one`: the names, one per line.
- Not understood (`understood` False): `Guardado: {title}` with no buttons.

Every label is a key in `es.toml` (`reply.*`), written as above (**owner: check the wording**).

Cases: a golden text and keyboard for the example of the spec, section 4; one per part kind and per `Answer` kind,
with invented names; `of_source` equals `reply` for `Captured` and `Proposed`; a title of 10,000 characters still
fits; a removed part has no line; all `callback_data` within 64
bytes; `tests/test_texts.py` passes.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_replies.py tests/test_texts.py`

## Step 10: Typed messages `[inline: worker unavailable]`

Files: `src/brain/bot.py`, `src/brain/capture.py`, `tests/test_bot_messages.py`.

`handlers.message`: text starting `/` sends `bot.help`. A photo, voice, audio, video, sticker or document sends
`bot.no_files`; its caption, if any, is captured before that is sent. Anything else with text, forwarded or a reply included, goes to
`capture.capture(conn, user_id, clock.now(), text, "telegram", f"{chat_id}:{message_id}", said_at=message.date)` and
`replies.reply` is sent. `capture` gains `said_at` (default `at`): the rules read days and times from it, in
`parse.read` and the day off; every write keeps `at`.
Nothing about a forward's origin is read. A message with no text and no file (a contact, a location) sends
`bot.no_files`.

Cases: «pagar mañana» sent on one day and handled the next is due on the day after it was sent, and a time already
past raises nothing; G1 and A14 (the same update twice in one process: one item, one reply; to a new `Bot`: one item, and the same
reply again); a forwarded message captured; a photo with and without caption; `/x` not captured; a question («¿cuánto
me debe …?») answered and nothing stored.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_bot_messages.py`

## Step 11: Taps on a reply `[inline: worker unavailable]`

Files: `src/brain/replies.py`, `src/brain/bot.py`, `src/brain/capture.py`, `tests/test_part_taps.py`.

`tap(conn, user_id, at, code, parts) -> str | None`: `pr` calls `capture.remove_part`; `pc` calls
`capture.confirm_part` with the choice read by the part's kind (the `amount` currency, the `direction`, the `payment`
item, the `person`, the `new_person` none or a person, the `pay_item` item). «Cambiar moneda» only changes the
keyboard to the currencies. A `date` swap passes the button's `HHMM` as the target time. `confirm_part_in` swaps only when the item's time now is
the part's other stored time than the target; when it is already the target, or neither, it does nothing. With no
choice it toggles as today. A `payment` or amount that closed the item (the item is `done` and has a
completion not undone with key `ledger:capture:<part id>`; a bill stays open) sends `bot.settled` with `[Deshacer]` (`du`). `AboveBalance` answers `bot.above_balance`;
recording what is left is 8b. Then the message is edited with `of_source` for the part's `source_key`. `SeveralPeople`
shows a button per person. Another `ValueError` or `NotFound` answers `bot.gone` and redraws; the part stays offered.
A bad `callback_data` answers `bot.gone`.

Cases: remove a date, the title gets its words back; confirm an amount, one entry; the same tap twice, one entry;
confirm in another currency; a `date` with `other` swaps, the same tap again changes nothing, and the new button swaps back; a settling payment
sends the notice; a payment above the balance says what is left; a `day_off` removed; a refused tap leaves the
part offered; another user's part id answers `bot.gone` and writes nothing.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_part_taps.py`

## Step 12: Done and undo `[inline: worker unavailable]`

Files: `src/brain/item_taps.py`, `src/brain/bot.py`, `tests/test_tap_done.py`.

`tap(conn, user_id, at, code, parts) -> Result(toast, redraw: uuid.UUID | None, follow_up_message)`. One transaction
under `as_user`.

- `d`: `states.lock_item`; if the count of step 4 differs from the button's, or a completion with key
  `tg:done:<item>:<count>` exists, `bot.already`; else `ledger.done_in` with that key. An item that is not open:
  `bot.already` if done, `bot.gone` if dropped.
- A repeating item with money (a bill) is refused with `bot.gone`, in `d` and `dp` alike.
- `HasBalance`: a new message `bot.money_left` with `[Pagado] [Me lo perdonaron] [No cerrar]` (`dp`, `df`, `n`); for
  `owed` the second is `Lo perdoné`; for `held` the first is `Devolví` and there is no forgive. `dp` and `df` run
  `done_in` with `rest` and answer `bot.recorded`; `n` writes nothing. Each removes that message's buttons.
- Every tap follows the refusal rule of the decisions table.
- `du`: `ledger.undo_done_in`.
- After either, when nothing changed or something did: `outbox_store.mark_stale` for the item in the same transaction,
  then the bot runs `delivery.edit_next` until it returns no answer or one that is not `Sent` or `Rejected`.

Cases: G2 (two taps, one completion; undo; done again, one new completion); G3 (an old button on a repeating item:
`bot.already`, the next occurrence open); a bill is refused; `dp` after the balance reached zero answers `bot.gone`;
a money item asks, `dp` writes one repayment and closes, twice is one; `du`
of another user's completion writes nothing; after `d` the edit holds `[Deshacer]`.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_tap_done.py`

## Step 13: Snooze `[inline: worker unavailable]`

Files: `src/brain/item_taps.py`, `src/brain/layout.py`, `tests/test_tap_snooze.py`.

`s`: `follow_up.snooze_in` with `hour`, `later` or `tomorrow` and the revision; None answers `bot.gone`. `later` when
`snooze_choices_in` no longer offers it answers `bot.gone`, and «Más» and «Posponer todo» show only the choices
offered then. A repeat of a done snooze (the item is snoozed already) answers `bot.state_snoozed`, and sends `bot.ask` again if
the count has reached `snooze_limit` and `on_ignore` is not `never`. `su`: if `snooze_revision` is the button's, `undo_snooze_in(Snoozed(None, max(count - 1, 0), revision,
False))`. `Snoozed.ask` sends `bot.ask` with `[Mantener] [Dejar]` (`k` with the revision). `sa` changes the keyboard to the choices; `sA`
snoozes the items whose line is `live` in `messages.of_sent` of the tapped message (the `sent_message` with that
`provider_message_id`), each at its current revision and in a transaction of its own, as `edit_next` locks the same
`outbox` rows.

Cases: one tap, `paused_until` set and the edit shows `⏰ Pospuesto` and `[Deshacer]`; the same tap twice, one snooze;
undo restores no pause; the third snooze asks; «Posponer todo» on three lines, one a repeating item done there, snoozes the other two.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_tap_snooze.py tests/test_layout.py`

## Step 14: The other buttons `[inline: worker unavailable]`

Files: `src/brain/item_taps.py`, `tests/test_tap_more.py`.

`m`: `editMessageReplyMarkup` with `layout.options`. `b`: redraw with `messages.of_sent` for that message. `x`:
`ledger.drop_in` with key `tg:drop:<item>:<count>`, after `follow_up_store.lock_waits` and then `states.lock_item`
(that order, as `drop_in` and `set_wait_in` take them); `released` items send `bot.released`; `HasBalance` sends `bot.money_left` with `[Dejar y mantener
saldo] [Me lo perdonaron]` (`xk`, `xf`). `xu`: `ledger.undo_drop_in`. `k`: under the item's lock, `follow_up.keep_in` only if `snooze_revision` is still the button's, else
`bot.gone`; answers `bot.kept` and removes the question's buttons. `sk`:
`follow_up.skip_once_in` with the day; False answers `bot.gone`. `w`: `follow_up.swap_turn_in` with the anchor; False
answers `bot.gone`, True `bot.swapped`. A tap on an item that is not open answers `bot.gone` (or `bot.already` for done) and redraws.

Cases: G9 (done, snooze, «Más» and drop on a dropped item: said, nothing written); drop and undo; a forgiving drop
undone owes again; skip twice moves once; swap twice swaps once; keep resets `snooze_count`; an old «Mantener» after a later snooze changes nothing; dropping an
awaited item tells; «Más» then «Volver»
restores the buttons.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_tap_more.py`

## Step 15: The morning check `[inline: worker unavailable]`

Files: `src/brain/item_taps.py`, `tests/test_tap_check.py`.

`t`: read the check's `day` from the tapped `outbox` row and its `daily_check`; `done_on` is the day before. Under the
item's lock, in this order: a bill is `bot.gone`; a completion with this button's key is `bot.already`; an item not open,
or whose `closing` (step 4) is not the button's day, is `bot.gone`. Else `ledger.done_in` with key
`tg:tick:<outbox>:<item>:<count>`. The count only makes the key: today's done changes it and must not refuse the tick.
`HasBalance` as in step 12, with the same `done_on` (`dp` and `df` gain an optional third part, the `outbox` id).

`tu`: undo (`ledger.undo_done_in`) the completion not undone that has a tick key (step 4). «A completion with this
button's key» above means either form.

After `t` or `tu`, the items of the keyboard the tap came with are drawn again from the database (`layout`'s check
buttons with fresh facts) and sent with `editMessageReplyMarkup`. `check_days` holds the day of each button of that
keyboard, so a redraw never takes a new day and a moved item stays refused. A tap with no `reply_markup` (a message Telegram no
longer gives) only toasts.

Cases: G11 (tick then today's done on a daily item: two completions, yesterday and today) and G12 (the other order);
the same tick twice, one; a tick after the date of a one-off or a repeating item moved writes nothing, also the second time and after another
line is ticked; an undated item is sent and ticked; an `owe` item with a balance ticked and paid shows «Deshacer»,
and `tu` reopens it and reverses the repayment; two ticks both
sent with the first keyboard leave both ticked; undo of a tick brings `☐` back and it ticks again; another user's
`outbox` id writes nothing.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_tap_check.py`

## Step 16: Acceptance and running it `[inline: worker unavailable]`

Files: `tests/test_telegram_acceptance.py`, `README.md`.

One test per G1-G6, G8-G13, A10 and A14, through `Bot.poll_once`, `ticker.tick` and `sender.run(once=True)` with the
fake API and a fixed clock, asserting the database and the calls. A case already proved in steps 7 to 15 is repeated
end to end here. The README says how to create the bot with BotFather, where `bot.toml` and `sender.toml` go, and the
three commands to run (`ticker`, `sender`, `bot`).

Cases: the list above, each with the result of its row in the spec; no log record of the whole run holds a title, a
name or the token.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_telegram_acceptance.py`

## Done when

The full suite passes, the pull request is merged, and the owner has been asked to try it on a real phone (with their
own token): send a message, get a reminder, tap ✓ and «Deshacer».

# Plan: R1 phase 8b, the bot's questions and swipe-replies

Phase 8b of `docs/plan-r1.md`. Spec: `docs/spec-telegram.md` (sections 2, 3, 4). Branch: `feat/r1-telegram-questions`.

Covers G7, G14 and G15: `bot_prompt`, every question the bot asks, and swipe-replies to reminders.

Left to phase 8c (`plan-r1-telegram-screens.md`, written after this one is merged): the bottom buttons, the commands
and lists (G16), the item view, settings, the week, money screens (usual amount, recording what is left when a payment
is above the balance, the money record of a payment that matches nothing), the `skip_once` gap of phase 6, the replay
of the 17 examples and the real-phone tries.

## Rules for every step

- Claude only: nothing goes to `mk-exec`. Commit trailer: `Route: inline:worker unavailable`.
- Test first. Data is invented; no secrets or personal data in any file (the repository is public).
- Logs and error messages carry ids and codes only: never titles, names, message text or provider text.
- No `now()`, `current_date` or `current_timestamp` in SQL; Python passes the instant in.
- No test calls the real Telegram: every test uses `tests/fake_bot_api.py`.
- A step runs its own tests only, as `bash scripts/pg.sh uv run pytest -q <paths>`. The whole suite runs at the finish.
- The bot holds no rules: it calls an operation of its module, in its `_in` form inside `as_user` (`as_user` does not
  nest).
- A module that shows text declares its keys in `brain.texts`, is in `texts.MODULES` and adds the keys to
  `src/brain/text/es.toml` in the same step; `tests/test_texts.py` stays green.
- One migration only (step 1). No new role; no `ticker` grant.

## Modules

| Module | Holds |
|---|---|
| `brain/prompts.py` (new) | the `bot_prompt` rows and the `Question` to be asked |
| `brain/read_answers.py` (new) | pure: what the text of an answer says |
| `brain/answers.py` (new) | what a reply to a question does |
| `brain/swipes.py` (new) | what a swipe-reply to a reminder does |

## Decisions made in this plan

What the specs leave open. Change any of them here before `/next`.

| Choice | Value |
|---|---|
| Phase split | 8b is questions and swipes, 8c is screens: together they pass 20 steps |
| «Editar» | asks the new title only. The other fields are changed from the item view (8c) |
| «Otra fecha» | under «Más», «Posponer todo» and a swipe it snoozes to that day; on the keep-or-drop question it moves the date (`spec-follow-up.md` section 4) |
| A date answer | the whole answer is one day. A range, a clock time or other words ask again |
| A repeating bill | ✓ asks the amount every time and records it as this occurrence's payment |
| A swipe handled | its message id is kept in `bot_prompt` (kind `handled`), so a repeat of the update has one effect. **Owner: confirm** (the spec names only questions) |
| A second reply to an answered question | «Esa pregunta ya está respondida»; nothing is written |
| A reply to a question that was never stored (crash after sending) | captured as a new item |
| «¿Para cuál?» | the tap reads the words from the message the question replies to; nothing is stored until then |

## Texts (**owner: check the wording**)

| Key | Text |
|---|---|
| `ask.title` | `Escribe el nuevo título de: {title}` |
| `ask.snooze_date` | `¿Para qué día? {title}` |
| `ask.snooze_all_date` | `¿Para qué día las pospongo?` |
| `ask.new_date` | `¿Cuál es la nueva fecha? {title}` |
| `ask.trip` | `¿Qué día vuelves?` |
| `ask.pay_day` | `¿Qué día del mes te pagan? (1 a 31)` |
| `ask.amount` | `¿Cuánto fue? {title}` |
| `ask.again` | `No entendí. {question}` |
| `answer.answered` | `Esa pregunta ya está respondida` |
| `answer.title` | `Título cambiado: {title}` |
| `answer.snoozed` | `Pospuesto para {day}` |
| `answer.moved` | `Nueva fecha: {day} (antes {old})` |
| `answer.moved_new` | `Nueva fecha: {day}` |
| `answer.noted` | `Anotado en «{title}»: {line}` |
| `answer.note_removed` | `Quitado de la nota` |
| `answer.note_full` | `La nota está llena; no lo guardé` |
| `answer.which` | `¿Para cuál?` |
| `bot.edit` / `bot.other_date` | `Editar` / `Otra fecha` |
| `bot.trip_return` / `bot.pay_day` | `Fecha de regreso` / `Día del mes` |

## Step 1: `bot_prompt` `[inline: worker unavailable]`

**Before this step:** this plan has not had its review. Spawn one reviewer (`model: opus`, high effort) on it, fix its
findings in one round, commit as `docs: plan r1 telegram questions edits`, and remove this paragraph in that commit.

Files: `src/brain/migrations/0015_bot_prompt.sql`, `src/brain/prompts.py`, `tests/seed.py`, `tests/test_prompts.py`.

`bot_prompt(id uuid, user_id, provider_message_id text NOT NULL, kind text CHECK in title, snooze, reschedule, trip,
pay_day, amount, handled; item_id, part_id, sent_message_id, outbox_id, seen integer, all nullable; created_at
timestamptz NOT NULL; used_at)`. Primary key `(user_id, id)`, unique `(user_id, provider_message_id)`, the four
references as `(user_id, …)` foreign keys, row security as `0014`. `app` gets `SELECT, INSERT` and `UPDATE (used_at)`;
`ticker` nothing. `tests/seed.py` adds a row.

`prompts.py`, inside the caller's `as_user`: `add_in(conn, user_id, at, message_id, kind, **refs)`,
`find_in(conn, user_id, message_id) -> Prompt | None` (locks the row), `use_in(conn, user_id, prompt_id, at)`,
`claim_in(conn, user_id, at, message_id) -> bool` (inserts a used `handled` row; False if the id is there), and
`Question(kind, text, item_id=None, part_id=None, sent_message_id=None, outbox_id=None, seen=None)` with `text` out of
`repr`.

Cases: add then find returns the refs; an unknown id is None; `use_in` sets `used_at`; `claim_in` is True then False;
another user finds nothing; `ticker` cannot select it.

Test: `tests/test_prompts.py tests/test_isolation.py tests/test_roles.py tests/test_migrate.py`

## Step 2: The new button codes `[inline: worker unavailable]`

Files: `src/brain/callbacks.py`, `tests/test_callbacks.py`.

`ASK_TITLE = "et"` item · `ASK_SNOOZE_DATE = "ad"` item revision · `ASK_SNOOZE_ALL_DATE = "aa"` · `ASK_NEW_DATE =
"ar"` item revision · `ASK_PART = "ap"` part · `REDRAW_REPLY = "pv"` part · `PICK_ITEM = "pq"` item · `UNDO_NOTE =
"un"` item hash (the CRC-32 of the added line, as a number).

Cases: each round-trips and is at most 64 bytes with a revision of 999999 and a hash of 4294967295 (G8).

Test: `tests/test_callbacks.py`

## Step 3: Reading an answer `[inline: worker unavailable]`

Files: `src/brain/read_answers.py`, `src/brain/rules/es.toml`, `tests/test_read_answers.py`.

Pure. `day(text, now, zone, asleep) -> date | None`: `read_dates.dates` gives exactly one day with `first == last` and
no clock time, and nothing but spaces and punctuation is outside its span. `amount(text) -> tuple[Decimal, str | None]
| None`: the whole text is one amount (`words.amount_pattern` and `amount_of`), with or without a currency, above 0.
`day_of_month(text) -> int | None`: «15» or «el 15», from 1 to 31. `is_done(text) -> bool`: the folded text, without
punctuation, is in `[reply] done` of `rules/es.toml` (`hecho`, `listo`, `ya está`).

Cases: «mañana», «el viernes», «12 ene», «para el viernes» give the day; «mañana a las 5», «del 3 al 5», «mañana compro
pan», «quizás» and `""` give None; «120», «120.50», «120 soles», «$20» give amounts; «0», «mil cosas», «pagué 120» give
None; «15», «el 15» give 15; «0», «32», «quince de marzo» give None; «Hecho.», «ya esta», «LISTO» are done; «no está
hecho», «listo mañana» are not.

Test: `tests/test_read_answers.py`

## Step 4: Asking a question `[inline: worker unavailable]`

Files: `src/brain/bot.py`, `tests/test_bot_updates.py`.

`Outgoing` gets `asks: tuple[prompts.Question, ...] = ()`. After its `calls`, `_dispatch` sends each as `sendMessage`
with `reply_markup: {"force_reply": true}` and stores the returned `message_id` with `prompts.add_in` under `as_user`,
at `clock.now()`. `_send` returns the result, or None for a refusal, which stores nothing.

Cases, with a fake handler: the question is sent after the tap is answered, with `force_reply`, and its row has the
sent `message_id` and refs; a refused send stores no row and the update is confirmed.

Test: `tests/test_bot_updates.py`

## Step 5: A reply to a question, and «Editar» `[inline: worker unavailable]`

Files: `src/brain/answers.py`, `src/brain/bot.py`, `src/brain/item_taps.py`, `src/brain/layout.py`,
`src/brain/replies.py`, `src/brain/texts.py`, `src/brain/text/es.toml`, `tests/test_answers.py`.

- `ChatHandlers.message`: a text that is no command and has `reply_to_message` goes first to
  `answers.reply(conn, user_id, at, message) -> Outgoing | None`; None is captured as before. A reply's days are read
  from `message.date`.
- `answers.reply`: finds the prompt by the replied message id; none or `handled`: None. Used: `answer.answered`.
  Else, in one `as_user` transaction, runs the kind's function and `use_in`. An answer that cannot be read, or that
  the operation refuses with `ValueError`, marks the prompt used and returns the same question again (`ask.again`), as
  a new `Question` with the same refs. An item that is gone or closed: `bot.gone`.
- Kind `title`: `items.edit_in(title=…)`, then `outbox_store.mark_stale`, redraw, `answer.title`.
- `item_taps`: code `ASK_TITLE` returns a new `Result.asks`; `_item_tap` passes it to `Outgoing`.
- `layout.options` has «Editar» (second row, before «Dejar»); `replies.reply` adds «Editar» as the last row of a
  `Captured` reply.

Cases: tap «Editar» asks; the reply changes the title, redraws the reminder and marks the prompt used; the same update
again changes nothing more; a second reply says it is answered; a blank answer asks again; a plain message while the
question is open is captured as an item and a later reply still works (G7); a reply to any other message is captured; a
reply to a `title` question of a dropped item says `bot.gone`; `/x` as a reply shows the help.

Test: `tests/test_answers.py tests/test_layout.py tests/test_replies.py tests/test_texts.py`

## Step 6: «Otra fecha» under «Más» and «Posponer todo» `[inline: worker unavailable]`

Files: `src/brain/layout.py`, `src/brain/item_taps.py`, `src/brain/answers.py`, `src/brain/text/es.toml`,
`tests/test_answers_dates.py`.

`layout.options` and `snooze_all_options` get «Otra fecha» after the snoozes (`ASK_SNOOZE_DATE` with the revision,
`ASK_SNOOZE_ALL_DATE`). Kind `snooze`: `follow_up.snooze_in(choice="date", day=…)` with the prompt's `seen` as the
revision; it says `answer.snoozed` with «Deshacer» (`UNDO_SNOOZE`), then the keep-or-drop question when `ask` is set.
The `ALL` question keeps the `sent_message_id`, has `kind="snooze"` and no `item_id`: it snoozes each live line, each
in its own transaction as `_snooze_all` does, and marks the prompt used after the last.

Cases: a date snoozes to the first allowed instant of that day; today or a past day asks again; a stale revision says
`bot.gone`; «Deshacer» undoes it; on a group of two, «Posponer todo» then a date snoozes both; after the snooze limit
the keep-or-drop question follows.

Test: `tests/test_answers_dates.py tests/test_layout.py tests/test_tap_snooze.py`

## Step 7: «Otra fecha» on the keep-or-drop question `[inline: worker unavailable]`

Files: `src/brain/layout.py`, `src/brain/item_taps.py`, `src/brain/answers.py`, `tests/test_answers_dates.py`.

The keyboard of an `ask` line and of `item_taps._question` is `[Mantener] [Otra fecha] [Dejar]` with `ASK_NEW_DATE`.
Kind `reschedule`: `follow_up.reschedule_in`, then redraw and `answer.moved` with the old date, or `answer.moved_new`
when it had none. A stale revision says `bot.gone`.

Cases: the date moves and the reply shows both; an undated item gets `answer.moved_new`; a repeating item refuses a day
past the next occurrence and asks again; a done item says `bot.gone`.

Test: `tests/test_answers_dates.py tests/test_layout.py`

## Step 8: A trip's return and the pay day `[inline: worker unavailable]`

Files: `src/brain/replies.py`, `src/brain/answers.py`, `src/brain/bot.py`, `src/brain/text/es.toml`,
`tests/test_answers_parts.py`.

An offered `trip` part gets «Fecha de regreso», and an offered `pay_item` part «Día del mes» after its items (both
`ASK_PART`). `ChatHandlers.tap` answers `ASK_PART` with the question of the part's kind, or `bot.gone` if it is no
longer offered. Kinds `trip` and `pay_day`: `capture.confirm_part_in` with the date or the number, then the reply of
the part's message as it stands now (`replies.of_source`), as a new message.

Cases: a return day adds the trip; a day before the start asks again and the part stays offered; «15» makes the monthly
pay item and the wait; a part already confirmed says `bot.gone`.

Test: `tests/test_answers_parts.py tests/test_replies.py tests/test_part_taps.py`

## Step 9: «Volver» after «Cambiar moneda» `[inline: worker unavailable]`

Files: `src/brain/replies.py`, `src/brain/bot.py`, `tests/test_part_taps.py`.

The currency keyboard gets a last row «Volver» (`REDRAW_REPLY`), which redraws the reply as it was and writes nothing.

Cases: «Volver» restores the buttons and the ledger has no entry; an unknown part says `bot.gone`.

Test: `tests/test_part_taps.py tests/test_bot_messages.py`

## Step 10: ✓ on a repeating bill `[inline: worker unavailable]`

Files: `src/brain/layout.py`, `src/brain/item_taps.py`, `src/brain/answers.py`, `tests/test_answers_bills.py`.

A bill's line has «✓ Hecho» like any other. The `DONE` tap of a bill checks as `_done` does (dropped, count) and asks
`ask.amount` with `seen` = the count. Kind `amount`: if `done_count` is no longer `seen`, `bot.already`; else
`ledger.record_in("occurrence_payment", amount, f"tg:paid:{prompt_id}", currency)`, redraw, `bot.recorded` with
«Deshacer» (`UNDO_DONE` of the completion the entry made).

Cases: the amount closes this occurrence only; two ✓ taps and two answers record one payment; text that is no amount
asks again; another currency than the record's asks again if `ledger` refuses it; «Deshacer» reverses the entry and
reopens the occurrence; a non-repeating money item still asks «Pagado» / «Me lo perdonaron».

Test: `tests/test_answers_bills.py tests/test_tap_done.py tests/test_layout.py`

## Step 11: A bill on the morning check `[inline: worker unavailable]`

Files: `src/brain/layout.py`, `src/brain/item_taps.py`, `src/brain/answers.py`, `src/brain/line_facts.py`,
`tests/test_answers_bills.py`.

A bill on a check has its «☐» button. Its tick asks `ask.amount` with `outbox_id` and `seen`. The answer records the
payment with `occurred_on` the day before the check and the request key `line_facts.tick_key(...)`, so the completion
is `ledger:tg:tick:…`. `line_facts.has_tick`, `ticked_completion` and `_count` treat that prefix as a tick, so the
line shows «Deshacer: title» and today's ✓ still counts right.

Cases: the tick closes yesterday's occurrence; a second tick says `bot.already`; «Deshacer» reverses it; today's ✓
after the tick closes today's (G11 for a bill); a check whose day has moved says `bot.gone`.

Test: `tests/test_answers_bills.py tests/test_tap_check.py`

## Step 12: A swipe with a done word or a date `[inline: worker unavailable]`

Files: `src/brain/swipes.py`, `src/brain/answers.py`, `src/brain/bot.py`, `src/brain/item_taps.py`,
`src/brain/text/es.toml`, `tests/test_swipes.py`.

When `answers` gives None and the replied message is a `sent_message` that is not a morning check, `swipes.reply` acts
on the one item of its lines (several: step 14). A closed item: `bot.gone`, or `bot.already` when done. A done word
on a reminder sent before the item's latest completion says `bot.already` (`sent_message.sent_at` against
`completion`), so an old reminder never closes the next occurrence (G3). The operation
and `prompts.claim_in` share one transaction; a claimed id answers nothing.

- Done word: the path of the ✓ button with the key `tg:reply:{chat}:{message_id}` instead of the count, so «Con saldo»
  and a bill ask their question. Says `bot.state_done` with «Deshacer».
- A date (`read_answers.day`): snooze as step 6, at the current revision.
- Anything else: captured as before until step 13.

Cases (G14): «listo» closes and can be undone; the same update again closes nothing more, also on a repeating item;
«listo» on a reminder older than the item's last ✓ says
`bot.already` and the next occurrence stays open; «mañana» snoozes and can be undone; a money item with a balance asks; a reply to a list or check is captured.

Test: `tests/test_swipes.py tests/test_telegram_acceptance.py`

## Step 13: A swipe with other words: the note `[inline: worker unavailable]`

Files: `src/brain/swipes.py`, `src/brain/item_taps.py`, `src/brain/text/es.toml`, `tests/test_swipes.py`.

Anything else is added to the item's note on a new line with `items.edit_in`, and says `answer.noted` with «Deshacer»
(`UNDO_NOTE`, the CRC-32 of the line). The undo removes the last line of the note with that hash, if any, and says
`answer.note_removed`; else `bot.gone`. A note over `lists.MAX_TEXT` says `answer.note_full`.

Cases (G14): the line is added after an existing note; the same update adds it once; undo removes that line only; undo
twice says `bot.gone`; a full note is unchanged; no log holds the text.

Test: `tests/test_swipes.py tests/test_items_edit.py`

## Step 14: A swipe on a grouped reminder `[inline: worker unavailable]`

Files: `src/brain/swipes.py`, `src/brain/bot.py`, `tests/test_swipes.py`.

With several open items, send `answer.which` with `reply_parameters: {"message_id": <the user's>}` and one button per
item (`PICK_ITEM`). The tap reads `callback.message.reply_to_message` (its text, date and id), acts as steps 12 and 13
on that item, and edits the question to its answer. With no `reply_to_message` text, `bot.gone`.

Cases (G15): it asks and writes nothing; the tap changes that item only; a second tap on the same question does
nothing more; a reply to a group with one item still open acts on it without asking.

Test: `tests/test_swipes.py`

## Step 15: Acceptance `[inline: worker unavailable]`

Files: `tests/test_telegram_acceptance.py`.

End to end through `Bot.poll_once` with the fake API: G7, G14 (done word, date, other text, each undone) and G15.
Every button added in this phase is at most 64 bytes (G8), and no log at `DEBUG` holds a title, a note or an answer.

Test: `tests/test_telegram_acceptance.py`

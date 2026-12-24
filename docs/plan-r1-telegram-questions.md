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
- `prompts.py` declares every `ask.*` and `answer.*` key and is in `texts.MODULES` from step 5, so that `item_taps`
  never imports `answers`. A step that adds such a key also edits `prompts.py`.
- One migration only (step 1). No new role; no `ticker` grant.

## Modules

| Module | Holds |
|---|---|
| `brain/prompts.py` (new) | the `bot_prompt` rows and the `Question` to be asked |
| `brain/outgoing.py` (new) | `Call`, `Outgoing` and `_say`, moved out of `bot.py` so that `answers` and `swipes` can return them |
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
| What is stored from Telegram | the message ids of answers and handled swipes, with the item's id; never text. It lets a repeat of the update have one effect and still get its reply. **Owner: confirm before step 1** (the spec names only questions) |
| A second reply to an answered question | «Esa pregunta ya está respondida»; nothing is written. The same message again gets its reply again |
| An answer that cannot be read, or is refused | the question stays open and is asked again |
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

Files: `src/brain/migrations/0015_bot_prompt.sql`, `src/brain/prompts.py`, `tests/seed.py`, `tests/test_prompts.py`,
`docs/spec-telegram.md` (section 2, the `bot_prompt` rows: what is stored, ids only).

`bot_prompt(id uuid, user_id, provider_message_id text NOT NULL, kind text CHECK in title, snooze, reschedule, trip,
pay_day, amount, handled; item_id, part_id, sent_message_id, outbox_id, seen integer, all nullable; created_at
timestamptz NOT NULL; used_at; answer_message_id text)`. Primary key `(user_id, id)`, unique
`(user_id, provider_message_id)`, the four references as `(user_id, …)` foreign keys, row security as `0014`. `app`
gets `SELECT, INSERT` and `UPDATE (used_at, answer_message_id)`; `ticker` nothing. `tests/seed.py` adds a row.

`prompts.py`, inside the caller's `as_user`: `add_in(conn, user_id, at, message_id, kind, **refs)`,
`find_in(conn, user_id, message_id) -> Prompt | None` (locks the row), `get_in(conn, user_id, prompt_id) -> Prompt |
None` (the same by its own id), `Prompt` carrying `created_at`,
`use_in(conn, user_id, prompt_id, at, answer_message_id=None)`,
`claim_in(conn, user_id, at, message_id, item_id) -> uuid | None` (inserts a `handled` row with `used_at` empty; None
if the id is there), and `Question(kind, text, item_id=None, part_id=None, sent_message_id=None, outbox_id=None,
seen=None)` with `text` out of `repr`.

Cases: add then find returns the refs; an unknown id is None; `use_in` sets `used_at` and `answer_message_id`;
`claim_in` returns an id then None; `get_in` finds that id; another user finds nothing; `ticker` cannot select it.

Test: `tests/test_prompts.py tests/test_isolation.py tests/test_roles.py tests/test_migrate.py`

## Step 2: The new button codes `[inline: worker unavailable]`

Files: `src/brain/callbacks.py`, `tests/test_callbacks.py`.

`ASK_TITLE = "et"` item · `ASK_SNOOZE_DATE = "ad"` item revision · `ASK_SNOOZE_ALL_DATE = "aa"` · `ASK_NEW_DATE =
"ar"` item revision · `ASK_PART = "ap"` part · `REDRAW_REPLY = "pv"` part · `PICK_ITEM = "pq"` outbox (the row of the item's line, so that
the tap knows which reminder was replied to) · `UNDO_NOTE = "un"` item, `handled` row, hash (the CRC-32 of the added
line, as a number).

Cases: each round-trips and is at most 64 bytes with a revision of 999999 and a hash of 4294967295 (G8).

Test: `tests/test_callbacks.py`

## Step 3: Reading an answer `[inline: worker unavailable]`

Files: `src/brain/read_answers.py`, `src/brain/rules/es.toml`, `tests/test_read_answers.py`.

Pure. `day(text, now, zone, asleep) -> date | None`: first its own whole-text forms, which `read_dates` does not read
(a bare weekday, its next one; a day with a month name or its abbreviation from `bot.months`); else
`read_dates.dates` gives exactly one day with `first == last` and no clock time, and nothing but spaces and punctuation
is outside its span. `[date.months]` is not changed: capture reads it. `amount(text) -> tuple[Decimal, str | None]
| None`: the whole text, without final punctuation, is one amount (`words.amount_pattern` and `amount_of`), with or
without a currency, above 0.
`day_of_month(text) -> int | None`: «15» or «el 15», from 1 to 31. `is_done(text) -> bool`: the folded text, without
punctuation, is in `[reply] done` of `rules/es.toml` (`hecho`, `listo`, `ya está`).

Cases: «mañana», «el viernes», «viernes», «12 ene», «12 enero», «el 12», «para el viernes» give the day; «mañana a las
5», «del 3 al 5», «mañana compro pan», «quizás» and `""` give None; «120», «120.», «120.50», «120 soles», «120 soles.»,
«$20» give amounts; «0», «mil cosas», «pagué 120» give
None; «15», «el 15» give 15; «0», «32», «quince de marzo» give None; «Hecho.», «ya esta», «LISTO» are done; «no está
hecho», «listo mañana» are not.

Test: `tests/test_read_answers.py`

## Step 4: Asking a question `[inline: worker unavailable]`

Files: `src/brain/bot.py`, `src/brain/outgoing.py`, `tests/test_bot_updates.py`.

`Call`, `Outgoing` and `_say` move to `outgoing.py`. `Outgoing` gets `asks: tuple[prompts.Question, ...] = ()`. After its `calls`, `_dispatch` sends each as `sendMessage`
with `reply_markup: {"force_reply": true}` and stores the returned `message_id` with `prompts.add_in` under `as_user`,
at `clock.now()`. `_send` returns the result, or None for a refusal, which stores nothing.

Cases, with a fake handler: the question is sent after the tap is answered, with `force_reply`, and its row has the
sent `message_id` and refs; a refused send stores no row and the update is confirmed.

Test: `tests/test_bot_updates.py`

## Step 5: A reply to a question, and «Editar» `[inline: worker unavailable]`

Files: `src/brain/answers.py`, `src/brain/bot.py`, `src/brain/item_taps.py`, `src/brain/layout.py`,
`src/brain/replies.py`, `src/brain/texts.py`, `src/brain/text/es.toml`, `tests/test_answers.py`, `tests/test_layout.py`,
`tests/test_replies.py`, `tests/test_tap_more.py` (their exact keyboards change).

- `ChatHandlers.message`: a text that is no command and has `reply_to_message` goes first to
  `answers.reply(conn, user_id, at, message) -> Outgoing | None`; None is captured as before. A reply's days are read
  from `message.date`.
- `answers.reply`: finds the prompt by the replied message id; none or `handled`: None. Else, in one `as_user`
  transaction, runs the kind's function in its own `conn.transaction()` savepoint (an operation expects its caller to
  roll back), then `use_in` with this message's id, **only when the operation wrote something**. An answer that cannot
  be read, or that the operation refuses with `ValueError`, returns the same question again (`ask.again`), as a new
  `Question` with the same refs. An item that is gone or closed: `bot.gone`. None of these three uses the prompt, so a
  repeat of the update is judged again and can never come back as a success.
- A used prompt: if `answer_message_id` is this message, the update is a repeat (the send failed after the commit), so
  the reply is rebuilt from the stored state and this message's text, as `replies` does for a repeated part tap. Each
  kind builds its reply this way. Any other message: `answer.answered`.
- Kind `title`: `items.edit_in(title=…)`, then `outbox_store.mark_stale`, redraw, `answer.title`.
- Every title put in an `ask.*` or `answer.*` text is cut with `item_taps._title`: Telegram refuses a message over
  4,096 characters and the refusal is only logged.
- `item_taps`: code `ASK_TITLE` returns a new `Result.asks`; `_item_tap` passes it to `Outgoing`. The places that
  rebuild a `Result` (`tap` and `_on_item`) use `dataclasses.replace`, so `asks` is not dropped. The `ASK_*` codes that
  carry an item join `_PARTS` and `_NEED_OPEN`.
- `layout.options` has «Editar» (second row, before «Dejar»); `replies.reply` puts «Editar» at the end of the last
  row of ✕ buttons of a `Captured` reply (its own row when there is none), as spec section 4 draws it.

Cases: tap «Editar» asks; the reply changes the title, redraws the reminder and marks the prompt used; the same update
again changes nothing more; a second reply says it is answered; a blank answer asks again; a plain message while the
question is open is captured as an item and a later reply still works (G7); a reply to any other message is captured; a
reply to a `title` question of a dropped item says `bot.gone`; `/x` as a reply shows the help; the send fails after the
commit and the update comes again: one edit, and the reply arrives; a refused answer whose send fails is refused again;
a 10,000 character title still gets its reply.

Test: `tests/test_answers.py tests/test_layout.py tests/test_replies.py tests/test_tap_more.py tests/test_texts.py`

## Step 6: «Otra fecha» under «Más» and «Posponer todo» `[inline: worker unavailable]`

Files: `src/brain/layout.py`, `src/brain/item_taps.py`, `src/brain/answers.py`, `src/brain/text/es.toml`,
`tests/test_answers_dates.py`, `tests/test_layout.py`, `tests/test_tap_snooze.py`.

`layout.options` and `snooze_all_options` get «Otra fecha» after the snoozes (`ASK_SNOOZE_DATE` with the revision,
`ASK_SNOOZE_ALL_DATE`). Kind `snooze`: `follow_up.snooze_in(choice="date", day=…)` with the prompt's `seen` as the
revision; it says `answer.snoozed` with «Deshacer» (`UNDO_SNOOZE`), then the keep-or-drop question when `ask` is set.
The `ALL` question keeps the `sent_message_id`, has `kind="snooze"` and no `item_id`. It is the one answer that is
not one transaction: it first checks the day is after today (else it asks again), snoozes each live line in its own
transaction as `_snooze_all` does, and marks the prompt used after the last. On a repeat, lines already snoozed are not
live: it says `answer.snoozed`, not `bot.gone`, and asks keep-or-drop again for each of them whose
`standing_snooze_in(…).ask` is set.

Before either date question is applied (also step 7): an item with a completion, not undone, recorded after the
prompt's `created_at` says `bot.already`, and one skipped since says `bot.gone`. A done or a skip does not change
`snooze_revision`, so without this an old question would move the next occurrence.

`UNDO_SNOOZE` joins `_ON_NOTICES` and its tap on a notice says
`bot.undone`, so «Deshacer» shows that it worked.

Cases: a date snoozes to the first allowed instant of that day; today or a past day asks again, also for «Posponer
todo»; a stale revision says `bot.gone`; «Deshacer» undoes it and the notice loses its button; on a group of two,
«Posponer todo» then a date snoozes both; after the snooze limit the keep-or-drop question follows; the send fails
after the commit and the update comes again: one snooze, the reply arrives and so does the keep-or-drop question; ✓
after the question, then a date, says `bot.already` and the next occurrence is not snoozed.

Test: `tests/test_answers_dates.py tests/test_layout.py tests/test_tap_snooze.py tests/test_texts.py`

## Step 7: «Otra fecha» on the keep-or-drop question `[inline: worker unavailable]`

Files: `src/brain/layout.py`, `src/brain/item_taps.py`, `src/brain/answers.py`, `src/brain/text/es.toml`,
`tests/test_answers_dates.py`, `tests/test_layout.py`, `tests/test_tap_snooze.py`, `src/brain/line_facts.py`.

The `shortcut:` note of `line_facts._closing` is settled: an old tick is still taken after «Otra fecha», because it
closes the same date. Update the comment.

The keyboard of an `ask` line and of `item_taps._question` is `[Mantener] [Otra fecha] [Dejar]` with `ASK_NEW_DATE`.
The `ASK_NEW_DATE` tap removes those buttons, as «Mantener» does. Kind `reschedule`: `reschedule_in` checks no revision
and no state, so `answers` takes `states.lock_item` and compares `seen` with `snooze_revision` and the state with
`open` first (else `bot.gone`); then `follow_up.reschedule_in` and `answer.moved` with the old date, or
`answer.moved_new` when it had none, with no redraw of its own (`_keep` does the same). `reschedule_in` marks a snoozed
item's message for editing; if that redraws the line, its buttons return at the same revision and work. A repeat says
`answer.moved_new` with the item's date (the old one is not stored).

Cases: the date moves and the reply shows both; an undated item gets `answer.moved_new`; a repeating item refuses a day
past the next occurrence and asks again; a done item says `bot.gone`; a snooze since the question says `bot.gone`; ✓
on a repeating item since the question says `bot.already`; the send fails after the commit and the update comes again: one move, and the reply arrives.

Test: `tests/test_answers_dates.py tests/test_layout.py tests/test_tap_snooze.py tests/test_texts.py`

## Step 8: A trip's return and the pay day `[inline: worker unavailable]`

Files: `src/brain/replies.py`, `src/brain/answers.py`, `src/brain/bot.py`, `src/brain/text/es.toml`,
`src/brain/layout.py` (`bot.*` keys are declared in `layout._KEYS`), `tests/test_answers_parts.py`.

An offered `trip` part gets «Fecha de regreso», and an offered `pay_item` part «Día del mes» after its items (both
`ASK_PART`). `ChatHandlers.tap` answers `ASK_PART` with the question of the part's kind, or `bot.gone` if it is no
longer offered. Kinds `trip` and `pay_day`: `capture.confirm_part_in` with the date or the number, then the reply of
the part's message as it stands now (`replies.of_source`), as a new message.

Cases: a return day adds the trip; a day before the start asks again and the part stays offered; «15» makes the monthly
pay item and the wait; a part already confirmed says `bot.gone`; the send fails after the commit and the update comes
again: one confirm, and the reply arrives.

Test: `tests/test_answers_parts.py tests/test_replies.py tests/test_part_taps.py tests/test_texts.py`

## Step 9: «Volver» after «Cambiar moneda» `[inline: worker unavailable]`

Files: `src/brain/replies.py`, `src/brain/bot.py`, `tests/test_part_taps.py`.

The currency keyboard gets a last row «Volver» (`REDRAW_REPLY`), which redraws the reply as it was and writes nothing.

Cases: «Volver» restores the buttons and the ledger has no entry; an unknown part says `bot.gone`.

Test: `tests/test_part_taps.py tests/test_bot_messages.py`

## Step 10: ✓ on a repeating bill `[inline: worker unavailable]`

Files: `src/brain/layout.py`, `src/brain/item_taps.py`, `src/brain/answers.py`, `src/brain/text/es.toml`,
`tests/test_answers_bills.py`, `tests/test_layout.py`, `tests/test_tap_done.py`.

A bill's line has «✓ Hecho» like any other. The `DONE` tap of a bill checks as `_done` does (dropped, count) and asks
`ask.amount` with `seen` = the count. Kind `amount`: if `done_count` is no longer `seen`, `bot.already`; else
`ledger.record_in("occurrence_payment", amount, f"tg:paid:{prompt_id}", currency)`, redraw, `bot.recorded` with
«Deshacer» (`UNDO_DONE` of the completion the entry made).

Cases: the amount closes this occurrence only; two ✓ taps and two answers record one payment; text that is no amount
asks again; another currency than the record's asks again if `ledger` refuses it; «Deshacer» reverses the entry and
reopens the occurrence; a non-repeating money item still asks «Pagado» / «Me lo perdonaron»; the send fails after the
commit and the update comes again: one payment, and the reply arrives.

Test: `tests/test_answers_bills.py tests/test_tap_done.py tests/test_layout.py tests/test_texts.py`

## Step 11: A bill on the morning check `[inline: worker unavailable]`

Files: `src/brain/layout.py`, `src/brain/item_taps.py`, `src/brain/answers.py`, `src/brain/line_facts.py`,
`tests/test_answers_bills.py`, `tests/test_layout.py`.

A check is never rebuilt and a typed answer has no keyboard of it, so the line changes at the next tap on the check;
until then «Deshacer» is the one in the `bot.recorded` notice. The check's day is compared at the tap only: the payment
date and the tick key come from the check's row, so a late answer still records that day.

A bill on a check has its «☐» button. Its tick asks `ask.amount` with `outbox_id`, and `seen` = the closing day the
button named, not a count; step 10's count check does not apply to a prompt with `outbox_id`. Under the item's lock
the answer says `bot.already` if `ticked_completion(outbox, item)` exists, and `bot.gone` if
`line_facts.closing_on(…)` of the check's day is no longer `seen` (a payment made since would otherwise close the next
date). The key's count is read then. The answer records the
payment with `occurred_on` the day before the check and the request key `line_facts.tick_key(...)`, so the completion
is `ledger:tg:tick:…`. `line_facts.has_tick` and `_is_tick_of` treat that prefix as a tick (`_count` already does), so
the line shows «Deshacer: title» and today's ✓ still counts right.

Cases: the tick closes yesterday's occurrence; a second tick says `bot.already`; «Deshacer» reverses it; today's ✓
after the tick closes today's (G11 for a bill); a check whose day has moved says `bot.gone`; ☐, then ✓ paid, then the
answer to the tick's question records one payment.

Test: `tests/test_answers_bills.py tests/test_tap_check.py tests/test_layout.py`

## Step 12: A swipe with a done word or a date `[inline: worker unavailable]`

Files: `src/brain/swipes.py`, `src/brain/answers.py`, `src/brain/bot.py`, `src/brain/item_taps.py`,
`src/brain/text/es.toml`, `tests/test_swipes.py`.

When `answers` gives None and the replied message is a `sent_message` that is not a morning check, `swipes.reply` acts
on the one item of its lines (several: step 14).

**First** `find_in` the user's own message id. A `handled` row means a repeat of the update (the send failed after the
commit): it writes nothing and rebuilds the reply for **that row's** `item_id`, before any choice of line, state check
or guard. Done: the completion with key `tg:reply:…`. Date: `follow_up.standing_snooze_in`. Note (step 13): the line.

For a done word or a date, a closed item says `bot.gone`, or `bot.already` when done. A done word or a date on a
reminder whose occurrence is already closed says `bot.already`, and on one skipped since (`follow_up.skipped_at >=
fired_at`) says `bot.gone`, so an old reminder never touches the next occurrence (G3): take the item's `outbox` row of that `sent_message` (the `sent` one,
else `messages.winner`, as `of_sent` does), its `fired_at` from `follow_up_attempt`, and ask
`messages.done_by(conn, user_id, row, fired_at)`. It skips undone completions and knows which occurrence each closed,
so a morning-check tick of yesterday does not block today. Not the line's state: `below` hides `done`. The operation
and `prompts.claim_in` share one transaction, and the claim is kept **only when something was written**: a refusal, a
question or a full note claims nothing, so a repeat is judged again.

- Done word: the path of the ✓ button with the key `tg:reply:{chat}:{message_id}` instead of the count, so «Con saldo»
  and a bill ask their question. Says `bot.state_done` with «Deshacer».
- A date (`read_answers.day`): snooze as step 6, at the current revision. A day `snooze_in` refuses (today, past) asks
  `ask.snooze_date` for the item.
- Anything else: captured as before until step 13.

Cases (G14): «listo» closes and can be undone; the same update again closes nothing more, also on a repeating item;
«listo» on a reminder older than the item's last ✓ says `bot.already` and the next occurrence stays open; a tick of
yesterday then «listo» on today's reminder closes both days; done, undo, then «listo» closes again; «mañana» snoozes and
can be undone; «hoy» asks for a day; after «Saltar esta vez», «listo» or «mañana» on the old reminder changes nothing;
a money item with a balance asks; a reply to a list or check is captured; the send
fails after the commit and the update comes again: one effect, and the reply arrives.

Test: `tests/test_swipes.py tests/test_telegram_acceptance.py tests/test_texts.py`

## Step 13: A swipe with other words: the note `[inline: worker unavailable]`

Files: `src/brain/swipes.py`, `src/brain/item_taps.py`, `src/brain/text/es.toml`, `tests/test_swipes.py`.

Anything else is added to the item's note on a new line with `items.edit_in`, also when the item is done or dropped
(spec section 4 puts no condition on the state), and says `answer.noted` with «Deshacer» (`UNDO_NOTE`). The reply is
first made one NFC line (line breaks to spaces, stripped, as `lists.clean_optional` stores it), and that line is what is
hashed. The note is read after `states.lock_item`. `{line}` is cut so the message passes `layout.fits`.

`UNDO_NOTE` joins `_PARTS`, which `CODES` is built from. The undo works once: with the `handled` row's (`get_in`)
`used_at` empty, it removes the last line of the note with that hash,
sets `used_at` and says `answer.note_removed`; else `bot.gone`, so a second tap never removes an older equal line.
`UNDO_NOTE` joins `_ON_NOTICES`. A note over `lists.MAX_TEXT` says `answer.note_full`.

Cases (G14): the line is added after an existing note; a reply of several lines is one line and undoes; with an equal
older line, undo removes one only, also when the undo update comes twice; undo twice says `bot.gone`; a done item gets
the note; the same update adds it once, and after a failed send the reply arrives; a full note is unchanged; no log
holds the text.

Test: `tests/test_swipes.py tests/test_items_edit.py tests/test_texts.py`

## Step 14: A swipe on a grouped reminder `[inline: worker unavailable]`

Files: `src/brain/swipes.py`, `src/brain/bot.py`, `src/brain/text/es.toml`, `tests/test_swipes.py`.

With several open items, send `answer.which` with `reply_parameters: {"message_id": <the user's>}` and one button per
item (`PICK_ITEM` with that line's `outbox` row). The tap reads `callback.message.reply_to_message` (its text, date and
id; Telegram gives no further reply inside it, so the reminder is known from the row), reads the row by user and outbox
id, acts as steps 12 and 13 on its item, the old-reminder guard included, and edits the question to its answer. The
claim is on the user's message id; a tap on another item after a claim shows the claimed item's result. With no
`reply_to_message` text, `bot.gone`. When no item of the group is open, other words ask `answer.which` over all the
lines; a done word or a date says `bot.already` or `bot.gone`.

Cases (G15): it asks and writes nothing; the tap changes that item only; a second tap on the same question does
nothing more; a reply to a group with one item still open acts on it without asking; «listo» picked on an old group does
not close the next occurrence; a note to a group whose items are all closed still asks which; the send fails after the
tap's commit and the tap comes again: one effect, and the
question is edited.

Test: `tests/test_swipes.py tests/test_texts.py`

## Step 15: Acceptance `[inline: worker unavailable]`

Files: `tests/test_telegram_acceptance.py`.

End to end through `Bot.poll_once` with the fake API: G7, G14 (done word, date, other text, each undone) and G15.
Every button added in this phase is at most 64 bytes (G8), and no log at `DEBUG` holds a title, a note or an answer.

Test: `tests/test_telegram_acceptance.py`

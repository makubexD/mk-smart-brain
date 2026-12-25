# Plan: R1 phase 8c, the bot's lists and views

Phase 8c of `docs/plan-r1.md`. Spec: `docs/spec-telegram.md` (section 5). Branch: `feat/r1-telegram-screens`.

Covers G16: the bottom buttons, every command, the lists, an item's view, and the money, week and settings screens.
**These screens only show.** The one change they make is «Deshacer» on a done or dropped item.

Left to phase 8d (`plan-r1-telegram-changes.md`, written after this one is merged): the item view's edit buttons and
✓ on it, changing a setting and the time zone, editing the week, days off, trips and the trip review, usual amount,
recording what is left when a payment is above the balance, the money record of a payment that matches nothing, the
`skip_once` gap of phase 6, the replay of the 17 examples and the real-phone tries. 8c and 8d together pass 20 steps.
Also 8d: opening an open `held` item. In 8c no list shows it with a number, so its view opens only once it is closed.

## Rules for every step

- Claude only: nothing goes to `mk-exec`. Commit trailer: `Route: inline:worker unavailable`.
- Test first. Data is invented; no secrets or personal data in any file (the repository is public).
- Logs and error messages carry ids and codes only: never titles, names, message text or provider text.
- No `now()`, `current_date` or `current_timestamp` in SQL; Python passes the instant in.
- No test calls the real Telegram: every test uses `tests/fake_bot_api.py`.
- A step runs its own tests only, as `bash scripts/pg.sh uv run pytest -q <paths>`. The whole suite runs at the finish.
- The bot and the screens hold no rules: what belongs to a list is decided by an operation of its module, in its `_in`
  form inside one `as_user` (`as_user` does not nest).
- A screen stores nothing: the list, its filter and its page travel in `callback_data`.
- A module that shows text declares its keys in `brain.texts`, is in `texts.MODULES` and adds the keys to
  `src/brain/text/es.toml` in the same step; `tests/test_texts.py` stays green.
- No migration, no new role, no new grant.

## Modules

| Module | Holds |
|---|---|
| `brain/screens.py` (new) | what each command and screen button shows |
| `brain/screen_text.py` (new) | pure: the `screen.*` texts, lines, numbering, paging and keyboards |
| `brain/views.py` | gains `today` |
| `brain/ledger.py` | gains `open_balances` |
| `brain/follow_up.py` | gains `rhythm` (pace and repeat of an item) |

## Decisions made in this plan

What the specs leave open. Change any of them here before `/next`.

| Choice | Value |
|---|---|
| Phase split | 8c shows, 8d changes |
| What «Hoy» holds | open items, `held` money left out, that are: overdue; or dated today (`on`, any day of an `on` or `due` range, the first day of `start`); or whose next reminder is before the end of today; or with a message still queued for today; or reminded today and not answered since (not done, skipped, snoozed or changed since; a ✓ taken back with «Deshacer» still counts as an answer) |
| `held` money | not in «Hoy» nor «Pendientes»; it is under `/guardado` (`spec-ledger.md` section 7) |
| Order in «Hoy» | overdue first, then by date, undated last |
| A number on a list | opens the item in the same message; «Volver» returns to that page |
| After «Deshacer» on a view | as on any notice: «Deshecho» and the buttons go; the text is not redrawn |
| The day of a done item | the day it was closed, also for a morning-check tick of the day before |
| A list after things change | a page tap reads the list again; a page past the end shows the last one |
| Commands and bottom words | a command is read before anything else. «Hoy», «Pendientes», «Dinero», «Ajustes» alone are read after answers and swipe-replies, so «hoy» replied to a date question still means today |
| Exact word | the four words as written on the buttons, with spaces around them ignored. «hoy» in lower case is captured |
| An unknown command | shows `/ayuda` |
| Bottom buttons | a message takes either them or buttons on itself, not both: they are sent with `/start`, `/ayuda` and a command's screen that has no buttons of its own. Other replies and notices are unchanged. An edited message cannot carry them |
| A settled `held` item still open | `/guardado` shows it as `Ana: 0 soles`, so it can be seen and closed |
| Command menu | set once each time `bot` starts; a failure is logged and the bot runs on |
| Locked items | shown in lists and views as any other (the lock is about export and AI, `spec-items.md` section 7) |
| Long text | a title is cut at 100 characters on a list (shorter if the list would not fit); on a view the title and the note are cut at 500, and a line of joined titles ends in «…» |
| `list_page_size` | per user, default 8, from 1 to 20 |

Not decided here, asked before 8d (the code keeps what it does today): refuse «Pagado» if the balance changed since it
was shown; whether an undated item reminds as soon as its wait ends; whether an edit after an old question reminds at
once.

## Screens (**owner: check the layout and wording**)

`/hoy` and `/pendientes`:

```
Pendientes (1 de 3)

1. ⚠️ Pagar la luz · vence vie 15 ene
2. Arreglar el foco
3. 🔒 Comprar el regalo · es el sáb 16 ene

[1] [2] [3]
[Siguiente ›]
[Categoría] [Proyecto] [Persona]
```

The last row is only on `/pendientes`. With a filter the title is `Pendientes · Casa` and the row ends with «Todo».

`/hechos`:

```
Hechos (1 de 2)

1. ✓ Comprar flores · jue 14 ene
2. ✗ Llamar al banco · mié 13 ene

[1] [2]
[Siguiente ›]
```

An item:

```
Pagar la luz
📅 vence vie 15 ene
🏷 Casa
📁 Casa nueva
👤 Ana (a quien pagar)
💰 Debes: 120 soles
🔁 cada mes
⏱ cada 2 horas
⏰ Próximo aviso: jue 14 ene 09:00

Nota: el recibo está en el cajón
Relacionado: Pagar el agua
También lo nombra: Revisar los recibos

[‹ Volver]
```

A done or dropped one says `✓ Hecho el jue 14 ene` or `✗ Dejado el mié 13 ene` and adds `[Deshacer]`.

`/dinero`, then `/guardado`:

```
Dinero
Debes: 320 soles, 50 dólares
Te deben: 200 soles
Adelantaste: 1500 soles
Sin monto: Pagar el gas
```

```
Dinero guardado
Ana: 500 soles
```

`/horario`:

```
Tu semana
Duermes: todos los días, 22:00 a 9:00
Trabajas: lun a vie, 9:00 a 18:00
Almuerzo: lun a vie, 13:00 a 14:00
Libre: el resto

Próximos días libres: lun 8 feb
Próximos viajes: 10 al 15 mar
Próximo feriado: vie 1 ene, Año Nuevo
```

`/ajustes` (to read; 8d makes each line changeable):

```
Ajustes
Zona horaria: America/Lima
Elementos por página: 8
Moneda: PEN
…
```

## Texts (**owner: check the wording**)

| Key | Text |
|---|---|
| `screen.today` / `screen.pending` / `screen.done` | `Hoy` / `Pendientes` / `Hechos` |
| `screen.page` | `{title} ({page} de {pages})` |
| `screen.today_empty` / `screen.pending_empty` / `screen.done_empty` | `Nada para hoy` / `No hay nada pendiente` / `Todavía no hay nada hecho` |
| `screen.next` / `screen.previous` / `screen.back` | `Siguiente ›` / `‹ Anterior` / `‹ Volver` |
| `screen.category` / `screen.project` / `screen.person` / `screen.all` | `Categoría` / `Proyecto` / `Persona` / `Todo` |
| `screen.no_entries` | `Todavía no hay ninguno` |
| `screen.done_on` / `screen.dropped_on` | `✓ Hecho el {day}` / `✗ Dejado el {day}` |
| `screen.role_owe` / `screen.role_owed` / `screen.role_counterparty` | by direction: `owe` → `a quien pagar`, `owed` → `a quien cobrar`; `held`, `advance` or no money → `la otra parte` |
| `screen.money` / `screen.title_money` | `Dinero` (title of `/dinero`) / `Dinero guardado` (title of `/guardado`, replaces `screen.held`) |
| `screen.line` / `screen.overdue` / `screen.locked` / `screen.filtered` | `{number}. {marks}{title}{date}` / `⚠️ ` / `🔒 ` / `{title} · {name}`; `{date}` is ` · ` and the role words of `reply.role_*` with the day |
| `screen.view_owe` / `screen.view_owed` / `screen.view_held` / `screen.view_advance` | `💰 Debes: {sum}` / `💰 Te deben: {sum}` / `💰 Guardas: {sum}` / `💰 Adelantaste: {sum}` |
| `screen.view_no_amount` / `screen.view_bill` / `screen.view_total` | `💰 {direction}, sin monto` (`reply.direction_*`) / `💰 {direction}` (a repeating bill) / `💰 Total acordado: {sum}` |
| `screen.days` | `{first} al {last}`, as `10 al 15 mar` in one month, else `28 mar al 2 abr`; no weekday |
| `screen.setting_late_after_minutes` / `…_group_max_items` / `…_line_max_chars` / `…_default_country_code` | `Marcar atraso tras (minutos)` / `Máximo por mensaje` / `Largo de línea` / `Código de país` |
| `screen.role_from` / `screen.role_for` / `screen.role_with` | `de` / `para` / `con` |
| `screen.next_reminder` / `screen.no_reminder` | `⏰ Próximo aviso: {day} {time}` / `⏰ Sin aviso programado` |
| `screen.note` / `screen.links` / `screen.mentions` | `Nota: {text}` / `Relacionado: {titles}` / `También lo nombra: {titles}` |
| `screen.owe` / `screen.owed` / `screen.advance` / `screen.no_amount` | `Debes: {sums}` / `Te deben: {sums}` / `Adelantaste: {sums}` / `Sin monto: {titles}` |
| `screen.no_money` / `screen.no_held` | `No hay dinero pendiente` / `No guardas dinero de nadie` |
| `screen.week` / `screen.sleep` / `screen.work` / `screen.lunch` / `screen.free` | `Tu semana` / `Duermes: {when}` / `Trabajas: {when}` / `Almuerzo: {when}` / `Libre: el resto` |
| `screen.every_day` / `screen.days_off` / `screen.work_days` / `screen.trips` / `screen.holiday` | `todos los días` / `Próximos días libres: {days}` / `Próximos días de trabajo: {days}` / `Próximos viajes: {days}` / `Próximo feriado: {day}, {name}` |
| `screen.settings` / `screen.timezone` / `screen.yes` / `screen.no` | `Ajustes` / `Zona horaria: {zone}` / `sí` / `no` |
| `screen.setting_*` | one Spanish name per setting: `Elementos por página`, `Moneda`, `Avisar antes de vencer (días)`, `Sin fecha, avisar cada (días)`, `Preguntar tras (días sin respuesta)`, `Volver a preguntar cada (días)`, `Insistir tras (días)`, `Al insistir, cada (horas)`, `Posponer corto (minutos)`, `Límite de posposiciones`, `Repaso de la mañana`, `El almuerzo es tiempo libre`, `Lo urgente puede avisar en el almuerzo`, and the four `screen.setting_*` listed above |
| `screen.done_mark` / `screen.dropped_mark` / `screen.closed_date` | `✓ ` / `✗ ` / ` · {day}` (rows of `/hechos`, no role word) |
| `screen.person_role` / `screen.weekdays` / `screen.hours` | `{name} ({role})` / `{first} a {last}` (`lun a vie`) / `{days}, {start} a {end}` |
| `screen.held_line` / `screen.held_no_amount` / `screen.setting_line` | `{name}: {sum}` / `{name}: sin monto` / `{name}: {value}` |
| `screen.menu_*` | menu descriptions: `Lo de hoy`, `Todo lo pendiente`, `Lo hecho y lo dejado`, `Cuánto debes y te deben`, `Dinero que guardas`, `Tu semana`, `Tus ajustes`, `Qué puedes escribir` |
| `bot.help` (changed) | the text of today, plus one line per command |

## Step 1: the reads of the lists `[inline: worker unavailable]`

Files: `src/brain/views.py`, `tests/test_views.py`, `tests/test_operations.py`.

- `today_in(conn, user_id, at, *, without_held=False, limit=None, offset=0)` and `today(...)`: open items as the «What "Hoy" holds» row
  says, `overdue` set. Days are the user's zone. Sort in SQL, before `limit`: overdue first (the rule of
  `is_overdue`), then by date, undated last.
- A queued message counts when it is `pending` and `coalesce(next_try_at, scheduled_for)` is before tomorrow (the
  sender holds a row by setting `next_try_at`; `scheduled_for` stays in the past). A delivered
  one (`sent` or `merged`, kind `reminder`, `ask` or `turn`) counts on the day of `delivered_at` when
  `follow_up.last_response_at` is empty or before `delivered_at`. Done, drop, skip, snooze, «Otra fecha» and an edit
  set it. Undoing a done or a drop does not clear it, and normally does not set it. What an answer leaves due or
  still to remind today is kept by the other conditions. `void` and `failed` rows do not count.
- `listing_in` and `today_in` leave out open items with `held` money (`item_balance`), with a flag
  `without_held=True` that only the screens pass, so other callers are unchanged.
- `listing_in` takes `state="closed"`: done and dropped together, `closed_at DESC, id`.
- `count_in` and `count_today_in` take the same filters, `without_held` included, and return the number of items,
  for the page count.
- `tests/test_operations.py`: `today_in`, `count_in` and `count_today_in` join `INSIDE`; `today` and any public count
  that takes `at` join the list of instants with no time zone.

Cases for «Hoy»: overdue by day and by instant → in; `due` today → in; `due` a month range around today → in; `due`
tomorrow with no reminder → out; `on` range around today → in; `start` today → in, yesterday → out; delivered this
morning, unanswered, next tomorrow → in; scheduled last night and delivered today → in; pending row for tonight → in;
`void` row → out; an undated item with a pending row
scheduled today and held to tomorrow → out; `next_fire_at` today or in the past → in; a daily item done today → out; skipped today → out; an
undated paced item snoozed to tomorrow → out, snoozed one hour → in; an item due today and snoozed to tomorrow → in; an
undated item reminded today, done and undone, next reminder another day → out; moved to next week today → out; a
morning check row alone → out; done, dropped → out; `held` with the flag → out, without → in; another user's → absent; 23:30 and 00:30 around the zone's
midnight. Also: counts match the lists; `state="closed"` orders across both states.

Test: `tests/test_views.py tests/test_operations.py`.

## Step 2: the two reads the screens miss `[inline: worker unavailable]`

Files: `src/brain/ledger.py`, `src/brain/follow_up.py`, `tests/test_ledger_balances.py`,
`tests/test_follow_up_operations.py`, `tests/test_operations.py` (`open_balances_in` and `rhythm_in` join `INSIDE`).

`ledger.open_balances_in(conn, user_id)` returns, per open non-repeating money item, `(item_id, direction, currency,
outstanding, missing)`, oldest first; amounts are out of `repr`. `follow_up.rhythm_in(conn, user_id, item_id)` returns
the pace `(every, unit)` or None and the repeat `(every, unit, up_to)` or None; an item of another user raises
`NotFound`.

Cases: each direction; a repeating bill left out; a missing amount flagged; a done item left out; no money → empty; an
item with pace, with repeat, with neither.

Test: `tests/test_ledger_balances.py tests/test_follow_up_operations.py tests/test_operations.py`.

`balance_in` raises `ValueError` on a plain item and gives 0 on a paid repeating bill: step 6 handles both.

## Step 3: list layout and `list_page_size` `[inline: worker unavailable]`

Files: `src/brain/screen_text.py`, `src/brain/screens.py`, `src/brain/callbacks.py`, `src/brain/texts.py`,
`src/brain/text/es.toml`, `tests/test_screen_text.py`, `tests/test_callbacks.py`.

`screens.py` declares `list_page_size` (module `telegram`, 1 to 20, default 8). `screen_text.py` declares and renders
every `screen.*` key, as `layout.py` does for `bot.*`, and is in `texts.MODULES`; later steps add their keys there.
New codes: `LIST = "ls"` (list, filter kind, filter id, page), `VIEW = "v"` (item, list, filter kind, filter id, page),
`FILTERS = "lf"` (filter kind, page). The list and the filter kind are one letter each; no filter is two empty parts,
which are read on their own branch (`to_id("")` refuses them). `screen_text` builds a list's text and keyboard from rows already read: numbering,
number buttons five to a row, previous and next, the «(n de m)» title only past one page (from the counts of step 1),
titles cut at 100 with their line breaks and runs of spaces made one space. When the list does not fit one message
(`layout.fits`), the titles are cut shorter until it does: a row with a number button is never dropped.

Cases: 0, 1, page-size and page-size+1 rows; a page past the end → last; 20 rows with titles of 100 emoji fit one
message and every number button has its line; a title of several lines is one line; every new code at its longest parts is at most 64 bytes (G8).

Test: `tests/test_screen_text.py tests/test_callbacks.py tests/test_texts.py`.

## Step 4: `/hoy` and `/pendientes` `[inline: worker unavailable]`

Files: `src/brain/screens.py`, `src/brain/screen_text.py`, `src/brain/bot.py`, `src/brain/text/es.toml`,
`src/brain/__main__.py`, `tests/test_screens.py`, `tests/test_bot_config.py`, and the tests that build `ChatHandlers`
(`test_bot_messages.py`, `test_part_taps.py`, `test_telegram_acceptance.py`, `test_answers.py`, `test_tap_done.py`).

`ChatHandlers(clock, holidays)`, both required; `__main__` passes the holidays it already loads for `Bot`.
`screens.command(conn, user_id, at, name, chat_id, holidays) -> Outgoing` and `screens.tap(conn, user_id, at, code, parts,
message)`. `ChatHandlers.message` sends a text starting with `/` to `command` (the name is the first word, without
`@botname`); an unknown one keeps showing help. `tap` routes the three new codes to `screens.tap`, which edits the
message in place (`editMessageText`, always with an `inline_keyboard`, empty when there are no buttons). «Hoy» uses
`today_in`; both lists pass `without_held=True`. Bad parts, page 0 included, answer `bot.gone`.

Cases: empty list text for each; two pages and back; `/hoy@name`; a tap with a bad part; a tap when the list shrank;
another user's filter id shows an empty list; an edit with no buttons carries `inline_keyboard: []`.

Test: `tests/test_screens.py tests/test_bot_messages.py tests/test_part_taps.py tests/test_answers.py tests/test_tap_done.py
tests/test_telegram_acceptance.py tests/test_bot_config.py tests/test_texts.py`.

## Step 5: filters of `/pendientes` `[inline: worker unavailable]`

Files: `src/brain/screens.py`, `src/brain/screen_text.py`, `src/brain/text/es.toml`, `tests/test_screens.py`.

«Categoría», «Proyecto», «Persona» turn the message into one button per entry (archived left out, paged by the same
page size); picking one shows the filtered list; «Todo» returns to the whole list.

Cases: each kind filters; no entries → `screen.no_entries` with «Volver»; more entries than a page; a removed category
in an old button → empty list titled `Pendientes` alone (there is no name), not an error; page 0 → `bot.gone`.

Test: `tests/test_screens.py tests/test_texts.py`.

## Step 6: an item's view `[inline: worker unavailable]`

Files: `src/brain/screens.py`, `src/brain/screen_text.py`, `src/brain/text/es.toml`, `tests/test_item_view.py`.

A number opens the item as in «Screens»: `views.get_in`, `views.is_overdue`, `ledger.balance_in`, `follow_up.rhythm_in`
and `next_reminder_in`. A part with nothing to show has no line. Money: ask `balance_in` only when the item has a money record; a repeating
bill shows its direction only. A closed item has no reminder line, and no balance line when nothing is outstanding.
The title is cut too (500), as is the note (500); a line of joined titles is cut inside itself, ending in «…», so the
lines after it stay and the view is never empty.

Cases: a bare item; an item with every field; a dated range; a moment date with its time; money missing, partly paid
and held; a plain item has no money line; a paid repeating bill does not say 0; each counterparty direction; a pace and
a project; no next reminder; 100 links with long titles still fit and the later lines stay; a title of 10,000
characters gives a non-empty view; a paid, closed debt has no «Debes: 0»; an item dropped keeping its balance shows
it; another user's id → `bot.gone`; «Volver» returns to the same page and filter.

Test: `tests/test_item_view.py tests/test_texts.py`.

## Step 7: `/hechos` and undo `[inline: worker unavailable]`

Files: `src/brain/screens.py`, `src/brain/item_taps.py`, `src/brain/screen_text.py`, `src/brain/text/es.toml`,
`tests/test_screens.py`.

The list is `listing_in(state="closed")`, paged with `count_in`. A view of a done item adds «Deshacer» with
`UNDO_DONE` (the latest completion not undone), of a dropped one with `UNDO_DROP`. `UNDO_DROP` is added to
`item_taps._ON_NOTICES` and to the `undo = code in (...)` tuple of `tap`: today it reopens the item on such a message
and shows nothing. The day shown is that of `closed_at` in the user's zone.

Cases: two pages; undo a done → open again, «Deshecho», no buttons; undo a drop → the same; a second tap on a done →
«Deshecho» and no change (`tap` ignores what `undo_done_in` returns); a second tap on a drop → `bot.gone`; a done
`held` item whose undo the ledger refuses (another open one of the same person and currency) → `bot.gone`; a repeating
item does not appear while open.

Test: `tests/test_screens.py tests/test_tap_done.py tests/test_tap_more.py tests/test_texts.py`.

## Step 8: `/dinero` and `/guardado` `[inline: worker unavailable]`

Files: `src/brain/screens.py`, `src/brain/screen_text.py`, `src/brain/text/es.toml`, `tests/test_money_screens.py`.

`/dinero` sums `ledger.totals_in` by direction and currency and names the items with no amount. `totals_in` includes
`held` in both its sums and its missing items: the screen leaves them out of both.
`/guardado` lists the `held` rows of `open_balances_in` summed per counterparty person (by id: two people may share a
name) and currency, shown by name; an item with no counterparty has its own line, by title. One with no amount shows
as `Ana: sin monto`, one at zero as `Ana: 0 soles`. Money is worded with `replies.money_text`. Both texts fit one
message: whole lines are left out at the end as `replies._fitted` does, but the line of joined titles (`Sin monto`) is
cut inside itself, ending in «…», so it never disappears.

Cases: nothing → the empty text; two currencies in one direction; only missing amounts; held for two people, one with
two items; two people with the same name → two lines; an advance; `held` absent from `/dinero`; a held item with no
amount; a held item at zero; 200 items with long titles still fit and `Sin monto` is there.

Test: `tests/test_money_screens.py tests/test_texts.py`.

## Step 9: `/horario` and `/ajustes` `[inline: worker unavailable]`

Files: `src/brain/screens.py`, `src/brain/screen_text.py`, `src/brain/bot.py`, `src/brain/text/es.toml`,
`tests/test_week_settings.py`.

`/horario` words `availability.week_in` (blocks of one kind with the same hours joined; consecutive weekdays as
«lun a vie»; no block of a kind, no line). The holidays are those `command` already takes (step 4). `/ajustes` shows the
time zone and every setting of `settings.registry` with its value, `bool` as sí/no. Each setting needs a
`screen.setting_<key>` name.

Cases: the preset week; a week split in two hour ranges; separate weekdays; no sleep block; days off, work days,
trips and a holiday; a changed setting shows its value; a test fails when a declared setting has no name.

Test: `tests/test_week_settings.py tests/test_texts.py`.

## Step 10: bottom buttons, `/ayuda`, `/start` and the menu (G16) `[inline: worker unavailable]`

Files: `src/brain/screens.py`, `src/brain/screen_text.py`, `src/brain/bot.py`, `src/brain/outgoing.py`,
`src/brain/text/es.toml`, `tests/test_telegram_acceptance.py`, `tests/test_bot_updates.py`, `tests/test_bot_config.py`.

The four words run their command after `answers` and `swipes`, and are not captured. `/start` and `/ayuda` send
`bot.help` with the reply keyboard (`is_persistent`, `resize_keyboard`), as does a command's screen with no buttons.
`outgoing.say` takes it as a new explicit parameter whose default changes nothing: the answers, swipe-replies, capture
replies and notices that share `say` send no reply keyboard. `Bot.run`, on the polling path only (not `--once`),
calls `setMyCommands` once with the eight commands and their `screen.menu_*` texts; a refusal or no network is logged by
code and the bot polls on. The reply keyboard goes only on `sendMessage`. The tests of `run` that queue replies need one
more first answer for this call, or they hang.

Cases: G16, «Hoy» typed alone opens the list and stores no item; a reply to a list message is captured; «Hoy» replied
to a date question answers it; «hoy» is captured; `setMyCommands` once, and a failing one does not stop the bot; every
command in the menu has a screen.

Test: `tests/test_telegram_acceptance.py tests/test_bot_updates.py tests/test_bot_config.py tests/test_screens.py
tests/test_money_screens.py tests/test_week_settings.py tests/test_bot_messages.py tests/test_answers.py
tests/test_answers_bills.py tests/test_swipes.py tests/test_texts.py`.

## Step 11: the spec `[inline: worker unavailable]`

Files: `docs/spec-telegram.md`.

Section 5: what «Hoy» holds, when the bottom buttons are sent, and that changing things from the view and `/ajustes`
is phase 8d. Section 6: `list_page_size` 1 to 20.

Test: none (docs); `tests/test_texts.py` stays green.

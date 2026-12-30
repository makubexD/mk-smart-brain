# Plan: R1 real use, phase 3 (Telegram: reminders, lists and screens)

Roadmap: `docs/plan-r1-real-use.md`, decisions U1 to U7. Branch: `feat/r1-real-use-telegram`. Invented data only (the
repository is public). Every new word or phrase goes in `text/es.toml` or `rules/es.toml`, none in Python. This
project is Claude only: a `[worker]` step is done in the main session, `Route: inline:worker unavailable`.

**Test** (every step): the step's command, then `bash scripts/check.sh`. Paths below are under `src/brain/` and
`tests/`. An existing expected value that changes is a finding, unless the step names it.

## Choices made

Change one before `/next`; the steps follow this list.

- U1: a turn line has «✓ n» «Cambiar turno n». A closed line has «Deshacer n». A contact link is «Escribirle
  (WhatsApp) n». A question (`ask`) is always alone, so it is unchanged. The morning check is unchanged (its buttons
  carry titles). «Más n» replaces the keyboard with that item's choices, as today.
- U2: a new setting `quiet_after_save_minutes` (60, on `/ajustes`, 1 to 10080). It also holds the first message of an
  undated item with a pace or a turn, which today rings at once. It counts from `created_at`.
- U3: a new setting `list_title_chars` (40, from 10 to 100), for `/hoy`, `/pendientes` and `/hechos`. «…» counts
  inside the 40. A list row shows the date without «vence», «es el» or «desde» (as in the owner's example).
- U4: the screen title «Hoy» stays above the groups, so «Hoy» can be read twice. A blank line separates groups. A group
  that runs over a page repeats its heading. `GET /v1/today` gets the same order.
- U5: held money with no person reads «Guardo de {item title}». A held amount of zero has no line in `/dinero`. The
  item's view still says «sin monto».
- U6: «cancelar» is matched whole, ignoring case, accents and end punctuation, so it cannot be typed as a title, note
  or name. The hint is added where every question is sent, so no question text repeats it.
- U7: the listed words are «remodelación», «ampliación», «refacción». A name is one word, then only joined («del
  baño») or capitalised words, at most 4 more. Before the tap the reply shows «📁 {name} (sin crear)».

Conflicts with today's specs, fixed by the steps: `spec-follow-up.md` section 3 («at once if that is past»);
`spec-capture.md` section 5 («Project: only an existing one»). Example P13 (a daily work item added at noon) is first
told at 13:00, not 12:00.

## Step 1: The rule of the quiet after saving `[worker]`

Files: `src/brain/pacing.py`, `tests/test_pacing_dates.py`.

`Settings` gets `quiet_after_save_minutes: int = 0` (step 2 sets 60). In `_Pacing._start`, `earliest = created` when
`facts.urgent`, else `created + timedelta(minutes=settings.quiet_after_save_minutes)`. `earliest` replaces `created` in
`max(self._midnight(day), created)` and in `return created, None`. A snooze (`paused_until`) is still compared with the start
without the quiet, so a snooze that ends inside the quiet holds. The undated branch returns
`max(<that midnight>, earliest)`. The clock time returned beside it is not touched, so a said time goes at its time, and
availability still settles the result.

Cases in `test_pacing_dates.py`, with `Settings(quiet_after_save_minutes=60)`, item created `MONDAY_19`, `now` the
same, `rules=ItemRules("any")`:

| Item                                                  | First message   |
| ----------------------------------------------------- | --------------- |
| `due` Monday                                          | Monday 20:00    |
| `on` Monday                                           | Monday 20:00    |
| `start` Monday                                        | Monday 20:00    |
| `due` Wednesday (already within the lead days)        | Monday 20:00    |
| `on` Tuesday                                          | Tuesday, as now |
| undated, `pace_every=1`, `pace_unit="hour"`           | Monday 20:00    |
| `urgent`, `due` Monday                                | Monday 19:00    |
| `due` at Monday 19:30 (a said time)                   | Monday 19:30 \* |
| `start` at Monday 19:10                               | Monday 19:10    |
| `due` Monday, created Monday 21:30 (sleep from 22:00) | Tuesday 9:00    |
| `due` Monday, quiet 0, created Monday 19:00           | Monday 19:00    |
| quiet 120, `due` Monday, snoozed until 19:30          | Monday 19:30    |
| `due` Monday, snoozed until 21:00                     | Monday 21:00    |

\* the paced message would be 20:00, after the said time, so the said time is the one.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_pacing_dates.py tests/test_pacing_ignored.py`

## Step 2: The quiet is on, 60 minutes `[worker]`

Files: `src/brain/pacing.py`, `tests/test_follow_up_acceptance.py`, `tests/test_examples_replay.py`,
`docs/spec-follow-up.md`.

- `pacing.Settings.quiet_after_save_minutes` default 60. `follow_up_store` is not touched yet, so the default applies.
- `spec-follow-up.md`: section 3, a paragraph: the first message of a non-urgent item goes no sooner than
  `quiet_after_save_minutes` after it is added; a said clock time does not wait; section 6 of availability still
  applies. Add the setting (60) to the table of section 8.

Named changes (checked against the code):

- `test_example_11_a_lamp_hourly_and_never_in_sleep`: day 2 hours `range(11, 22)`, not `range(10, 22)`.
- `test_example_13_work_objectives_daily_on_working_days`: first instant `at(2, 11)`, not `at(2, 10)`.
- `test_p13_a_daily_work_item_reminds_in_work_hours`: first message `at(2026, 12, 22, 13)`.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_follow_up_*.py tests/test_pacing_*.py tests/test_examples_replay.py
tests/test_delivery_*.py tests/test_ticker*.py` (`test_follow_up_stuck.py` takes about 3 minutes and passes).

## Step 3: The two new settings on «/ajustes» `[worker]`

Files: `src/brain/follow_up_store.py`, `src/brain/shown_settings.py`, `src/brain/text/es.toml`,
`tests/test_settings_screen.py`.

- `follow_up_store`: add `"quiet_after_save_minutes"` to `_PACING_KEYS` and `"quiet_after_save_minutes": 10080` to
  `_MAX_VALUES`. It is then declared, read by `rules_in` and reschedules on change with no other code.
- `shown_settings`: `LIST_TITLE_CHARS_KEY = "list_title_chars"`, `_DEFAULT_LIST_TITLE_CHARS = 40`,
  `_MIN_LIST_TITLE_CHARS, _MAX_LIST_TITLE_CHARS = 10, 100`, declared as `PAGE_SIZE_KEY` is (module `"telegram"`).
  Append `"quiet_after_save_minutes", LIST_TITLE_CHARS_KEY` at the end of `SETTING_KEYS`.
- `[screen]`: `setting_quiet_after_save_minutes = "Silencio tras guardar (minutos)"`,
  `setting_list_title_chars = "Largo del título en listas"`.

New cases: the bounds 1 and 10080, and 10 and 100, accepted; 0, 10081, 9 and 101 refused (as
`test_the_page_size_is_a_setting_from_1_to_20`).

Named change: `test_the_list_numbers_the_zone_and_every_setting` expects 21 lines, the last two
«19. Silencio tras guardar (minutos): 60» and «20. Largo del título en listas: 40», and a last button row
`["16", "17", "18", "19", "20"]`.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_settings_screen.py tests/test_week_settings.py
tests/test_api_preferences.py tests/test_texts.py`

## Step 4: Tests of buttons by item id, and of the new setting `[worker:low]`

Files: `tests/test_examples_replay.py`, `tests/test_telegram_acceptance.py`,
`tests/test_follow_up_schedule.py`. No behaviour changes; steps 5 to 7 change
labels and rows, and these helpers must not depend on them.

In each file, a helper `of_item(keyboard, code, item_id) -> str`: the one `callback_data` whose
`callbacks.unpack(data)` is `(code, parts)` with `callbacks.to_id(parts[0]) == item_id`.

- `tick()` of `test_examples_replay.py`: tap `of_item(keyboard, callbacks.DONE, <id of the item of that title>)`.
- `view()` there: tap `of_item(keyboard_of(listed), callbacks.VIEW, <id>)`; no search of the text.
- `test_g8_every_button_fits_in_64_bytes` and `test_g8_every_button_of_questions_and_swipes_fits_in_64_bytes`: the
  «⏰ …» taps use `callbacks.MORE`, the «✓ …» tap `callbacks.DONE`, with the item's id read by its title.

In `test_follow_up_schedule.py`, add `quiet_after_save_minutes` to the rows of
`test_every_follow_up_setting_recomputes`.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_examples_replay.py tests/test_telegram_acceptance.py
tests/test_follow_up_schedule.py`

## Step 5: A grouped reminder numbers its lines `[worker]`

Files: `src/brain/layout.py`, `src/brain/text/es.toml`, `tests/test_layout.py`, `docs/spec-delivery.md`.

- Texts, `[bot]`: remove `done_group`, `more_group`; add `done_n = "✓ {number}"`, `more_n = "Más {number}"`,
  `undo_n = "Deshacer {number}"`, `swap_n = "Cambiar turno {number}"`, `numbered = "{number}. {text}"`,
  `link_n = "{label} {number}"`. `_KEYS` of `layout` accordingly. `undo_named` stays for the morning check.
- `render`: `alone = len(message.lines) == 1`. Not alone: each line's text is `numbered(number, _line_text(...))`
  (only its first row carries the number) and link buttons are `link_n`. `_line_buttons(line, facts, alone, number)`
  uses `done_n`, `more_n`, `undo_n`, `swap_n` when not alone. A number is the line's place in `message.lines`, from 1,
  the same when the message is edited.
- `spec-delivery.md` section 3, the grouped example: «1. Arreglar el foco», «2. Escribir a mamá», rows
  `[✓ 1] [Más 1]`, `[✓ 2] [Más 2]`, `[Posponer todo]`.

Cases in `test_layout.py`:

| Message                        | Text and rows                                                    |
| ------------------------------ | ---------------------------------------------------------------- |
| one line                       | unchanged: no number, «✓ Hecho» «1 hora» «Mañana» «Más»          |
| two live lines                 | «1. A», «2. B»; `["✓ 1","Más 1"]`, `["✓ 2","Más 2"]`, snooze all |
| a turn among two               | «2. Te toca: B»; `["✓ 2","Cambiar turno 2"]`                     |
| line 1 done, line 2 live       | «1. A» + «✓ Hecho»; `["Deshacer 1"]`, `["✓ 2","Más 2"]`          |
| late line 2                    | the late note on its own row, with no number                     |
| line 2 with a WhatsApp contact | its link row reads «Escribirle (WhatsApp) 2»                     |
| line 1 below (superseded)      | keeps «1.» with «↓ recordado más abajo»; line 2 keeps «2.»       |

Named changes: `test_lines_follow_one_another`, `test_several_live_lines_have_titled_rows_and_snooze_all`,
`test_a_bill_among_several_has_its_done`, `test_a_turn_among_several_names_its_done`,
`test_an_undo_among_several_names_its_item`.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_layout.py tests/test_telegram_*.py tests/test_tap_*.py
tests/test_examples_replay.py tests/test_texts.py`

## Step 6: A list title is cut at a whole word `[worker]`

Files: `src/brain/screen_text.py`, `src/brain/screens.py`, `tests/test_screen_text.py`.

- `screen_text.cut_words(text: str, chars: int) -> str`: one line; if longer than `chars`, take `text[:chars - 1]`,
  drop the last partial word when `text[chars - 1]` is not a space and there is a space, strip trailing ` ,;:.`, add
  «…».
- `list_screen(..., title_chars: int)` (keyword): `_row` uses `cut_words`, and `longest_that_fits(text_with,
title_chars)`. `screens._list` reads `settings.registry.value(conn, user_id, shown_settings.LIST_TITLE_CHARS_KEY)`
  in its transaction and passes it. `TITLE_CHARS` stays for the filter buttons. `show()` of the test passes 40.

| Text, chars                                             | Result                                    |
| ------------------------------------------------------- | ----------------------------------------- |
| «uno\n\n dos\ttres», 40                                 | «uno dos tres»                            |
| «Llamar a la clínica para pedir la cita de febrero», 40 | «Llamar a la clínica para pedir la cita…» |
| "a" \* 40, 40                                           | unchanged                                 |
| "a" \* 41, 40                                           | "a" \* 39 + «…»                           |
| «comprar pan, leche y huevos», 13                       | «comprar pan…»                            |
| «uno dos tres», 8 and 9                                 | «uno dos…»                                |

Named changes: `test_a_title_is_one_line_and_cut_at_100` becomes the cases above;
`test_long_titles_are_cut_shorter_until_the_list_fits` passes `title_chars=1000` with 500-character titles, so the
shrinking is still tested.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_screen_text.py tests/test_screens.py tests/test_examples_replay.py`

## Step 7: The date goes before the title `[worker]`

Files: `src/brain/screen_text.py`, `src/brain/text/es.toml`, `tests/test_screen_text.py`, `tests/test_screens.py`.

- `[screen]`: `line = "{number}. {marks}{date}{title}"`; `closed_date` is replaced by `date_before = "{day} · "`.
- `_date_words` returns `date_before(day=_days(...))` with no role word; a closed row uses `date_before` with the day
  it closed. An undated row has no date. `_ROLE_WORDS` stays for the item's view.

Expected:

- `test_the_rows_of_an_open_list`: «1. ⚠️ jue 15 ene · Pagar la luz», «2. Arreglar el foco»,
  «3. 🔒 vie 16 ene · Comprar el regalo», «4. sáb 28 mar al jue 2 abr · Viajar», «5. vie 1 ene 2027 · Llamar».
- `test_the_rows_of_the_closed_list`: «1. ✓ mar 13 ene · Comprar flores», «2. ✗ 🔒 mar 13 ene · Llamar al banco».

Named changes in `test_screens.py` (the rows now start with their date): `test_hoy_lists_the_items_of_the_day`,
`test_two_pages_and_back`, `test_the_pages_of_hoy`, `test_a_page_past_the_end_of_a_shrunk_list_is_the_last`,
`test_a_filtered_list_has_the_name_and_only_its_items`,
`test_each_kind_filters_and_todo_returns_to_the_whole_list`, `test_two_pages_of_hechos_latest_first`.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_screen_text.py tests/test_screens.py tests/test_texts.py`

## Step 8: «Hoy» is ordered by group `[worker]`

Files: `src/brain/views.py`, `tests/test_views.py`.

- `_DATED_TODAY`: the SQL of «dated today» taken out of `_OF_TODAY[0]`
  (`{_FIRST} <= %(today)s AND CASE d.role WHEN 'start' THEN {_FIRST} ELSE {_LAST} END >= %(today)s`), which then uses
  it. One home for the rule.
- `today_in` orders by `CASE WHEN <overdue> THEN 0 WHEN EXISTS (... AND <_DATED_TODAY>) THEN 1 ELSE 2 END, k.day NULLS
LAST, i.created_at, i.id`.
- `is_dated_today(item: Item, zone: ZoneInfo, today: date) -> bool`, beside `is_overdue`, the same rule in Python: any
  date whose first day is today or before and whose last day is today or after; a `start` counts its first day only; a
  clock time counts as its local day.

| Case (today 10 January)                                 | Expected                                |
| ------------------------------------------------------- | --------------------------------------- |
| `on` 10; `on` 9 to 11; `due` 9 to 11                    | `is_dated_today` true                   |
| `start` 10; a clock time today                          | true                                    |
| `start` 9 to 12; `due` 2; `on` 1 Feb                    | false                                   |
| no date                                                 | false                                   |
| «empezada» (`start` 1, reminds today), «hoy», «vencida» | `today()`: «vencida», «hoy», «empezada» |
| every item above, listed by `today()`                   | the order's group agrees with Python    |

`test_the_order_of_today_its_overdue_flag_its_pages_and_its_count` passes unchanged.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_views.py tests/test_api_lists.py tests/test_screens.py`

## Step 9: «/hoy» shows its groups `[worker]`

Files: `src/brain/screen_text.py`, `src/brain/text/es.toml`, `tests/test_screen_text.py`, `tests/test_screens.py`.

- `[screen]`: `group_overdue = "Vencido"`, `group_today = "Hoy"`, `group_other = "También"`.
- In `list_screen`, for `callbacks.TODAY_LIST` only: a row's group is `overdue` if `item.overdue`, else `today` if
  `views.is_dated_today(item, zone, today)`, else `other`. A heading goes before the first row of each group on the
  page, with a blank line between groups. Numbers run on. `_row(..., group)` gives no «⚠️» on `/hoy` and no date in
  `today`. Other lists are unchanged.

| Rows (today 14 January)                             | Text                                                                                                        |
| --------------------------------------------------- | ----------------------------------------------------------------------------------------------------------- |
| overdue locked `due` 10; `on` 14; undated; `due` 16 | «Hoy», «», «Vencido», «1. 🔒 sáb 10 ene · …», «», «Hoy», «2. …», «», «También», «3. …», «4. vie 16 ene · …» |
| only `on` 14                                        | «Hoy», «», «Hoy», «1. …»                                                                                    |
| page 2 of 2, offset 8, one overdue row              | «Hoy (2 de 2)», «», «Vencido», «1. …»                                                                       |
| no rows                                             | «Hoy», «», «Nada para hoy»                                                                                  |
| the same overdue row on `/pendientes`               | keeps «⚠️», no heading                                                                                      |

Named changes: `test_hoy_lists_the_items_of_the_day` starts «Hoy\n\nHoy\n1. Foco»; `test_the_pages_of_hoy` starts
«Hoy (2 de 2)\n\nHoy\n1. Dos».

Test: `bash scripts/pg.sh uv run pytest -q tests/test_screen_text.py tests/test_screens.py tests/test_texts.py`

## Step 10: «/guardado» shows an amount not yet confirmed `[worker]`

Files: `src/brain/screens.py`, `src/brain/screen_text.py`, `tests/test_money_screens.py`.

- `screen_text.Held` gets `unconfirmed: bool = False`. In `held_screen`, its sum is
  `replies.say("unconfirmed", line=replies.money_text(amount, currency))`.
- `screens._held_rows(conn, user_id, balances) -> list[screen_text.Held]`, used by `_held`: for a `missing` balance,
  the amount of `capture_store.offered_amounts_in(conn, user_id, ids)` with `unconfirmed=True`, else `None`.

| Held item                                              | `/guardado` line                     |
| ------------------------------------------------------ | ------------------------------------ |
| captured «guardé 3000 soles de mi mamá», not confirmed | «1. Mamá: 3000 soles, sin confirmar» |
| the same after «Confirmar monto»                       | «1. Mamá: 3000 soles»                |
| made with no amount                                    | «1. Ana: sin monto» (existing test)  |
| confirmed 800, then a second deposit of 500 not tapped | «1. Mamá: 800 soles»                 |

Test: `bash scripts/pg.sh uv run pytest -q tests/test_money_screens.py`

## Step 11: «/dinero» lists the money kept `[worker]`

Files: `src/brain/screens.py`, `src/brain/screen_text.py`, `src/brain/text/es.toml`, `tests/test_money_screens.py`.

- `[screen]`: `kept_for = "Guardo de {name}: {sum}"`, `kept_for_no_amount = "Guardo de {name}: sin monto"`.
- `money_screen(..., held: Sequence[Held] = ())`: after the lines there are today, one line per held row, in
  `money_actions.held_in` order (one open item per person and currency), skipping an amount of zero; the unconfirmed
  wording of step 10. «No hay dinero pendiente» only when there is nothing at all. Nothing held is added to a sum.
  The whole text is fitted at once: room for the held lines is kept
  before the title lines are stretched; held lines that still do not fit are left out and the text ends with «…».
- `screens._money` builds them with `_held_rows`.

| Items                                  | `/dinero`                                                |
| -------------------------------------- | -------------------------------------------------------- |
| owe 50; held 800 of Mamá               | «Dinero», «Debes: 50 soles», «Guardo de Mamá: 800 soles» |
| only held 800 of Mamá                  | «Dinero», «Guardo de Mamá: 800 soles»                    |
| Mamá 800 PEN and 100 USD; Ana 20       | three «Guardo de …» lines, one per person and currency   |
| held, amount offered                   | «Guardo de Mamá: 3000 soles, sin confirmar»              |
| held, no amount                        | «Guardo de Ana: sin monto»                               |
| held 0                                 | «Dinero», «No hay dinero pendiente»                      |
| 200 held rows with 100-character names | fits, ends with «…»                                      |
| 200 long titles with no amount, 1 held | fits, has the «Guardo de …» line                         |

Named change: `test_held_money_is_not_in_dinero` now expects the two «Guardo de …» lines and no sum.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_money_screens.py tests/test_texts.py`

## Step 12: «cancelar» closes a question `[worker]`

Files: `src/brain/prompts.py`, `src/brain/answers.py`, `src/brain/text/es.toml`, `tests/test_answers.py`.

- `[answer]`: `cancelled = "Cancelado"`, `cancel_words = "cancelar"` (comma separated); both in `prompts._KEYS`.
- `prompts.is_cancel(text: str) -> bool`: `words.fold(text).strip(" .!¡")` is one of the folded cancel words.
- `answers.reply`, once the `_Answer` is built and before `every_line`: `if prompts.is_cancel(answer.text): return
_cancel(answer)`. `_cancel`: a prompt used by another message says `answer.answered`; else `_use(answer)` if unused,
  and say `answer.cancelled`. Nothing else is written, with one exception: a `reschedule` prompt that did not come from
  a view also calls `outbox_store.mark_stale(conn, user_id, [item_id], at)` and returns `redraw=True`, because asking
  the date removed the buttons of that reminder.
- The test is parametrized over every kind of `answers._KINDS`: «Cancelado», the prompt used, nothing else changed.
- A lone «cancelar» that is not a reply is captured as an item, like any other message (G7).

| Reply to a question                             | Result                                       |
| ----------------------------------------------- | -------------------------------------------- |
| «cancelar», «Cancelar.», to the title question  | «Cancelado»; title unchanged; question used  |
| the same update again                           | «Cancelado»; one use                         |
| a title typed to it afterwards                  | «Esa pregunta ya está respondida»; unchanged |
| «cancelar» to an answered question              | «Esa pregunta ya está respondida»            |
| «cancelar» to «¿Para qué día las pospongo?»     | «Cancelado»; nothing snoozed                 |
| «cancelar» to a settings value question         | «Cancelado»; setting unchanged               |
| «cancelar la suscripción» to the title question | it is the title                              |
| «cancelar», not a reply                         | captured as an item                          |
| «cancelar» to «Otra fecha» of an ignored item   | «Cancelado»; the reminder has buttons again  |

Test: `bash scripts/pg.sh uv run pytest -q tests/test_answers.py tests/test_texts.py`

## Step 13: One place adds the hint to a question `[worker]`

Files: `src/brain/prompts.py`, `src/brain/bot.py`, `src/brain/text/es.toml`, `tests/test_answers.py`.

- `[ask]`: `cancellable = "{question}"` (step 17 adds the hint); declared `("question",)`.
- `prompts.hinted(question: str) -> str` renders it. `Bot._ask`, the only sender of a `ForceReply`, sends
  `prompts.hinted(question.text)`.
- In `test_answers.py`, every expected text of a sent question (`ASKED` and the like) is wrapped in
  `prompts.hinted(...)`. `Question.text` asserted on a handler's `asks` is not wrapped. Steps 14 to 16 do the same in
  the other files.

Test (also the check of steps 14 to 16): the files pass, and `test_answers.py` still passes with `cancellable` set to
`"{question}!"` for one local run, which is then undone.
`bash scripts/pg.sh uv run pytest -q tests/test_answers.py tests/test_bot_updates.py tests/test_texts.py`

## Step 14: Wrap the question texts, date and bill answers `[worker:low]`

Files: `tests/test_answers_dates.py`, `tests/test_answers_bills.py`, `tests/test_answers_parts.py`. The wrapping of step
13, `endswith(...)` checks included.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_answers_dates.py tests/test_answers_bills.py
tests/test_answers_parts.py`, and once with `"{question}!"` as in step 13.

## Step 15: Wrap the question texts, settings, swipes and trips `[worker:low]`

Files: `tests/test_settings_screen.py`, `tests/test_swipes.py`, `tests/test_trip_screens.py`. As step 14.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_settings_screen.py tests/test_swipes.py
tests/test_trip_screens.py`, and once with `"{question}!"`.

## Step 16: Wrap the question texts, views and week `[worker:low]`

Files: `tests/test_view_answers.py`, `tests/test_week_settings.py`. As step 14.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_view_answers.py tests/test_week_settings.py`, and once with
`"{question}!"`.

## Step 17: Every question says how to close it `[worker]`

Files: `src/brain/prompts.py`, `src/brain/text/es.toml`, `tests/test_bot_updates.py`.

- `cancellable = "{question}\n(o escribe «{word}»)"` (the hint on its own line), declared `("question", "word")`; `hinted` passes the first cancel
  word.

| Case                                                         | Sent text                                              |
| ------------------------------------------------------------ | ------------------------------------------------------ |
| `test_a_question_is_sent_after_the_tap_is_answered_and_kept` | «¿Título?\n(o escribe «cancelar»)»                     |
| a question asked again                                       | «No entendí. {question}\n(o escribe «cancelar»)», once |
| `cancel_words` changed to «olvida, cancelar» in a test file  | the hint says «olvida»; both words cancel              |

Test: `bash scripts/pg.sh uv run pytest -q tests/test_bot_updates.py tests/test_answers*.py tests/test_settings_screen.py
tests/test_swipes.py tests/test_trip_screens.py tests/test_view_*.py tests/test_week_settings.py
tests/test_telegram_*.py tests/test_texts.py`

## Step 18: «Crear proyecto» in the saved reply `[worker]`

Files: `src/brain/capture.py`, `src/brain/replies.py`, `src/brain/text/es.toml`, `tests/test_capture_confirm.py`.
Nothing reads the part until step 19: the tests add it to a captured item with `capture_store.add_in`,
`Part("new_project", {"name": "Remodelación del baño"})`, status `OFFERED`.

- `capture`: add `"new_project"` to `_OFFERED_KINDS`, `_NO_CHOICE` and `_CONFIRM` as
  `_confirm_new_project(conn, user_id, at, part, choice, see_private)`: `lists.take_in(..., "project",
part.value["name"], see_private=see_private)` (restores an archived one; takes the adding lock first), then
  `_lock_shown`; an item that has a project by now is a `ValueError`; `items.edit_in(..., project_id=...)`.
- `replies`: `_KEYS` gets `"new_project": ("name",)`, `"add_project": ("name",)`. `_line`: offered →
  `new_project`, else `project` with the part's name. `_confirm_buttons`: `[_choose(say("add_project", name=short(...)),
part)]`, shortened as `add_person` is.
- `capture._without_hidden_names` also drops a `new_project` part when `see_private` is false and a hidden project has
  that name; `_is_hidden` takes the kind as an argument.
- `[reply]`: `new_project = "📁 {name} (sin crear)"`, `add_project = "Crear proyecto «{name}»"`.

| Case                                             | Result                                                         |
| ------------------------------------------------ | -------------------------------------------------------------- |
| a `new_project` part offered, no such project    | line «(sin crear)», button; no project row                     |
| the tap                                          | project made and linked; «📁 Remodelación del baño»; no button |
| the same tap twice                               | one project                                                    |
| made by another message before the tap           | that one is linked, no second                                  |
| archived one of that name                        | restored and linked                                            |
| the item was given a project from its view first | «Eso ya no aplica»; unchanged                                  |
| the next message names it                        | linked as any known project, no button                         |
| hidden project of that name, key without private | no offer, no line                                              |

Test: `bash scripts/pg.sh uv run pytest -q tests/test_capture_*.py tests/test_replies.py tests/test_part_taps.py
tests/test_api_capture.py tests/test_api_parts.py tests/test_texts.py`

## Step 19: A project that does not exist is read `[worker]`

Files: `src/brain/read_links.py`, `src/brain/parse.py`, `src/brain/rules/es.toml`, `tests/test_read_links.py`.

- `rules/es.toml`, table `[project]`: `leads = ["proyecto"]`; `named = ["remodelación", "ampliación", "refacción"]`;
  `joins = ["de la", "de las", "de los", "del", "de"]`; `not_a_name = ["para", "con", "a", "al", "en", "por", "antes",
"desde", "hasta", "que", "y", "o", "el", "la", "los", "las", "un", "una", "mi", "tu", "su", "me", "te", "se", "lo",
"le", "si", "no", "sin", "sobre", "como", "cuando", "cada", "es", "está", "tiene", "va", "ya", "hoy", "mañana",
"proyecto"]`; `max_more_words = 4`.
- `read_links._new_project(text, folded, spanish) -> Found | None`. A word is letters only, one space apart, so a
  blanked date stops the name. **No word of `not_a_name` is ever part of a name**, only of a join. Every `leads` match
  is tried first, then every `named` match; a match that gives no name passes to the next.
  - After a lead and a join, take the word and the plain words after it, with further join-and-word pairs, up to
    `max_more_words` more.
  - After a lead with no join, take a capitalised word and the capitalised words after it, or a lower-case word only
    when it ends its phrase (end of text, punctuation or a blanked date).
  - A `named` word is itself the start and may stand alone; then join-and-word pairs and capitalised words.
  - The name is the message's own letters with the first one capital: `Found("new_project", {"name": name}, start,
start)`. A name over `lists.MAX_NAME` is not offered.
- `read` adds it only when no known project was found, and not when a known project's name starts with the name read.
  `parse.read` passes `found.value` through for `new_project` as for `new_person`. No words leave the title. Step 18
  already offers and confirms the part.

| Message, no projects known                           | `new_project` name          |
| ---------------------------------------------------- | --------------------------- |
| «revisar el proyecto Aurora»                         | «Aurora»                    |
| «pintar para la remodelación del baño»               | «Remodelación del baño»     |
| «comprar losetas, remodelación de la cocina»         | «Remodelación de la cocina» |
| «avanzar el proyecto de la casa nueva»               | «Casa nueva»                |
| «proyecto Casa Nueva: llamar»                        | «Casa Nueva»                |
| «ver la remodelación», «remodelación del 5»          | «Remodelación»              |
| «ver la remodelación del proyecto Aurora»            | «Aurora»                    |
| «la remodelación de mi tía»                          | «Remodelación»              |
| «enviar el proyecto al cliente»                      | none                        |
| «el proyecto está atrasado», «… es urgente»          | none                        |
| «el proyecto tiene que salir»                        | none                        |
| «terminar el proyecto», «proyecto para Nora»         | none                        |
| «ver proyectos»                                      | none                        |
| «la remodelación del baño», «remodelación» known     | none; the known is linked   |
| «ver la remodelación», «Remodelación del baño» known | none                        |

`test_read_links.py` cases that give a known project pass unchanged.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_read_*.py tests/test_parse.py tests/test_capture_*.py
tests/test_texts.py`

## Step 20: The specs and the roadmap `[inline: spec wording]`

Files: `docs/spec-telegram.md`, `docs/spec-capture.md`, `docs/spec-api.md`, `docs/plan-r1-real-use.md`.

- `spec-telegram.md`: section 2, «cancelar» and the hint; section 4, the «Crear proyecto» button; section 5, the
  `/hoy` groups, the list rows (date first, `list_title_chars`), `/dinero` and `/guardado` lines; section 6, the
  `list_title_chars` row.
- `spec-capture.md`: section 5, the project rule of step 19 and the offer; section 8, two rows: P37 «cotizar la
  remodelación del baño» → a project offered, nothing created; P38 a known «remodelación» → linked, no offer.
- `spec-api.md`: section 6.1, the order of `GET /today`; section 6.2, a `new_project` part is confirmed with no
  `choice`.
- Roadmap: phase 3's row points here.

Test: `npx prettier --check docs` and `bash scripts/check.sh`

**Finish:** review by **Review tiers** in `skills/next/SKILL.md`, then the full suite in the background, roadmap and
memory, push and PR, merge, `bash scripts/deploy.sh update`, and the owner tries U1 to U7 on the phone.

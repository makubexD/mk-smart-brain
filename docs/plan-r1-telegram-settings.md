# Plan: R1 phase 8f, settings in Telegram

Phase 8f of `docs/plan-r1.md`, the last part of phase 8. Specs: `docs/spec-telegram.md` (sections 2, 5, 6),
`docs/spec-availability.md` (all), `docs/spec-capture.md` section 8. Branch: `feat/r1-telegram-settings`.

`/ajustes` changes every setting and the time zone. `/horario` changes the week, days off and work days, and trips,
with the trip review. The 17 examples are replayed from message to reminder. No new command.

Not in this phase: a name for a trip typed in the bot, lunch checked against work hours, reading more schedule phrases
from free text. **Change this here if you want any of them.**

## Rules for every step

- Claude only: nothing goes to `mk-exec`. Commit trailer: `Route: inline:worker unavailable`.
- Test first. Data is invented; no secrets or personal data in any file (the repository is public). The examples are
  the anonymised ones of `docs/spec-capture.md` (P1 to P17), never anything from outside the repository.
- Logs and error messages carry ids and codes only: never titles, names, notes, message text or provider text.
- No `now()`, `current_date` or `current_timestamp` in SQL; Python passes the instant in.
- No test calls the real Telegram: every test uses `tests/fake_bot_api.py`.
- A step runs its own tests only, as `bash scripts/pg.sh uv run pytest -q <paths>`. The whole suite runs at the finish.
- The bot holds no rules: a button calls an operation of `availability`, `accounts` or `settings.registry`, in its
  `_in` form inside one `as_user` (`as_user` does not nest).
- A button says what it sets, never «toggle», so a double tap has one effect. Its `callback_data` is within 64 bytes;
  a step that adds an action adds its longest form to `tests/test_callbacks.py` (G8).
- A stale or malformed tap, or one naming something that is gone, says `bot.gone` and changes nothing.
- A module that shows text declares its keys in `brain.texts`, is in `texts.MODULES` and adds the keys to
  `src/brain/text/es.toml` in the same step. Every step's files include `src/brain/texts.py`, `src/brain/text/es.toml`,
  `src/brain/callbacks.py`, `src/brain/bot.py`, `tests/test_callbacks.py` and `tests/test_texts.py` when it needs them.
- A text the bot already has is reused, not copied.
- A new question kind is added to `answers._KINDS`, and `answers._again` asks it again. `setting` and `days` are built
  from the prompt's `subject` there (as `money` and `held` are), since their text has a placeholder or two wordings;
  `zone`, `hours` and `trip_days` go in `_PLAIN_QUESTIONS`.
- The operations raise `ValueError` for a wrong type or an inverted range only. The bot's taps and answers check the
  rest: a range must end today or later (one already under way is accepted), a trip being shown or changed must not
  have ended, an item tapped must be open (as `view_taps.tap` checks), and a setting key must be in
  `screen_text.SETTING_KEYS`.
- One migration (step 2). No new role.

## Modules

| Module | Holds |
|---|---|
| `brain/settings_taps.py` (new) | what a tap and an answer of `/ajustes` do |
| `brain/settings_text.py` (new) | pure: the `/ajustes` screens and buttons |
| `brain/week_taps.py` (new) | the week, days off and work days: taps and answers |
| `brain/week_text.py` (new) | pure: the `/horario` screens and buttons (`week_screen` moves here) |
| `brain/trip_taps.py` (new) | trips and the trip review: taps and answers |
| `brain/trip_text.py` (new) | pure: the trip screens |

Codes in `brain/callbacks.py`: `SETTINGS = "cf"`, `WEEK = "wk"`, `TRIP = "tp"`, each followed by an action and its
values, as `VIEW_ACT` is.

## Decisions made in this plan

What the specs leave open. **Owner: change any of them here before `/next`.**

| Choice | Value |
|---|---|
| How `/ajustes` is used | the list is numbered; a number opens one setting with its value, its default, the way to change it and «Volver al predeterminado» |
| Yes or no settings | two buttons, «Sí» and «No» |
| Numbers and codes | «Cambiar» asks and you type the value; out of range is asked again |
| Time zone | a button per zone of the cities the rules know (Lima, Bogotá, Quito, Caracas, Madrid…), and «Otra…», where you type a city of that list or a name such as `Europe/Paris` |
| Choosing days of the week | «Todos», «Lun a vie», «Sáb y dom», or one button per day that adds or removes it |
| Saving new hours | what you type («23 a 7») is shown back and saved only on «Guardar». Only the days chosen change |
| «8 a 5» | for work and lunch it means 8:00 to 17:00, as typed messages already do. For sleep the hours are read as written: «23 a 7» |
| Lunch typed as «1 a 2» | means 13:00 to 14:00: for lunch, a start before 7 is in the afternoon |
| Lunch outside work hours | not checked, as today |
| A range that already started | «del 20 al 26 de diciembre» typed on the 22nd is this year's, not next year's |
| A trip | asked as one answer, «del 10 al 15 de marzo». No name; editing keeps a name it has |
| When the review opens | after adding or editing a trip, from the trip's own screen, and after you confirm a trip read from a message |
| Pausing an item with a deadline | one more tap, «Pausar», as the spec asks |

## Screens (**owner: check the layout and wording**)

```
/ajustes:   Ajustes
            1. Zona horaria: America/Lima
            2. Elementos por página: 8
            …
            18. Código de país: 51

            [1] [2] [3] [4] [5]
            …
            [16] [17] [18]

A number:   Avisar antes de vencer (días)
            Ahora: 5
            Predeterminado: 3

            [Cambiar] [Volver al predeterminado]
            [‹ Volver]

/horario:   Tu semana
            (as today)

            [Sueño] [Trabajo] [Almuerzo]
            [Día libre] [Viaje]

«Trabajo»:  Trabajas: lun a vie, 9:00 a 18:00

            ¿Qué días cambias?
            [Todos] [Lun a vie] [Sáb y dom]
            [Elegir días]
            [‹ Volver]

Days:       Trabajas: lun a vie, 9:00 a 18:00

            [✓ Lun] [Mar] [✓ Mié] [Jue]
            [Vie] [Sáb] [Dom]
            [Poner hora] [No en estos días]
            [‹ Volver]

Confirm:    Trabajas: lun a vie, 8:00 a 17:00
            [Guardar] [Cancelar]

«Día libre»: Días libres
             1. 24 al 26 dic
             2. sáb 2 ene (trabajo)

             [Hoy] [Mañana] [Otras fechas…]
             [Trabajo un día…]
             [Quitar 1] [Quitar 2]
             [‹ Volver]

«Viaje»:     Viajes
             1. 10 al 15 mar

             [1]
             [Nuevo viaje…]
             [‹ Volver]

A trip:      Viaje: 10 al 15 mar
             [Revisar] [Cambiar fechas…]
             [Quitar]
             [‹ Volver]

Review:      Viaje: 10 al 15 mar

             Vence en el viaje (sigue)
             1. Pagar la luz (12 mar)

             Pausa
             2. Arreglar el foco

             Sigue
             3. Escribir a mamá

             Toca uno para cambiarlo.
             [1] [2] [3]
             [‹ Volver]
```

## Texts (**owner: check the wording**)

| Key | Text |
|---|---|
| `config.now` / `config.default` | `Ahora: {value}` / `Predeterminado: {value}` |
| `config.reset` / `config.other` | `Volver al predeterminado` / `Otra…` |
| `config.ask` / `config.ask_zone` | `¿Nuevo valor de «{name}»?` / `¿En qué ciudad estás? (o «Europe/Paris»)` |
| `week.sleep` / `week.work` / `week.lunch` | `Sueño` / `Trabajo` / `Almuerzo` |
| `week.which` | `¿Qué días cambias?` |
| `week.all` / `week.workweek` / `week.weekend` / `week.pick` | `Todos` / `Lun a vie` / `Sáb y dom` / `Elegir días` |
| `week.set_hours` / `week.remove_days` | `Poner hora` / `No en estos días` |
| `week.ask_hours` | `¿De qué hora a qué hora? (p. ej. «23 a 7»)` |
| `week.save` / `week.cancel` | `Guardar` / `Cancelar` |
| `week.no_awake` | `Así no te quedaría ninguna hora despierto` |
| `week.day_off` / `week.trip` | `Día libre` / `Viaje` |
| `week.days_title` / `week.no_days` | `Días libres` / `No hay ninguno` |
| `week.other_days` / `week.work_day` | `Otras fechas…` / `Trabajo un día…` |
| `week.work_mark` / `week.remove` | `(trabajo)` / `Quitar {number}` |
| `week.ask_off` / `week.ask_work` | `¿Qué día o fechas no trabajas?` / `¿Qué día o fechas trabajas?` |
| `trip.title` / `trip.none` / `trip.new` | `Viajes` / `No tienes viajes` / `Nuevo viaje…` |
| `trip.one` | `Viaje: {days}` |
| `trip.review` / `trip.change` | `Revisar` / `Cambiar fechas…` |
| `trip.ask` | `¿Qué fechas? (p. ej. «del 10 al 15 de marzo»)` |
| `trip.due_inside` / `trip.paused` / `trip.continues` | `Vence en el viaje (sigue)` / `Pausa` / `Sigue` |
| `trip.hint` / `trip.empty` | `Toca uno para cambiarlo.` / `No tienes pendientes` |
| `trip.confirm` / `trip.pause` / `trip.keep` | `«{title}» vence el {day}. ¿Pausarlo en este viaje?` / `Pausar` / `No` |

Reused, not copied: `edit.change` («Cambiar»), `edit.remove` («Quitar»), `screen.today` («Hoy»), `bot.tomorrow` («Mañana»).

## Step 1: a name typed again for held money `[inline: worker unavailable]`

Files: `src/brain/answers.py`, `tests/test_view_money.py`.

The Low left by the 8e review: `_held_apply` restores an archived person even when it then shows nothing. Give it the
savepoint `pick_held` has, so an outcome with no view leaves the person archived and no new item.

Cases:

1. «Nuevo…» answered with the name of an archived person, and the same update delivered again after the item it opened
   was closed: «Eso ya no aplica», the person stays as they were before the redelivery, and no second item exists.
2. The same answer delivered once: the person is restored and the view is shown (unchanged behaviour).

Test: `tests/test_view_money.py`.

## Step 2: what the database needs `[inline: worker unavailable]`

Files: `src/brain/migrations/0018_settings_bot.sql` (new), `src/brain/prompts.py`, `src/brain/answers.py`,
`src/brain/bot.py`, `tests/test_prompts.py`,
`tests/seed.py` only if the isolation tests need it.

`bot_prompt.kind` gains `setting` (`subject` is the key), `zone`, `hours` (`subject` is the block kind, `seen` the
weekdays as seven bits, Monday the lowest), `days` (`subject` is `off` or `work`) and `trip_days` (`trip_id` set when
a trip is edited). New column `trip_id uuid`, foreign key `(user_id, trip_id)` to `trip (user_id, id)`
`ON DELETE CASCADE`. `prompts.Prompt`, `Question`, `add_in`, `bot.Bot._ask` and `answers._again` carry `trip_id`
(without it in `_again`, a second answer to «Cambiar fechas…» would add a trip).

Cases: each new kind saves and is read back with its `subject`, `seen` and `trip_id`; an unknown kind is refused; a
`trip_id` of another user is refused; removing a trip removes its questions; the isolation tests stay green.

Test: `tests/test_prompts.py tests/test_isolation.py tests/test_migrate.py`.

## Step 3: `/ajustes` opens its settings `[inline: worker unavailable]`

Files: `src/brain/settings_taps.py`, `src/brain/settings_text.py`, `src/brain/screens.py`, `src/brain/screen_text.py`,
`tests/test_settings_screen.py` (new), `tests/test_screen_text.py`, `tests/test_week_settings.py` (its two
`/ajustes` tests expect no buttons and unnumbered lines).

`/ajustes` lists the zone and every setting of `screen_text.SETTING_KEYS`, numbered, with a button per number (five a
row). A number edits the message into that setting's screen. Yes or no: «Sí», «No». Every setting: «Volver al
predeterminado» (`registry.reset_in`). Buttons carry the key, never its number. The default comes from the `Setting`.
The zone is not a `Setting`: its screen has «Ahora» and «‹ Volver» only, with no default and no reset (step 5 adds the
cities).

Cases:

1. `/ajustes` shows 18 numbered lines (zone first) and 18 buttons, and no bottom keyboard.
2. The number of `morning_check` opens its screen with «Sí» and «No»; «No» stores false and redraws with «Ahora: no»;
   «No» again changes nothing.
3. «Volver al predeterminado» removes the stored row; «Ahora» shows the default.
4. `lunch_is_personal` set to yes recomputes the next reminder of a `free` item (`next_fire_at` moves into lunch).
5. A tap with an unknown key (checked before the registry, which raises `KeyError`), or «Sí» for a number setting:
   «Eso ya no aplica», nothing written.
6. «‹ Volver» draws the list again.

Test: `tests/test_settings_screen.py tests/test_week_settings.py tests/test_screen_text.py tests/test_callbacks.py
tests/test_texts.py`.

## Step 4: typing a value `[inline: worker unavailable]`

Files: `src/brain/settings_taps.py`, `src/brain/settings_text.py`, `src/brain/answers.py`,
`tests/test_settings_screen.py`.

«Cambiar» on a number or text setting asks `config.ask` (kind `setting`). A number is digits only; a currency is
upper-cased; `registry.set_value_in` refuses the rest. The answer shows the setting's screen as a new message.

Cases:

1. `list_page_size` answered `5`: stored 5; the screen says «Ahora: 5»; `/pendientes` pages by 5.
2. Answered `0`, `21`, `abc` or `3.5`: nothing stored, asked again; a later good reply to the new question works.
3. `default_currency` answered `usd`: stored `USD`. Answered `soles`: asked again.
4. `default_country_code` answered `57`: stored `57`.
5. The same answer update twice: one write, the screen said again.

Test: `tests/test_settings_screen.py tests/test_answers.py`.

## Step 5: the time zone `[inline: worker unavailable]`

Files: `src/brain/settings_taps.py`, `src/brain/settings_text.py`, `src/brain/answers.py`,
`tests/test_settings_screen.py`.

The zone's screen has a button per distinct zone of `[about.cities]` in `rules/es.toml`, labelled with the first city
of that zone, and «Otra…» (kind `zone`). The typed answer is a city of that table (accents and case aside) or an IANA
name. Both call `accounts.set_timezone_in`. The button carries the zone's place in the table, and the zone's city, so
a changed table answers «Eso ya no aplica» and the data stays within 64 bytes.

Cases:

1. «Madrid» stores `Europe/Madrid`; the next reminder of an item moves to the same wall-clock hours there (V11).
2. «Otra…» answered `bogota`: `America/Bogota`. Answered `Europe/Paris`: stored.
3. Answered `CET`, `localtime` or `Narnia`: nothing stored, asked again.

Test: `tests/test_settings_screen.py tests/test_callbacks.py`.

## Step 6: `/horario` chooses what and which days `[inline: worker unavailable]`

Files: `src/brain/week_taps.py`, `src/brain/week_text.py`, `src/brain/screens.py`, `src/brain/screen_text.py`,
`tests/test_week_settings.py`, `tests/test_screen_text.py`.

`/horario` gains the five buttons. «Sueño», «Trabajo» and «Almuerzo» show that kind's lines and the day groups;
«Elegir días» shows a button per weekday. The chosen days travel in `callback_data` as seven bits, and each day
button carries the bits after its tap. 0 is a valid choice in the day picker (the last day can be unmarked). The picker
keeps the saved lines above the buttons; only the ✓ marks show the choice. «No en estos días» removes the kind from the chosen days
(`availability.set_blocks_in` with the other days' blocks).

Cases:

1. `/horario` keeps its text and has the five buttons.
2. «Trabajo», «Lun a vie», «No en estos días» on the preset: no work block is left; the screen shows no «Trabajas».
3. «Elegir días», «Lun», «Mié»: the marks show both; tapping the same «Lun» button twice gives one result.
4. «No en estos días» on Wednesday only: work stays on the other four days with their hours.
5. No day chosen (bits 0): «No en estos días» answers with the toast `week.which` and writes nothing.
6. Bits above 127, or an unknown kind: «Eso ya no aplica».

Test: `tests/test_week_settings.py tests/test_screen_text.py tests/test_callbacks.py tests/test_texts.py`.

## Step 7: new hours `[inline: worker unavailable]`

Files: `src/brain/week_taps.py`, `src/brain/week_text.py`, `src/brain/read_about.py`, `src/brain/read_answers.py`,
`src/brain/answers.py`, `tests/test_week_settings.py`, `tests/test_read_answers.py`.

«Poner hora» asks `week.ask_hours` (kind `hours`). `read_answers.hours(text, afternoon)` reads «23 a 7», «de 8 a 5»,
«9:00-18:00»; with `afternoon` (work, lunch) it uses the rule of `read_about._hours`, moved so both use it. The answer
shows the new line with «Guardar» and «Cancelar»; nothing is written yet. «Guardar» carries kind, days, start and end,
and replaces the chosen days only. Times travel as `0930`, since a part cannot hold `:`; «Guardar» with bits 0 is
«Eso ya no aplica». For lunch, a start before 7 is moved to the afternoon.

Cases:

1. Parsing: `23 a 7` sleep → 23:00-07:00; `de 8 a 5` work → 08:00-17:00; `de 11 a 7` sleep → 11:00-07:00;
   `13:30 a 14:15` → itself; `1 a 2` lunch → 13:00-14:00; `de 8 a 8` work → 08:00-20:00, sleep → none;
   `9`, `25 a 3`, `hola` → none.
2. The answer alone writes nothing; «Guardar» writes; «Guardar» twice leaves one set of blocks.
3. Saturday only, `10 a 13` for work: Monday to Friday keep 9:00-18:00, Saturday is added.
4. Sleep that leaves no minute awake: Monday saved as `23 a 12`, then Tuesday `12 a 11`. «Guardar» answers with the
   toast `week.no_awake` and nothing is written.
5. V10 through the bot: sleep 23 a 7 → 22:30 and 07:30 are free.
6. «Cancelar» draws `/horario` again.
7. «Poner hora» with no day chosen (bits 0): the toast `week.which`, no question.

Test: `tests/test_week_settings.py tests/test_read_answers.py tests/test_callbacks.py`.

## Step 8: days off and work days `[inline: worker unavailable]`

Files: `src/brain/week_taps.py`, `src/brain/week_text.py`, `src/brain/read_answers.py`, `src/brain/answers.py`,
`tests/test_week_settings.py`, `tests/test_read_answers.py`.

«Día libre» lists the coming day changes with «Quitar». «Hoy» and «Mañana» carry the day itself (ordinal), so a tap on
an old message never takes another day off. «Otras fechas…» and «Trabajo un día…» ask (kind `days`);
`read_answers.days(text, said_at, zone)` returns the first and last day when the whole answer is a date or a range. It also takes what `read_dates` does not:
a range across months («del 28 de diciembre al 2 de enero»), one without «del» («10 al 15 de marzo»), and one
already started, which stays in this year when its end is today or later. «Días libres» shows the soonest
`list_page_size` entries, with no paging.

Cases:

1. Parsing at Tuesday 2026-12-22: `del 24 al 26 de diciembre` → 24..26; `el viernes` → 25; `mañana` → 23;
   `del 28 de diciembre al 2 de enero` → 28 December 2026..2 January 2027; `10 al 15 de marzo` → March 2027;
   `del 20 al 26 de diciembre` → 20..26 December 2026; `del 20 al 26` (no month) → 20..26 December 2026; `vacaciones`, `ayer` and a range ending before it starts → none.
2. «Hoy» adds today off; twice adds one. «Hoy» tapped the next day on the old message: «Eso ya no aplica».
3. A work day on a Saturday appears as `(trabajo)`.
4. «Quitar 1» removes that change; again: «Eso ya no aplica».
5. A range that ended before today is refused and asked again.

Test: `tests/test_week_settings.py tests/test_read_answers.py tests/test_callbacks.py`.

## Step 9: trips `[inline: worker unavailable]`

Files: `src/brain/trip_taps.py`, `src/brain/trip_text.py`, `src/brain/week_taps.py`, `src/brain/answers.py`,
`tests/test_trip_screens.py` (new).

«Viaje» lists the coming trips by number; a trip's screen has «Cambiar fechas…» (kind `trip_days`), «Quitar» and, from
step 10, «Revisar». «Nuevo viaje…» asks `trip.ask`, read with `read_answers.days`. Editing passes the trip's name
back to `edit_trip_in`. «Viajes» shows the soonest `list_page_size` trips, with no paging.

Cases:

1. «Nuevo viaje…», `del 10 al 15 de marzo`: one trip 10..15 March; the same update again adds none.
2. A range that ended before today (typed with its year) or unreadable text: asked again.
3. «Cambiar fechas…» changes the days and keeps the name; a bad answer and then a good one leave one trip, edited.
4. «Quitar» removes it; a tap on its old screen: «Eso ya no aplica»; an answer to its old question: captured as text,
   since the question went with the trip.
5. A `needs_home` item is not reminded during the added trip (V12).

Test: `tests/test_trip_screens.py tests/test_callbacks.py tests/test_texts.py`.

## Step 10: the trip review `[inline: worker unavailable]`

Files: `src/brain/trip_taps.py`, `src/brain/trip_text.py`, `tests/test_trip_screens.py`.

`availability.review_in` in the three lists, `list_page_size` rows a page, numbered from 1 on each page. A number carries the
trip, the item, the value it sets and the page: a paused item is set to go on, another to pause
(`set_needs_home_in(trip_id=…)`). `NeedsConfirmation` edits the message into `trip.confirm` with «Pausar», which
carries the due day, and «No». «Pausar» calls `set_needs_home_in` with `confirm=False`, catches `NeedsConfirmation`
(before any branch for `ValueError`, its parent), compares `due[1]` with the button's day and only then calls with
`confirm=True`, in one transaction and without locking the item before the first call (the operation takes the
schedule lock first). After the exception it locks the item (`states.lock_item`) and reads the due again before
comparing, so the day cannot change before the second call.
The page in a button has 4 digits at most, so the longest «Pausar» is 64 bytes. The review opens after adding or editing a trip and from «Revisar».

Cases:

1. The three lists for: a `needs_home` item with no due (Pausa), an item with due inside the trip (Vence), one with no
   record (Sigue). A list with nothing has no heading; no open items shows `trip.empty`.
2. A tap moves an undated item to «Pausa» and back; the same button twice gives one result.
3. An item with a due asks first; «No» writes nothing; «Pausar» pauses it for this trip.
4. «Pausar» after the due day changed: nothing written, it asks again with the new day.
5. Ten open items with page size 8: two pages, and a tap stays on its page.
6. An ended trip, or a closed item: «Eso ya no aplica».
7. Titles long enough to overflow a message are cut and it still fits.

Test: `tests/test_trip_screens.py tests/test_callbacks.py tests/test_texts.py`.

## Step 11: the review after a trip read from a message `[inline: worker unavailable]`

Files: `src/brain/answers.py`, `src/brain/trip_taps.py`, `tests/test_answers_parts.py`.

Answering «¿Cuándo vuelves?» sends the message's reply as today, then the review as a second message. Nothing new is
stored (`app` may only update a part's status): the trip is found by its two days, the part's `day` and the day read
from the answer. A repeat of the update reads the answer again and sends both; if no trip has those days any more,
only the message's reply.

Cases: example P5's message, then the trip button and its answer: the trip exists, the review lists the item; the same
answer again sends both and adds nothing; a trip already saved for those days: its review is still shown.

Test: `tests/test_answers_parts.py tests/test_trip_screens.py`.

## Step 12: replay of examples 1 to 8 `[inline: worker unavailable]`

Files: `tests/test_examples_replay.py` (new); source files only for a bug the replay finds.

On `test_telegram_acceptance.World`, with the preset week, no holidays, the people, project and pay item of
`test_capture_acceptance.py`, and the clock at Tuesday 2026-12-22 12:00 in Lima: each message is typed, its offered
parts are confirmed by tapping their buttons, then `ticker` and `sender` run forward until the item's first message.
P6 and P10 never remind (`pacing.is_silent`): they assert an empty `next_fire_at` instead.
The expected instant is written in the test from `spec-follow-up.md` and `spec-availability.md`, not copied from the
output.

| Case | Must happen |
|---|---|
| P1 | first reminder on Monday 25 January at 13:00 |
| P2 | a reminder before 31 December, outside work and sleep |
| P3 | no reminder before 5 January; one on the 5th; the amount 900 USD is on the item |
| P4 | silent while «Cobrar sueldo» is open; after its ✓, a reminder |
| P5 | trip saved by its button and answer; a reminder on 26 December |
| P6 | the amount is confirmed; no reminder; `/guardado` shows 2000 PEN for mamá; «¿cuánto le guardo a mamá?» answers it |
| P7 | first reminder on Friday 1 January at 18:00 |
| P8 | a reminder; ✓ moves the next one 15 days on |

If a case cannot pass without a rule the specs do not have, stop and tell the owner which one and why. Do not weaken
the expectation.

Test: `tests/test_examples_replay.py`.

## Step 13: replay of examples 9 to 17 `[inline: worker unavailable]`

Files: `tests/test_examples_replay.py`; source files only for a bug the replay finds.

As step 12.

| Case | Must happen |
|---|---|
| P9 | a reminder for the item; its view shows the project |
| P10 | the advance of 4000 PEN is recorded after its tap and shows on the item; no reminder |
| P11 | a reminder, another an hour later, none between 22:00 and 9:00 |
| P12 | a reminder before 31 December; `/dinero` says «Te deben: 80 soles»; the item's view names Rosa |
| P13 | a reminder inside work hours; ✓, then one the next working day |
| P14 | a reminder 2 to 3 days after ✓ |
| P15 | a `turn` message this week; nothing from 28 December to 3 January; one `turn` message on 4 January |
| P16 | a reminder today, ahead of a normal undated item |
| P17 | a reminder that keeps coming until ✓ |

The same stop rule as step 12.

Test: `tests/test_examples_replay.py`.

## Step 14: the specs and the roadmap `[inline: worker unavailable]`

Files: `docs/spec-telegram.md`, `docs/spec-availability.md`, `docs/plan-r1.md`.

Telegram section 2: the kinds of step 2 and `trip_id`; section 5: `/ajustes` and the week change, not only show.
Availability section 5: the `/horario` buttons and the review's numbers and confirmation. Roadmap: phase 8 done; in
«Notes for later phase plans», each note that says «Phase 8» is removed if done, or moved under phase 9 if still open
(what the capture rules do not read, the phase 7 re-review limits, the `skip_once` gap).

Test: none (docs); `tests/test_texts.py` stays green.

## Owner: after the merge, on your phone

| Try | What to look at |
|---|---|
| Ask anything that expects a typed reply | do the four bottom buttons survive the question |
| Eight items due at once | does the grouped message show every button (`group_max_items`) |
| A message, its reminder, ✓, «Deshacer» | the whole loop with your own token |
| `/ajustes`, `/horario`, a trip | the layouts and Spanish wording above |
| 8e's screens and texts | still open from that phase |

## Finish

Full suite in the background (about 21 minutes), then the review and the PR, as `/next` says.

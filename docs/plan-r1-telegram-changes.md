# Plan: R1 phase 8d, changing an item from its view

Phase 8d of `docs/plan-r1.md`. Specs: `docs/spec-telegram.md` (section 5), `spec-items.md` section 5,
`spec-follow-up.md` sections 4 to 6, `spec-availability.md` sections 3 to 5. Branch: `feat/r1-telegram-changes`.

An item's view gains the buttons that change it: done and drop, snooze, its texts, people and dates, how it reminds,
and its links. Also two follow-up fixes: the `skip_once` gap of phase 6, and an undated item whose wait ends.

## Where the rest of 8d went

Phase 8d was too big for one plan (more than 20 steps), so it is split. Each later plan is written when it starts.

| Phase | Holds |
|---|---|
| 8e money (`plan-r1-telegram-money.md`) | money on the view (record, direction, currency, total, usual amount), payments and other entries, history and «Anular», paying more than what is left, a payment that matches nothing, opening and closing a `held` item from `/guardado`, refusing «Pagado» when the balance changed |
| 8f settings (`plan-r1-telegram-settings.md`) | `/ajustes` and the time zone, editing the week, days off, trips and the trip review, the replay of the 17 examples |

Renaming and archiving categories, projects and people stays out of the bot: no command of `spec-telegram.md` shows
those lists. **Change this here if you want it in 8f.**

Already done: a tick on an old morning check does nothing once the date moved
(`test_a_tick_after_the_date_moved_writes_nothing`).

## Rules for every step

- Claude only: nothing goes to `mk-exec`. Commit trailer: `Route: inline:worker unavailable`.
- Test first. Data is invented; no secrets or personal data in any file (the repository is public).
- Logs and error messages carry ids and codes only: never titles, names, message text or provider text.
- No `now()`, `current_date` or `current_timestamp` in SQL; Python passes the instant in.
- No test calls the real Telegram: every test uses `tests/fake_bot_api.py`.
- A step runs its own tests only, as `bash scripts/pg.sh uv run pytest -q <paths>`. The whole suite runs at the finish.
- The bot holds no rules: a button calls an operation of its module, in its `_in` form inside one `as_user`
  (`as_user` does not nest). A change to one item goes through `item_taps.on_item`, so its lock is taken and its sent
  messages are redrawn.
- Ids from buttons are read with `callbacks.to_id` and `to_int`. A bad or stale tap answers `bot.gone`, changes nothing.
- A screen stores nothing. A new button adds its case to `tests/test_callbacks.py` (64 bytes at the longest, G8).
- A module that shows text declares its keys in `brain.texts`, is in `texts.MODULES` and adds the keys to
  `src/brain/text/es.toml` in the same step; `tests/test_texts.py` stays green.
- One migration (step 1). No new role, no new grant beyond its column.

## Modules

| Module | Holds |
|---|---|
| `brain/view_taps.py` (new) | what a tap on an item's view does |
| `brain/view_edit_text.py` (new) | pure: the `edit.*` texts and the keyboards of the view's menus |
| `brain/data/presets.toml` (new) | the choices offered for pace, repeat and turns, so they are easy to change |

## Decisions made in this plan

What the specs leave open. Change any of them here before `/next`.

| Choice | Value |
|---|---|
| Undated item whose wait ends | **change:** it reminds at the next allowed moment, not a week later. «Llamar al seguro» waits for «Cobrar sueldo»; you mark «Cobrar sueldo» done on Friday at 19:00, and it reminds you that evening |
| An edit after an old «¿lo mantienes?» question | **keep:** editing counts as an answer and the item reminds at once. You correct a title and get its reminder right after |
| After a change | the view is drawn again in the same message |
| «Volver» on a menu | back to the view; on the view, back to its list and page |
| After an answer typed to a question | the view comes as a new message, and its «Volver» goes to the first page of «Pendientes» |
| Choosing a category, project or person | from a list, paged by `list_page_size`; «Nuevo…» asks for a name |
| Note | «Nota» replaces it (a reply to a reminder still adds a line); «Quitar» empties it |
| Pace choices | cada 1, 2 o 4 horas; cada 1, 3 o 7 días; «Normal» |
| Repeat choices | cada día, semana, 15 días, mes, año; «No se repite»; counted from «la fecha» or «cuando lo hago» |
| Turns | cada 7 o 14 días, with the item's «con» person |
| Waits, links | picked from the open items, paged; `held` money items are not offered |

## Screens (**owner: check the layout and wording**)

An open item's view (the text is as today):

```
[✓ Hecho] [Posponer] [Dejar]
[Editar] [Fecha] [Avisos]
[‹ Volver]
```

A repeating one adds «Saltar esta vez» (no money) and «Cambiar turno» (with turns). Menus replace the buttons only:

```
Posponer: [1 hora] [Más tarde] [Mañana] [Otra fecha]
          [‹ Volver]
```

```
Editar:   [Título] [Nota] [Categoría]
          [Proyecto] [Personas] [Relacionar]
          [Urgente: no] [Privado: no]
          [Cuándo: tiempo libre] [En viaje: ?]
          [‹ Volver]
```

```
Fecha:    [Vence] [Es el] [Empieza]
          [‹ Volver]
Vence:    [Cambiar] [Quitar]
          [‹ Volver]
```

```
Avisos:   [Cada cuánto] [Repetir] [Si lo ignoro]
          [Turnos] [Esperar a]
          [‹ Volver]
```

## Texts (**owner: check the wording**)

| Key | Text |
|---|---|
| `edit.done` / `edit.snooze` / `edit.drop` / `edit.menu` / `edit.date` / `edit.reminders` | `✓ Hecho` / `Posponer` / `Dejar` / `Editar` / `Fecha` / `Avisos` |
| `edit.skip` / `edit.swap` | `Saltar esta vez` / `Cambiar turno` |
| `edit.title` / `edit.note` / `edit.category` / `edit.project` / `edit.people` / `edit.link` | `Título` / `Nota` / `Categoría` / `Proyecto` / `Personas` / `Relacionar` |
| `edit.urgent` / `edit.private` / `edit.moment` / `edit.trip` | `Urgente: {value}` / `Privado: {value}` / `Cuándo: {value}` / `En viaje: {value}` |
| `edit.moment_free` / `edit.moment_work` / `edit.moment_office` / `edit.moment_any` | `tiempo libre` / `trabajo` / `oficina` / `cualquiera` |
| `edit.trip_pauses` / `edit.trip_goes_on` / `edit.trip_unknown` | `se pausa` / `sigue` / `?` |
| `edit.due` / `edit.on` / `edit.start` / `edit.change` / `edit.remove` / `edit.new` | `Vence` / `Es el` / `Empieza` / `Cambiar` / `Quitar` / `Nuevo…` |
| `edit.pace` / `edit.repeat` / `edit.ignore` / `edit.turns` / `edit.wait` | `Cada cuánto` / `Repetir` / `Si lo ignoro` / `Turnos` / `Esperar a` |
| `edit.normal` / `edit.no_repeat` / `edit.no_turns` / `edit.no_wait` | `Normal` / `No se repite` / `Sin turnos` / `No esperar` |
| `edit.from_date` / `edit.from_done` | `Desde la fecha` / `Desde que lo hago` |
| `edit.ignore_ask` / `edit.ignore_never` / `edit.ignore_escalate` | `Preguntarme` / `Seguir igual` / `Insistir más` |
| `edit.every` | `cada {length}` |
| `ask.note` / `ask.date` / `ask.new_name` | `Escribe la nota de «{title}»` / `¿Qué día? «{title}»` / `¿Cómo se llama?` |

## Step 1: the new questions `[inline: worker unavailable]`

Files: `src/brain/migrations/0016_prompt_subject.sql` (new), `src/brain/prompts.py`, `tests/test_prompts.py`.

`bot_prompt.kind` also takes `note`, `date` and `new_name`. A new column `subject text`, empty or matching
`^[a-z_]{1,32}$`: a code name (the date role, or `category`, `project`, `person_<role>`), never what a user typed.
`prompts.add_in`, `Question` and `Prompt` carry it. Declare the three `ask.*` texts.

Cases: each new kind is saved and read back with its subject; an unknown kind is refused; a subject with a space or a
capital is refused; another user's row is not found.

Test: `tests/test_prompts.py tests/test_migrate.py tests/test_texts.py`.

## Step 2: skipping an occurrence `[inline: worker unavailable]`

Files: `src/brain/follow_up.py`, `src/brain/follow_up_store.py`, `tests/test_follow_up_close.py`,
`tests/test_morning_check.py`.

The phase 6 gap in `docs/plan-r1.md`, each written as a failing test first (one that already passes stays as a test):

| Case | Result |
|---|---|
| «Saltar esta vez» with a message queued or sent for the following occurrence | that message is neither voided nor edited |
| a reminder delivered before an earlier occurrence was ticked | the morning check still lists the item |
| a question pending about the following occurrence | sent as a reminder, not voided as answered |

Test: `tests/test_follow_up_close.py tests/test_morning_check.py tests/test_delivery_voiding.py
tests/test_delivery_edits.py`.

## Step 3: done and drop on the view `[inline: worker unavailable]`

Files: `src/brain/view_taps.py`, `src/brain/view_edit_text.py`, `src/brain/screens.py`, `src/brain/callbacks.py`,
`src/brain/bot.py`, `tests/test_view_taps.py` (new).

The open view gets «✓ Hecho» and «Dejar». `screens` exposes one function that draws the view of an item for a place;
`view_taps` uses it after every change. The place is read from the «Volver» button of the tapped message's
`reply_markup`, so a tap's own data carries only item and choice; with none, it is page 1 of «Pendientes». Done takes
the count, as the reminder's button does (G2, G3). `HasBalance` shows «Pagado», «Perdonar», «No cerrar» (done) or
«Perdonar», «Dejar igual», «No cerrar» (drop) on the view, with the texts of the reminder's. A closed item's view keeps
«Deshacer».

Cases: done, then «Deshacer»; a double tap has one effect; done on a repeating item shows the next date; drop and undo;
each money choice; «No cerrar» changes nothing; an advance closes without asking; a tap on a closed item → `bot.gone`;
another user's id → `bot.gone`; «Volver» after a change returns to the same page and filter; the item's reminder
message is redrawn.

Test: `tests/test_view_taps.py tests/test_item_view.py tests/test_screens.py tests/test_tap_done.py
tests/test_callbacks.py tests/test_texts.py`.

## Step 4: snooze, skip and turn on the view `[inline: worker unavailable]`

Files: `src/brain/view_taps.py`, `src/brain/view_edit_text.py`, `src/brain/callbacks.py`, `tests/test_view_taps.py`.

«Posponer» shows `follow_up.snooze_choices`, with the item's revision; «Otra fecha» asks as the reminder's does (the
`snooze` question). `Snoozed.ask` shows keep, another date or drop on the view. «Saltar esta vez» (repeating, no
money) and «Cambiar turno» call `skip_once_in` and `swap_turn_in` with the day or anchor shown.

Cases: each choice; «Más tarde» hidden when free time does not start today; an old revision → `bot.gone`; the limit
asks; skip with an old day → `bot.gone`; skip is absent on a bill and on a one-off; swap.

Test: `tests/test_view_taps.py tests/test_tap_snooze.py tests/test_answers.py tests/test_callbacks.py
tests/test_texts.py`.

## Step 5: title and note `[inline: worker unavailable]`

Files: `src/brain/view_taps.py`, `src/brain/view_edit_text.py`, `src/brain/answers.py`, `tests/test_view_answers.py`
(new).

«Editar» opens its menu. «Título» asks the `title` question; «Nota» asks `note`, with «Quitar» when there is one. The
answer calls `items.edit_in` and is answered with the view. A blank or too long answer is asked again.

Cases: title changed; note set, replaced, removed; the same update twice → one change, the answer said again; a dropped
item → `bot.gone`; an answer above the length limit.

Test: `tests/test_view_answers.py tests/test_answers.py tests/test_texts.py`.

## Step 6: urgent, private, when and trips `[inline: worker unavailable]`

Files: `src/brain/view_taps.py`, `src/brain/view_edit_text.py`, `tests/test_view_taps.py`.

The switches of «Editar»: `urgent` and `is_private` through `items.edit_in`, `moment` through
`availability.set_moment_in` (a submenu of the four), «En viaje» through `set_needs_home_in` with no trip (the trip
review is 8f). The button carries the value to set, not «toggle», so a double tap has one effect. The button of
«Cuándo» and «En viaje» shows the current value, read with `availability.item_rules_in`.

Cases: each switch both ways; a double tap; locking marks the sent message stale; each moment changes the next
reminder; «En viaje» from unknown to each value.

Test: `tests/test_view_taps.py tests/test_availability_items.py tests/test_callbacks.py tests/test_texts.py`.

## Step 7: category, project and people `[inline: worker unavailable]`

Files: `src/brain/view_taps.py`, `src/brain/view_edit_text.py`, `src/brain/answers.py`, `tests/test_view_taps.py`,
`tests/test_view_answers.py`.

A paged list of `lists.entries_in`, the current one marked «✓», with «Quitar» and «Nuevo…». «Personas» picks the role
first (`counterparty`, `with`, `for`, `from`), then the person; tapping a marked one removes it. «Nuevo…» asks
`new_name`: `lists.add_in`, then the item takes it. A name that exists already is taken, not added twice.

Cases: set, change and remove each kind; two roles for one person; archived left out; a new name; an existing name
in other capitals; an entry removed since the list was shown → `bot.gone`; more entries than a page.

Test: `tests/test_view_taps.py tests/test_view_answers.py tests/test_lists.py tests/test_callbacks.py
tests/test_texts.py`.

## Step 8: dates `[inline: worker unavailable]`

Files: `src/brain/view_taps.py`, `src/brain/view_edit_text.py`, `src/brain/answers.py`, `tests/test_view_answers.py`.

«Fecha» lists the three roles; one with a date offers «Cambiar» and «Quitar», an empty one asks at once. The answer is
read with `answers.read_day`. The date that drives the item (`due`, else `on`, else `start`) moves with
`follow_up.reschedule_in`, which keeps a repeating series and shows the old date; any other uses `items.set_date_in`.

Cases: add, change and remove each role; move a repeating occurrence inside its period, and one past it refused with
the question asked again; removing the repeating date is refused; a day that cannot be read is asked again; a past day.

Test: `tests/test_view_answers.py tests/test_answers_dates.py tests/test_texts.py`.

## Step 9: how often, repeat and ignoring `[inline: worker unavailable]`

Files: `src/brain/data/presets.toml` (new), `src/brain/view_taps.py`, `src/brain/view_edit_text.py`,
`tests/test_view_reminders.py` (new).

«Avisos» calls `set_pace_in`, `set_repeat_in` and `set_on_ignore_in` with the choices of `presets.toml`. A choice
travels as its position in the file; a position out of range → `bot.gone`. What an operation refuses (a repeat on an
item with a live `principal`) → `bot.gone`, nothing changed.

Cases: each pace and «Normal»; each repeat from date and from done; «No se repite»; each way of ignoring; a changed
file offers the new choices; the view shows the new lines and next reminder.

Test: `tests/test_view_reminders.py tests/test_follow_up_operations.py tests/test_callbacks.py tests/test_texts.py`.

## Step 10: turns, waiting and links `[inline: worker unavailable]`

Files: `src/brain/view_taps.py`, `src/brain/view_edit_text.py`, `tests/test_view_reminders.py`.

«Turnos»: `set_turn_in` with the preset days; with no «con» person the menu opens the person list of step 7 for
`with`. «Esperar a» picks an open item (`set_wait_in`) or «No esperar». «Relacionar» picks an open item (`link_in`); a
linked one is marked and a tap unlinks it. Both lists are `views.listing_in` with `without_held=True`, the item itself
left out. `set_wait` takes `lock_waits` before the item lock (`on_item(waits=True)`).

Cases: turns on, changed, off; no «con» person; wait set and cleared; a wait that would form a circle → `bot.gone`;
link, unlink, a second tap; an awaited item dropped since → `bot.gone`; two pages.

Test: `tests/test_view_reminders.py tests/test_follow_up_operations.py tests/test_items_edit.py
tests/test_callbacks.py tests/test_texts.py`.

## Step 11: an undated item whose wait ends `[inline: worker unavailable]`

Files: `src/brain/pacing.py`, `tests/test_pacing_dates.py`, `tests/test_follow_up_repeats.py`.

When the awaited item is done, an undated item that is not urgent reminds at its next allowed moment, then goes on at
its pace (first row of «Decisions»). Nothing else changes: a dated item still follows its date.

Cases: done at 19:00 on a working day → that evening; done during sleep → at wake; done then undone → silent again; a
paced item; an item with a `start` later than the done; a repeating item waiting again.

Test: `tests/test_pacing_dates.py tests/test_follow_up_repeats.py tests/test_follow_up_acceptance.py`.

## Step 12: the specs `[inline: worker unavailable]`

Files: `docs/spec-telegram.md`, `docs/spec-follow-up.md`.

Telegram section 5: the view's buttons and menus, «Volver», and that `/ajustes`, the week and money are phases 8e and
8f. Section 2: the three new question kinds and `subject`. Follow-up section 6: what an undated item does when its wait
ends.

Test: none (docs); `tests/test_texts.py` stays green.

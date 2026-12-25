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
| 8f settings (`plan-r1-telegram-settings.md`) | `/ajustes` and the time zone, editing the week, days off, trips and the trip review, the replay of the 17 examples, the real-phone tries (`group_max_items`, the bottom buttons after a question) |

Renaming and archiving categories, projects and people stays out of the bot: no command of `spec-telegram.md` shows
those lists. A note on a completion, the «also called» words of an item, and a pace or repeat outside the choices below
(«cada 2 o 3 días», typed when the item is written) stay out too, and so does
measuring the cost of a view's unlinked mentions. **Change this here if you want any of them.**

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
- A screen stores nothing.
- Every button of a view and its menus has one code, `VIEW_ACT` (`va`: item, action, then up to two values), added in
  step 3 and routed to `view_taps`. The view never reuses a reminder's codes. A step that adds an action adds its
  longest form to `tests/test_callbacks.py` (64 bytes, G8).
- A button carries what to do (set this value, add, remove), never «toggle», so a double tap has one effect.
- Every view tap and every answer that changes an item checks, under the item's lock, that it is `open` («Deshacer»
  aside); otherwise `bot.gone`. The operations do not all check it.
- A module that shows text declares its keys in `brain.texts`, is in `texts.MODULES` and adds the keys to
  `src/brain/text/es.toml` in the same step; `tests/test_texts.py` stays green. Every step's files include
  `src/brain/texts.py`, `src/brain/text/es.toml`, `src/brain/callbacks.py`, `tests/test_callbacks.py` and
  `tests/test_texts.py` when it needs them.
- A text the bot already has is reused (`bot.*`, `reply.*`, `screen.*`, `replies.every_words`), not copied.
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
| Undated item whose wait ends | **change:** it reminds at the next allowed moment, even if it was reminded less than a pace ago. «Llamar al seguro» waits for «Cobrar sueldo»; you mark «Cobrar sueldo» done on Friday at 19:00, and it reminds you that evening |
| An edit after an old «¿lo mantienes?» question | **keep:** editing counts as an answer and the item reminds at once. You correct a title and get its reminder right after |
| After a change | the view is drawn again in the same message, with «Deshacer» after a done, snooze or drop |
| «Deshacer» on a view | **replaces the 8c choice** (the buttons went): the view is drawn again |
| «Cambiar» a date | a clock time or a range keeps its hour and length |
| «Volver» on a menu | back to the view; on the view, back to its list and page |
| After an answer typed to a question | the view comes as a new message, and its «Volver» goes to the first page of «Pendientes» |
| Choosing a category, project or person | from a list, paged by `list_page_size`; «Nuevo…» asks for a name |
| Note | «Nota» replaces it (a reply to a reminder still adds a line); «Quitar» empties it |
| Pace choices | cada 1, 2 o 4 horas; cada 1, 3 o 7 días; «Normal» |
| Repeat choices | cada día, semana, 15 días, mes, año; «No se repite»; counted from «la fecha» or «cuando lo hago» |
| Turns | cada 7 o 14 días, with the item's «con» person |
| Waits, links | picked from the open items, paged; `held` money items are not offered. Links already made are listed first, whatever their state, so they can be removed |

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
| `edit.snooze` / `edit.date` / `edit.reminders` | `Posponer` / `Fecha` / `Avisos` |
| `edit.title` / `edit.note` / `edit.people` / `edit.link` | `Título` / `Nota` / `Personas` / `Relacionar` |
| `edit.urgent` / `edit.private` / `edit.moment` / `edit.trip` | `Urgente: {value}` / `Privado: {value}` / `Cuándo: {value}` / `En viaje: {value}` |
| `edit.moment_free` / `edit.moment_work` / `edit.moment_office` / `edit.moment_any` | `tiempo libre` / `trabajo` / `oficina` / `cualquiera` |
| `edit.trip_pauses` / `edit.trip_goes_on` / `edit.trip_unknown` | `se pausa` / `sigue` / `?` |
| `edit.due` / `edit.on` / `edit.start` / `edit.change` / `edit.remove` / `edit.new` | `Vence` / `Es el` / `Empieza` / `Cambiar` / `Quitar` / `Nuevo…` |
| `edit.pace` / `edit.repeat` / `edit.ignore` / `edit.turns` / `edit.wait` | `Cada cuánto` / `Repetir` / `Si lo ignoro` / `Turnos` / `Esperar a` |
| `edit.normal` / `edit.no_repeat` / `edit.no_turns` / `edit.no_wait` | `Normal` / `No se repite` / `Sin turnos` / `No esperar` |
| `edit.from_date` / `edit.from_done` | `Desde la fecha` / `Desde que lo hago` |
| `edit.ignore_ask` / `edit.ignore_never` / `edit.ignore_escalate` | `Preguntarme` / `Seguir igual` / `Insistir más` |
| `edit.view_urgent` / `edit.view_private` / `edit.view_moment` / `edit.view_trip` | `❗ Urgente` / `🔒 Privado` / `🕒 Cuándo: {value}` / `🧳 En viaje: {value}` |
| `edit.view_ignore` / `edit.view_turns` / `edit.view_wait` | `Si lo ignoro: {value}` / `🔁 Turnos cada {days} días` / `⏳ Espera a: {title}` |
| `ask.note` / `ask.date` / `ask.new_name` | `Escribe la nota de «{title}»` / `¿Qué día? «{title}»` / `¿Cómo se llama?` |

## Step 1: the new questions `[inline: worker unavailable]`

Files: `src/brain/migrations/0016_prompt_subject.sql` (new), `src/brain/prompts.py`, `src/brain/bot.py`,
`src/brain/answers.py`, `tests/test_prompts.py`, `tests/test_answers.py`.

`bot_prompt.kind` also takes `note`, `date` and `new_name`. A new column `subject text`, empty or matching
`^[a-z_]{1,32}$`: a code name (`view`, a date role, `category`, `project`, `person_<role>`), never what a user typed.
`prompts.add_in`, `Question` and `Prompt` carry it, and so do `bot._ask` and `answers._again`, which name each field.
`_again` also handles a question that has an item but whose text has no title (`ask.new_name`). Declare the three
`ask.*` texts.

Cases: each new kind is saved through `_ask` and read back with its subject; a question asked again keeps it; an
`ask.new_name` asked again does not raise; an unknown kind is refused; a subject with a space or a capital is refused;
another user's row is not found.

Test: `tests/test_prompts.py tests/test_answers.py tests/test_migrate.py tests/test_texts.py`.

## Step 2: skipping an occurrence `[inline: worker unavailable]`

Files: `src/brain/delivery.py`, `src/brain/follow_up.py`, `src/brain/follow_up_store.py`, `src/brain/messages.py`,
`docs/plan-r1.md`, `tests/test_delivery_voiding.py`, `tests/test_morning_check.py`.

The phase 6 gaps in `docs/plan-r1.md`, each written as a failing test first:

| Gap | Rule |
|---|---|
| the morning check leaves out an item whose reminder was delivered before an earlier occurrence was ticked (`follow_up_store`, `recorded_at >= delivered_at`) | a completion hides the item only when it closed the occurrence the message was about. The comparison in `messages.done_since` moves to a function in `follow_up_store` that both use (no import cycle) and that reads only `occurrence_on`, `done_on`, `recorded_at`, `undone_at`: `ticker` has no grant on `request_key` |
| a question pending about the following occurrence is voided as answered (`delivery.py`, the `ask` rule) | when the only response since was a done or skip of an earlier occurrence, it is sent as a reminder: both `outbox.kind` and `follow_up_attempt.kind` change, or the item would sit in `asked` |

The third gap (`skip_once` voiding the following occurrence's messages) has no real sequence: a skip moves past today
and the ticker queues only instants that have arrived. Confirm that, and note it in `docs/plan-r1.md`; if a sequence
does produce it, write it as a test and fix it.

Cases: each gap; the check run as the `ticker` role; a weekly item whose Tuesday nag was about the Monday just ticked is still left out of the check;
«Mantener» or an edit still voids a pending question; after the converted question, the next day's reminder comes.

Test: `tests/test_delivery_voiding.py tests/test_morning_check.py tests/test_follow_up_close.py
tests/test_delivery_edits.py`.

## Step 3: done, drop and undo on the view `[inline: worker unavailable]`

Files: `src/brain/view_taps.py` (new), `src/brain/view_edit_text.py` (new), `src/brain/screens.py`,
`src/brain/screen_text.py`, `src/brain/bot.py`, `tests/test_view_taps.py` (new), `tests/test_screens.py`,
`tests/test_item_view.py`.

The open view gets «✓ Hecho» and «Dejar»; a closed view's «Deshacer» moves to `VIEW_ACT` too. `screens` exposes one
function that draws the view of an item for a place; `view_taps` uses it after every change.

The place travels in the «Volver» button of the tapped message, read from `reply_markup`: on the view it is
`ls:<list>:<kind>:<filter>:<page>`, on every menu, submenu and picker page it is `v:<item>:<the same>`. With neither,
it is page 1 of «Pendientes».

Every keyboard drawn on a view carries that `v` button, the money and keep-or-drop questions too («No cerrar» can be
it). Case: «Pagado» from page 2 of a filtered list, then «Volver».

Done takes the count, as the reminder's button does (G2, G3). On a repeating bill it asks the `amount` question, as the
reminder's does, and the answer's reply stays as today. `HasBalance` shows the reminder's buttons and texts for the
direction (`held` is never forgiven), plus «No cerrar» on the drop question too. A drop that releases waiting items
says `bot.released`. After a done that leaves the item open, the view carries «Deshacer» with the completion id.

Cases: done, then «Deshacer»; a double tap has one effect; done on a repeating item shows the next date and undoes; a
repeating bill asks the amount; drop and undo, with the view drawn again; dropping an awaited item says so; each money
choice by direction; «No cerrar» changes nothing; an advance closes without asking; a tap on a closed item → `bot.gone`;
another user's id → `bot.gone`; «Volver» after a change returns to the same page and filter; the item's reminder message
is redrawn.

Test: `tests/test_view_taps.py tests/test_item_view.py tests/test_screens.py tests/test_tap_done.py
tests/test_callbacks.py tests/test_texts.py`.

## Step 4: snooze, skip and turn on the view `[inline: worker unavailable]`

Files: `src/brain/view_taps.py`, `src/brain/view_edit_text.py`, `src/brain/answers.py`, `src/brain/screens.py`,
`src/brain/screen_text.py`, `src/brain/follow_up.py`, `tests/test_view_taps.py`, `tests/test_view_answers.py` (new),
`tests/test_follow_up_operations.py`.

«Posponer» shows `follow_up.snooze_choices`, with the item's revision; after a snooze the view carries «Deshacer».
«Otra fecha» asks the `snooze` question with subject `view`, answered with the view; one asked by a reminder is
answered as today. `Snoozed.ask` shows keep, another date or drop on the view. «Saltar esta vez» (repeating, no money)
and «Cambiar turno» call `skip_once_in` and `swap_turn_in` with the day or anchor shown; `follow_up.rhythm_in` returns
the turn days and anchor for that. «Otra fecha» of that keep-or-drop question asks `reschedule` with subject `view`,
also answered with the view.

Cases: each choice and its undo; «Más tarde» hidden when free time does not start today; an old revision → `bot.gone`;
the limit asks; skip with an old day → `bot.gone`; skip is absent on a bill and on a one-off; swap; a new date from the keep-or-drop question; a snooze question
from a reminder is answered as before.

Test: `tests/test_view_taps.py tests/test_view_answers.py tests/test_tap_snooze.py tests/test_answers.py
tests/test_callbacks.py tests/test_texts.py`.

## Step 5: title and note `[inline: worker unavailable]`

Files: `src/brain/view_taps.py`, `src/brain/view_edit_text.py`, `src/brain/answers.py`, `tests/test_view_answers.py`,
`tests/test_answers.py`.

«Editar» opens its menu. «Título» asks the `title` question with subject `view`, answered with the view; the reminder's
«Editar» keeps «Título cambiado: …». «Nota» asks `note`, with «Quitar» when there is one. The answer calls
`items.edit_in`. A blank answer (refused here: the operation stores it as empty) or a too long one is asked again.

Cases: title changed from the view and from a reminder; note set, replaced, removed; a blank note; the same update
twice → one change, the answer said again; a dropped item → `bot.gone`; an answer above the length limit.

Test: `tests/test_view_answers.py tests/test_answers.py tests/test_callbacks.py tests/test_texts.py`.

## Step 6: urgent, private, when and trips `[inline: worker unavailable]`

Files: `src/brain/view_taps.py`, `src/brain/view_edit_text.py`, `tests/test_view_taps.py`.

The buttons of «Editar»: `urgent` and `is_private` carry the value to set (`items.edit_in`); «Cuándo» opens the four
moments (`availability.set_moment_in`); «En viaje» opens «se pausa» and «sigue» (`set_needs_home_in` with no trip; the
trip review is 8f). The current values come from `availability.item_rules_in`. An unchanged «En viaje» writes nothing:
a write with no trip would clear a confirmed pause.

Cases: each switch both ways; a double tap; locking marks the sent message stale; each moment changes the next
reminder; «En viaje» from unknown to each value; the same value keeps a confirmed pause; a closed item → `bot.gone`.

Test: `tests/test_view_taps.py tests/test_availability_items.py tests/test_callbacks.py tests/test_texts.py`.

## Step 7: category, project and people `[inline: worker unavailable]`

Files: `src/brain/view_taps.py`, `src/brain/view_edit_text.py`, `src/brain/answers.py`, `src/brain/capture.py`,
`tests/test_view_taps.py`, `tests/test_view_answers.py`.

A paged list of `lists.entries_in`, the current one marked «✓», with «Quitar» and «Nuevo…». «Personas» picks the role
first (`counterparty`, `with`, `for`, `from`), then the person; a marked one's button says remove. A money item's
`counterparty` has no «Quitar», only replacement: remove the old one, then add the new one, in one transaction (the
database refuses a second one, not a removal). A stale remove tap on it → `bot.gone`. Removing the last `with` person
ends the turns.

«Nuevo…» asks `new_name`, then the item takes the entry. A name that exists, archived ones included, is taken (and
restored), not added twice; several people of that name are offered to pick. `capture` already does this for a new
person: move it where both use it, do not copy it.

Cases: set, change and remove each kind; a stale remove of a money item's counterparty; two roles for one person; the counterparty of a money item replaced; the last
`with` person removed with turns on; archived left out of the list; a new name; an existing name in other capitals; an
archived name; two people with the name; an entry removed since the list was shown → `bot.gone`; more entries than a
page; a double tap on add and on remove.

Test: `tests/test_view_taps.py tests/test_view_answers.py tests/test_lists.py tests/test_capture_confirm.py
tests/test_callbacks.py tests/test_texts.py`.

## Step 8: dates `[inline: worker unavailable]`

Files: `src/brain/view_taps.py`, `src/brain/view_edit_text.py`, `src/brain/answers.py`, `tests/test_view_answers.py`.

«Fecha» lists the three roles; one with a date offers «Cambiar» and «Quitar», an empty one asks at once. The question
is `date`, its subject the role, its `seen` the item's revision; the answer applies the same stale checks as «Otra
fecha» (`answers._outdated`) before reading the text with `answers.read_day`. The date that drives the item (`due`, else
`on`, else `start`) moves with `follow_up.reschedule_in`; another uses `items.set_date_in` with its clock time or range
shifted (`occurrences.shifted`), not flattened to a day. On a repeating item the role that repeats has no «Quitar», and
an empty role that ranks above it is not offered: the operation refuses both, and an answer would be asked forever.

Cases: add, change and remove each role; «Cambiar» keeps 15:00 and keeps a range's length; move a repeating occurrence
inside its period, and one past it asked again; the repeating item's missing buttons; a question answered after a done
on a repeating item → refused, nothing moves; a day that cannot be read is asked again; a day before today is taken as
given and the item shows as overdue.

Test: `tests/test_view_answers.py tests/test_answers_dates.py tests/test_callbacks.py tests/test_texts.py`.

## Step 9: how often, repeat and ignoring `[inline: worker unavailable]`

Files: `src/brain/data/presets.toml` (new), `src/brain/view_taps.py`, `src/brain/view_edit_text.py`,
`tests/test_view_reminders.py` (new).

«Avisos» calls `set_pace_in`, `set_repeat_in` and `set_on_ignore_in` with the choices of `presets.toml`. A button
carries the value itself (`2h`, `15d`), not its position, and one no longer offered → `bot.gone`. What an operation
refuses (a repeat on an item with a live `principal`) → `bot.gone`, nothing changed.

Cases: each pace and «Normal»; each repeat from date and from done; «No se repite»; each way of ignoring; a changed
file offers the new choices and refuses an old one; the next reminder changes; a closed item → `bot.gone`.

Test: `tests/test_view_reminders.py tests/test_follow_up_operations.py tests/test_callbacks.py tests/test_texts.py`.

## Step 10: turns, waiting and links `[inline: worker unavailable]`

Files: `src/brain/views.py`, `src/brain/item_taps.py`, `src/brain/view_taps.py`, `src/brain/view_edit_text.py`,
`tests/test_views.py`, `tests/test_view_reminders.py`.

«Turnos»: `set_turn_in` with the preset days; with no «con» person the menu opens the person list of step 7 for
`with`. «Esperar a» picks an open item (`set_wait_in`) or «No esperar». «Relacionar» lists the linked items first,
whatever their state (their button unlinks), then the open ones (`link_in`). `listing_in` and `count_in` gain an
`exclude` of ids, so the item itself and the linked ones leave no short page; `without_held=True`. `set_wait` takes
`lock_waits` before the item lock (`on_item(waits=True)`). A link or a wait locks both items in id order: `on_item` takes the other id and locks the two sorted, or the
tapped item would always go first.

Cases: turns on, changed, off; no «con» person; wait set and cleared; a wait that would form a circle → `bot.gone`;
link, unlink, a double tap; unlinking a closed item; an awaited item dropped since → `bot.gone`; two pages, with full
pages and the right count.

Test: `tests/test_views.py tests/test_view_reminders.py tests/test_follow_up_operations.py tests/test_items_edit.py
tests/test_callbacks.py tests/test_texts.py`.

## Step 11: the view shows what the menus change `[inline: worker unavailable]`

Files: `src/brain/follow_up.py`, `src/brain/screens.py`, `src/brain/screen_text.py`, `tests/test_item_view.py`,
`tests/test_follow_up_operations.py`, `tests/test_operations.py`.

The view gains a line each, only when set away from the default: urgent, private, when it reminds, pauses on a trip,
what ignoring does, turns, waits for. `follow_up.rhythm_in` also returns `on_ignore` and the awaited item, added to the shape step 4 gave it.

Cases: each line on and off; a long awaited title is cut; the view of an item with everything still fits.

Test: `tests/test_item_view.py tests/test_follow_up_operations.py tests/test_operations.py tests/test_texts.py`.

## Step 12: an undated item whose wait ends `[inline: worker unavailable]`

Files: `src/brain/pacing.py`, `tests/test_pacing_dates.py`, `tests/test_follow_up_repeats.py`.

When the awaited item is done, an undated item reminds at its next allowed moment, then goes on at
its pace (first row of «Decisions»). Moving only the start is not enough: the pace after the item's last message
(`_after_last`) must not hold it back when that message is not newer than `waits_since` (once a later one is sent, the
pace holds, so a repeating awaited item cannot make it remind every time). This applies to every undated item, urgent
included. «No esperar» and dropping the awaited item
clear `waits_since`, so they keep today's behaviour. A dated item still follows its date.

Cases: done at 19:00 on a working day → that evening; reminded at 18:00, waiting set at 18:05, done at 19:00 → that
evening; done during sleep → at wake; done then undone → silent again; a paced item → at once, then every pace; an item
whose `start` is after the done → at its `start`; a repeating item waiting again; the awaited item
repeats and is done again → the pace holds; an urgent item reminded at 18:00 → that evening; «No esperar» → as today.

Test: `tests/test_pacing_dates.py tests/test_follow_up_repeats.py tests/test_follow_up_acceptance.py`.

## Step 13: the specs `[inline: worker unavailable]`

Files: `docs/spec-telegram.md`, `docs/spec-follow-up.md`.

Telegram section 5: the view's buttons and menus, «Volver», and that `/ajustes`, the week and money are phases 8e and
8f. Section 2: the three new question kinds and `subject`. Follow-up section 6: what an undated item does when its wait
ends.

Test: none (docs); `tests/test_texts.py` stays green.

# Spec: follow-up

Module `follow-up` of `docs/spec-roadmap.md`, release R1. Status: **written**. Section 10 records the decisions taken on
2026-12-22.

## 1. Scope

When an open item reminds: pace, back-off, snooze, repeats, turns, waiting for another item and the morning check.
Isolation follows `spec-accounts.md` section 3. Whether an instant is allowed comes from `spec-availability.md` section 6.

Not here: sending, retries, grouping, voiding queued messages and late notices (`delivery`), bot wording and buttons
(`telegram`), turning words into fields (`capture`).

Two things stay apart:

- **Pace:** how often an open item reminds until it is done.
- **Repeat:** whether the item comes back after it is done.

## 2. Data

Every table has `id` and `user_id`, left out below. References between them are composite keys.

| Table | Field | Rule |
|---|---|---|
| `follow_up` | `item_id` | one per item, written when the item is created |
| | `next_fire_at` | `timestamptz`; empty means nothing to send |
| | `pace_every`, `pace_unit` | `hour` or `day`; empty means daily, or every `undated_every_days` for a non-urgent item with no date. A turn item with no pace has none: only its `turn` message |
| | `on_ignore` | `ask` (default), `never` (never give up) or `escalate` |
| | `paused_until` | set by snooze; never moves a date |
| | `snooze_count`, `last_response_at` | |
| | `snooze_revision` | 0 at first; an undo or a second tap that saw an older one changes nothing |
| | `created_at` | the undated pace counts from it |
| | `repeat_every`, `repeat_unit` | `day`, `week`, `month`, `year`; empty means one-off |
| | `repeat_up_to` | `done` repeats with slack («cada 2 o 3 días»): the second number; else empty |
| | `repeat_from` | `date` or `done` |
| | `repeat_anchor` | `date`, the first occurrence; the n-th is counted from it |
| | `turn_days`, `turn_anchor` | alternating turn: length, and a day one of the user's turns began |
| | `waits_for_item_id`, `waits_since` | do not remind until that item is done |
| `follow_up_attempt` | `follow_up_id`, `scheduled_for` | unique together: one firing per instant |
| | `kind` | `reminder`, `ask`, `turn` |
| | `fired_at`, `skipped` | `skipped`: firings merged into this one |
| `daily_check` | `day` | unique per user: the morning check of that day |

The item's own date (`item_date`) holds the next occurrence and follow-up moves it forward; which occurrence a done
closes is in section 6.

`app` can read, insert and update these tables under RLS, and cannot delete. The ticker and every operation lock the
`follow_up` row (`FOR UPDATE`) before they compute and write, so neither overwrites the other with an old value.

## 3. When reminding starts and stops

A day's reminder goes at the **first allowed instant of that day**. With the preset week, a `free` item speaks at 18:00
on a working day and 9:00 on a weekend; `work` at 9:00; `office` at 13:00.

| The item has | First reminder |
|---|---|
| a clock time (`at`) | that instant, also in sleep or work (availability D2) |
| `start` | that day |
| `on`, no `start` | the `on` day |
| `due` only | `due_lead_days` before its first day (F4); at once if that is past |
| no date, `urgent` | the next allowed instant |
| no date, not urgent | `undated_every_days` after it is added, at that pace (F3) |
| no date, money `held` or `advance` | never |

The first message of a non-urgent item goes no sooner than `quiet_after_save_minutes` after it is added. A clock time
the user said does not wait for this, and section 6 of availability still applies.

A range (`February`) starts on its first day. Reminding goes on past `due`. Only done or drop stops it: then
`next_fire_at` is emptied. Undo sets it again. No timer, error or failed send ever closes an item.

## 4. Ignored reminders

A **response** is done, snooze, any edit of the item or an answer to the bot. It sets `last_response_at`. An **ignored
day** is a day, in the user's zone, with a message delivered for the item and no response since. A failed send does not
count. Days with no message (weekend for work items, trips, off-turn) do not count.

| `on_ignore` | Day 1 | Days 2 to 7 | From day 8 (`ask_after_days`) |
|---|---|---|---|
| `ask` | item's pace | daily, or the item's pace if slower | asks keep, another date or drop; unanswered, asks every `ask_again_days`, except near a `due` (below) |
| `never` | item's pace | item's pace | item's pace; never asks |
| `escalate` (F2) | item's pace | from day `escalate_after_days`: every `escalate_every_hours`, treated as `urgent` | asks like `ask`; from then on no longer treated as urgent |

An unanswered ask never hides a deadline: from `due_lead_days` before a `due`, through that day, the item reminds
daily again; after it, back to the weekly ask.

«Mantener» is a response: the item returns to its pace and the count of ignored days starts again. «Otra fecha» moves the item's date (`due`, else `on`, else
`start`), showing the old one. «Dejar» is `drop_item`, with undo.

The word «insísteme» sets `escalate`. The words «hasta que lo haga» set `never` (F10); «cada hora» sets the pace. «Todos los días» sets a daily repeat (F11).

## 5. Snooze

| Choice | `paused_until` |
|---|---|
| «1 hora» | now plus `snooze_short_minutes`, kept as a clock time |
| «Más tarde» | `next_free(now)`; hidden if that is not later today |
| «Mañana» | the next day's first allowed instant |
| «Otra fecha» | the first allowed instant of the chosen day |

- `next_fire_at` becomes `next_allowed(item, paused_until)`. Due dates do not change.
- «1 hora» is sent at its instant: sleep, work and another person's turn do not move it. A trip that pauses the item
  does. A message more than `late_after_minutes` late follows the normal rules. The undo button leaves the item not
  snoozed.
- After `snooze_limit` snoozes of one item it asks keep, another date or drop. «Mantener» or done resets the count.
  Items with `never` are not asked.
- Every snooze has an undo button.
- A snooze never breaks a silence of section 3 or 6: «1 hora» on a waiting item, or on money held with no date, does
  not bring it back.

## 6. Repeats, turns and waiting

**Repeats.** Done closes one occurrence: `complete_item` is called with it as `occurrence_on`, and in the same
transaction follow-up moves the item's date to the next one. A repeated tap moves nothing.

For a `date` repeat, done closes the latest date of the series not after `done_on`; if that one is already closed, or
none has arrived, the next one. The item's date never moves back, except by undo. So a daily item missed on Monday and
done on Tuesday closes Tuesday, and a morning-check tick closes Monday and leaves Tuesday open.

| `repeat_from` | Next occurrence | Example |
|---|---|---|
| `date` | the date of the series after the one closed | flowers every 15 days; review goals daily |
| `done` | `done_on` plus the interval | write to a parent 2 days after the last time |

- Missed occurrences do not pile up, **except money** (F5): each unpaid month of a bill stays owed, a payment closes the
  oldest, and the message names them all. The `due` of each new month counts as a `due` for section 4.
- Undo moves the date back to the occurrence that completion closed.
- A clock time of a `date` repeat is the day's message on each occurrence, as many days from the repeat's date (`due`,
  else `on`, else `start`) as it was given. It is the question on the day the question is due,
  keeps to the user's turns, and unless the pace is hourly adds nothing to a day that already had a message since the last
  response.
- «Saltar esta vez» moves to the next occurrence with no completion. Drop ends the whole series.
- An interval of months or years keeps the anchor's day, or the month's last day if shorter.
- «Cada 2 o 3 días» is a `done` repeat of 2 days that sets `start` to `done_on` plus `repeat_every` and `due` to
  `done_on` plus `repeat_up_to` (F6): it reminds from day 2 and is overdue after day 3.
- «Otra fecha» on a repeating item moves this occurrence only, not past the next one. The series changes only by editing
  the repeat.
- Setting a repeat on an item with a live `principal` is refused (`spec-ledger.md`), checked under the item's lock, not one on
  its `money` row.

**Turns.** Turns alternate between the user and the item's `with` person, `turn_days` each, from `turn_anchor`. The item
reminds only in the user's turns, with one `turn` message at the first allowed instant of each (F7). Nothing more follows unless a pace or repeat is set
(«todos los días» is a daily repeat). A `turn` message asks for no answer: it adds no ignored day and is left out of the
morning check. «Cambiar turno» swaps them.

**Waiting.** With `waits_for_item_id`, the item is silent until that item has a completion, not undone, newer than both
`waits_since` and this item's own last completion (F8). So a repeating item waits again each time.
If the awaited item is itself done (a one-off, not a repeat), the wait is over while it stays done; undoing that done
makes the item wait again.
From `due_lead_days` before a `due` it reminds anyway. If the awaited item is dropped, the wait is removed and the user
is told.

When the wait ends, an item with a date still follows its date. One with no date, urgent or not, reminds at its next
allowed moment, even if it was reminded less than a pace ago; that happens once per wait, then it goes on at its pace.
«No esperar» and dropping the awaited item do not do this.

"When I get paid" is a monthly repeating item «Cobrar sueldo»; other items wait for it.

## 7. Firing

The ticker follows ADR-07: it claims due rows with `SKIP LOCKED`, writes the attempt and the `delivery` outbox rows and
advances `next_fire_at`, in one transaction. Before writing, it checks in that transaction:

- the item is `open`;
- it is still due, read after locking the row;
- the instant is allowed (an escalating item counts as urgent) and, with a turn, inside the user's turn. If not, it moves `next_fire_at` and writes nothing. A
  clock time the user gave skips the moment and turn checks, not the trip pause.

Many missed firings (sleep, an outage) become **one**, with `skipped` set. A change to the week, a day off, a trip, the
time zone, a setting or the item recomputes `next_fire_at` for what it affects, in the same transaction.

**Morning check.** At the end of sleep, if any item was reminded yesterday and is still open with no completion dated
yesterday, one message lists them; an item whose reminder was answered since, by done or «Saltar esta vez», is left
out. A tick completes with `done_on` yesterday. Setting `morning_check`, default on. It is
not a response and adds no ignored day.

**`ticker` grants** (F9):

| Table | Grant |
|---|---|
| `follow_up` | read; update `next_fire_at` |
| `follow_up_attempt`, `daily_check` | read and insert |
| `item` | read `id`, `user_id`, `state`, `urgent` only |
| `item_date` | read |
| `completion` | read, without `note` or `request_key` |
| `money` | read `id`, `user_id`, `item_id`, `direction` only |
| outbox | insert, and read what was delivered |

Every ticker query filters by `user_id`. These grants give it no title or name and no way to change an item. Older
grants still let it read trip names, day change notes and channel ids; phase 9 narrows them. Message text is built by
`delivery`, which reads each user's items as `app`, with `app.user_id` set.

## 8. Operations and settings

Each operation is reachable by command, button, API and tool: set or clear pace, `on_ignore`, repeat, turn or wait;
snooze and undo; skip once; keep or reschedule; `recompute`; show when an item reminds next.

| Setting | Default |
|---|---|
| `due_lead_days` | 3 |
| `undated_every_days` | 7 |
| `quiet_after_save_minutes` | 60 |
| `ask_after_days` | 8 |
| `ask_again_days` | 7 |
| `escalate_after_days` | 3 |
| `escalate_every_hours` | 3 |
| `snooze_short_minutes` | 60 |
| `snooze_limit` | 3 |
| `morning_check` | on |

```
Arreglar el foco
Cada hora, hasta que lo hagas

[Hecho] [1 hora] [Mañana] [Más]
```

```
Llevas 8 días sin responder:
Ordenar los papeles

[Mantener] [Otra fecha] [Dejar]
```

```
Ayer quedó pendiente:
☐ Escribir a mamá
☐ Revisar objetivos

Toca lo que sí hiciste.
```

| Module | Contract |
|---|---|
| `items` | `complete_item` takes `occurrence_on`. Follow-up moves `item_date` of repeating items; dates are otherwise the user's |
| `ledger` | An `occurrence_payment` closes the oldest unpaid occurrence |
| `availability` | `is_allowed` and `next_allowed` take urgency as an argument: true for `item.urgent` or an item now escalating |
| `delivery` | Gets attempt, item, kind, `scheduled_for`, `skipped`. Builds the text as `app`. Voids queued messages on done, snooze or drop, and marks delivered ones on the outbox row |
| `capture` | Fills pace, `on_ignore`, repeat, turn and wait from words |
| `operations` | Export leaves a locked item's follow-up out unless asked |

No follow-up data is sent to AI. Logs carry `user_id` and ids only.

## 9. Acceptance and boundaries

Automated, against a real PostgreSQL, with a fixed clock, preset week, zone `America/Lima`, invented data. The new
tables also pass `accounts` A1 to A6. The kill tests of `spikes/ticker/` carry over.

| # | Given | Then |
|---|---|---|
| N1 | a `free` item starting on a working day | fires at 18:00, once |
| N2 | an hourly `never` item, overnight | nothing in sleep; one message at the next allowed instant |
| N3 | a clock time of 07:00 | fires at 07:00 |
| N4 | an `ask` item, no response | the 8th day with a message carries the question; still `open` |
| N5 | every send failing for 10 days | no question, no closing, still scheduled |
| N6 | a third snooze | asks; dates unchanged throughout |
| N7 | a 15-day repeat done late | the next date is on the series, after today |
| N8 | a `done` repeat of «2 o 3 días» | starts 2 days after `done_on`, overdue after 3 |
| N9 | a bill unpaid two months, then one payment | the oldest closes, one month still owed |
| N10 | the same done tap twice | the date moves once |
| N11 | a weekly turn | silent on the other week, one `turn` message on return |
| N12 | a waiting item; the other done, then undone | reminds, then silent again |
| N13 | done, then undo | the date and `next_fire_at` return |
| N14 | sleep, a trip or the zone changes | `next_fire_at` follows |
| N15 | two tickers, or a kill mid-batch | each firing once |
| N16 | `ticker` | cannot read a title, write an item or cross users |
| N17 | something open from yesterday, and nothing open | one morning check, then none |
| N18 | `ticker`, a due row | writes the attempt and the outbox row and moves `next_fire_at` |
| N19 | an `ask` item with an unanswered question and a later `due` | daily from 3 days before it, weekly after it |
| N20 | an `escalate` item, ignored | every 3 hours from day 3, also at lunch; asks on day 8 and is not urgent after; «Mantener» starts over |
| N21 | a daily repeat missed one day, then done; or ticked in the morning check | done closes that day; the tick closes yesterday and today stays open |
| N22 | any order of done, drop, snooze, wait, turn and undo | every open item can still remind |

The roadmap's examples: 1 `on`; 4 waiting; 8 `date` repeat; 11 hourly `never`; 13 daily repeat on `work`; 14 `done`
repeat with slack; 15 turn; 16 `urgent`.

- **Always:** check the item is open before firing; hold, never drop.
- **Ask first:** a new `ticker` grant, pace unit or `on_ignore` value.
- **Never:** close an item; move a due date on a snooze; message a contact.

## 10. Decisions

Taken by the owner on 2026-12-22.

| # | Question | Decision |
|---|---|---|
| F1 | The day-8 question is ignored too. Then what? | Ask weekly; daily again from 3 days before a `due` |
| F2 | What does "escalate" do? | After 2 ignored days, so from day 3: every 3 hours, treated as urgent, until the day-8 question. Set with «insísteme» |
| F3 | No date, not urgent: does it remind? | Weekly |
| F4 | Only a deadline: how early does it start? | 3 days before |
| F5 | A monthly bill missed twice | Both stay owed; other repeats do not pile up |
| F6 | «Cada 2 o 3 días» | Remind from day 2, overdue after day 3 |
| F7 | On the other person's week | Silent on the other week; one message when your turn starts. On your turn, nothing more unless a pace or repeat is set |
| F8 | «Cuando me paguen» | The item waits for another item («Cobrar sueldo») to be done |
| F9 | May `ticker` read these tables? | Yes, the grants of section 7; `delivery` reads titles as `app` |
| F10 | «Cada hora hasta que lo haga» | Hourly and never give up: no back-off, no question |
| F11 | «Revisar objetivos todos los días» | A daily repeat: each day is done on its own, a missed day does not pile up |

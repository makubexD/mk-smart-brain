# Spec: availability

Module `availability` of `docs/spec-roadmap.md`, release R1. Status: **written**. Section 9 records the decisions taken on
2026-12-22.

## 1. Scope

When the user can be reminded: sleep, work, lunch, free time, national holidays, days off and trips. Isolation follows
`spec-accounts.md` section 3.

Not here: cadence, snooze choices, holding a message, grouping and the morning check (`follow-up`), turning text into
fields (`capture`), bot wording and buttons (`telegram`). The time zone is `app_user.timezone` (`accounts`).

## 2. Data

Every table has `id` and `user_id`, left out below.

| Table | Field | Rule |
|---|---|---|
| `week_block` | `kind` | `sleep`, `work` or `lunch` |
| | `weekdays` | the days the block starts on |
| | `starts`, `ends` | local `time`, never equal; `ends` before `starts` means the next day |
| `day_change` | `first_day`, `last_day` | `date`; equal for one day |
| | `kind` | `off` (no work) or `work` (works that day) |
| | `note` | optional: «vacaciones», «permiso» |
| | `created_at` | where two overlap, the newer one wins |
| `trip` | `first_day`, `last_day` | `date` |
| | `name` | optional |
| `item_availability` | `item_id` | one record per item, by composite key |
| | `moment` | `free`, `work`, `office` or `any`; empty means `free` |
| | `needs_home` | whether it pauses on a trip; empty until the user says |
| | `confirmed_trip_id`, `confirmed_due` | the confirmed pause of an item with a `due` (section 3) |

- **Free time is never stored.** It is what is left after sleep and work. Sleep wins where the two overlap.
- Lunch is part of work. It matters for `office`, and for `free` items as the two settings below say.
- A block belongs to the day it starts: Friday 22:00 to Saturday 09:00 is Friday's sleep. A `day_change` on Saturday
  does not move it.
- At least one minute of every day must be left awake.
- Times are wall-clock times in the user's current zone. A time the clock skips moves to the next one that exists.

**Preset**, written when the user is created, all editable:

| Block | Days | Time |
|---|---|---|
| sleep | every day | 22:00-09:00 |
| work | Monday to Friday | 09:00-18:00 |
| lunch | Monday to Friday | 13:00-14:00 |

**Settings** (roadmap section 2), changeable at any time:

| Key | Default | Effect |
|---|---|---|
| `lunch_is_personal` | off | `free` items may be reminded in the lunch block |
| `urgent_at_lunch` | on | `free` items marked `urgent` may be reminded in the lunch block |

## 3. Days and trips

A day is a **working day** when the newest `day_change` covering it says `work`, or when none covers it, it has a
`work` block and it is not a national holiday. A `day_change` of `work` on a day with no block (a Saturday) uses the
hours of the nearest earlier day that has one.

- **National holidays of Peru** are a data file in the repo, `src/brain/data/holidays/PE.csv` (`date`, `name`), not a table: the
  same for everyone and public. The user overrides one with a `day_change` of `work`.
- Each year's rows are added before the year starts and checked against the official gazette, El Peruano. R1 does not
  ship without the current and the next year. A year with no rows is reported to the owner, not silently treated as having no holidays.
  `bot` tells it once for each missing year, as soon as the owner is not asleep:
  «No tengo los feriados de {years}: esos días los trato como normales. Agrégalos en PE.csv y actualiza la app.»
- Days the government declares non-working are not in the file; the user marks them as a day off.
- **Leave, PTO and holiday modes** are one thing: a `day_change` of `off` over one day or a range. Such a day behaves
  like a weekend. It pauses nothing but work.
- **A trip does not imply leave**, and leave does not imply a trip.

**Trip review.** When a trip is saved, the bot lists the open items with what will happen to each:

- **Pausa:** `needs_home` is true and, for an item with a `due`, the pause is confirmed for this trip. Not reminded from
  `first_day` to `last_day`.
- **Sigue:** the rest, also an item with `needs_home` true whose `due` is outside the trip and not confirmed.
- **Vence en el viaje:** `due` falls inside the trip and the item is not paused. Listed apart, and keeps reminding.

A tap moves an item between lists and is saved in `needs_home`, so the next trip proposes it. For any item with a `due`
the tap asks to confirm first, and the confirmation holds for that trip and that due day: another trip or a new due day
asks again. Pausing changes no date and closes nothing; reminders resume the day after
`last_day`. An item added during a trip follows its `needs_home`.

The trip does not change the time zone. When the user says where they are, `accounts` handles it.

## 4. Moments

`moment` says when an item may be reminded:

| `moment` | Working day | Other day | Example |
|---|---|---|---|
| `free` (default) | awake, outside work; also lunch, as the settings say | any time awake | fix a lamp; company invoices |
| `work` | inside work | never | review work objectives |
| `office` | the lunch block; on a day off that is not a weekend or holiday, the usual work hours | never | call a clinic |
| `any` | any time awake | any time awake | |

- `office` follows when offices are open: a national holiday closes it even if the user works.
- **A clock time the user gave** (`item_date.at`) is used as said, whatever the `moment`, also during work or sleep.
  It applies to that one message; repeats and nags after it follow the rows above.

## 5. Operations

Each is reachable by command, button, API and tool.

| Operation | Notes |
|---|---|
| show week | the blocks, coming days off, holidays and trips |
| set sleep, work or lunch | a change typed as free text is shown and confirmed before saving |
| change a setting | section 2 |
| add or remove a day off or a work day | «hoy no trabajo» is one tap |
| add, edit or remove a trip | opens the review |
| set an item's moment or `needs_home` | |

`/horario` in Telegram:

```
Tu semana
Duermes: todos los días, 22:00 a 9:00
Trabajas: lun a vie, 9:00 a 18:00
Almuerzo: 13:00 a 14:00
Libre: el resto

Próximo feriado: vie 1 ene, Año Nuevo

[Sueño] [Trabajo] [Almuerzo]
[Día libre] [Viaje]
```

In Telegram:

| Button | Does |
|---|---|
| «Sueño», «Trabajo», «Almuerzo» | the saved hours; then «Todos», «Lun a vie», «Sáb y dom» or «Elegir días», «Poner hora» (typed, saved on «Guardar») or «No en estos días» |
| «Día libre» | the coming days off and work days: «Hoy», «Mañana», «Otras fechas…», «Trabajo un día…», «Quitar» by number |
| «Viaje» | the coming trips by number and «Nuevo viaje…»; a trip has «Revisar», «Cambiar fechas…» and «Quitar» |

The trip review:

```
Viaje: 10 al 15 de marzo

Vence en el viaje (sigue)
• Pagar la luz (12 mar)

Pausa
• Arreglar el foco

Sigue
• Escribir a mamá

Toca uno para cambiarlo.
```

In Telegram the lines are numbered from 1 on each page, with a button per number. A number moves that item between
«Pausa» and «Sigue»; for an item with a `due`, pausing asks first, with «Pausar» and «No».

## 6. What other modules build on

`follow-up` asks these and decides what to do with the answer; it says whether the item counts as urgent. All read the user's zone. They are application code over the
stored data and the holiday file, which the process that runs the ticker loads; none is SQL.

| Query | Answers |
|---|---|
| `is_allowed(item, instant, urgent)` | may this item be reminded now: moment and trip pause |
| `next_allowed(item, instant, urgent)` | the first instant at or after it that is allowed; empty if none in 366 days |
| `next_free(instant)` | the start of the next free time: «en mi rato libre»; lunch counts only with `lunch_is_personal` |
| `next_wake(instant)` | the end of the next sleep: where held messages go, and «mañana» |
| `is_asleep(instant)` | |

| Module | Contract |
|---|---|
| `follow-up` | Holds what falls in sleep until `next_wake`, never drops it. Owns snooze and the morning check. |
| `capture` | Sets `moment` from words: work words to `work`, calls to a business to `office`. Fills day changes and trips |
| `items` | Unchanged: `item_availability` is this module's table. Closes the "needs being in Peru" point of its section 10 |
| `operations` | Export leaves a locked item's record out unless asked |

- Schedules and trips are never sent to AI. Logs carry `user_id` and ids, never trip names or notes.

- `ticker` has `SELECT`, and nothing else, on `week_block`, `day_change`, `trip`, `item_availability` and
  `user_setting` (D7).

## 7. Acceptance

Automated, against a real PostgreSQL. The new tables also pass `accounts` A1 to A6. Preset week, zone `America/Lima`,
invented holiday rows.

| # | Given | Then |
|---|---|---|
| V1 | a `free` item on a working Friday at 17:59, 18:00, 21:59, 22:00 | no, yes, yes, no |
| V2 | Saturday 08:59 and 09:00 | asleep, then free |
| V3 | a `work` item on a holiday that is a Tuesday | not allowed; next is Wednesday 09:00 |
| V4 | a `free` item on that holiday at 11:00 | allowed |
| V5 | that holiday with a `day_change` of `work` | a working day; `office` items stay closed |
| V6 | leave from Monday to Friday | no `work` reminders; next is the Monday after at 09:00 |
| V7 | leave, then a newer `work` day inside it | that day only is worked |
| V8 | an `office` item at 10:00 on a working day | next is 13:00 |
| V9 | a clock time of 07:00 | allowed at 07:00; its later nag waits until 09:00 |
| V10 | sleep edited to 23:00-07:00 | 22:30 is free, 07:30 is free |
| V11 | the zone changes | the same wall-clock hours in the new zone |
| V12 | a trip and an item with `needs_home` true | not allowed during it, allowed the day after |
| V13 | a trip and an item with no record, due inside it | never paused without a confirmed tap |
| V14 | an item with no `due` paused on one trip | proposed as paused on the next; one with a `due` asks again |
| V15 | a year missing from the holiday file | reported |
| V16 | user B's item | user A cannot set its moment |
| V17 | a `free` item on a working day at 13:00, urgent and not | allowed, not allowed |
| V18 | `lunch_is_personal` on, `urgent_at_lunch` off | both allowed at 13:00 |
| V19 | `ticker` | reads these tables for every user; cannot write them |

Shape check against the roadmap's examples:

| # | Stored as |
|---|---|
| 1 | `office` |
| 2 | `free`, so evenings and weekends |
| 5 | trip saved; the item's `start` is in `items` |
| 11 | `free`; the hourly pace is `follow-up` |
| 13 | `work` |
| 15 | `free`; the alternating turn is `follow-up` |

## 8. Boundaries

- **Always:** derive free time; ask before saving a schedule read from free text.
- **Ask first:** a new moment or block kind; another country's holidays; any `ticker` grant.
- **Never:** pause an item with a deadline without a tap; change a date or close an item because of a schedule or trip.

## 9. Decisions

Taken by the owner on 2026-12-22. Before this spec: easy setup, leave and holiday modes, national holidays preloaded, trip
review, silence during sleep, weekday lunch for calls that need office hours.

| # | Question | Decision |
|---|---|---|
| D1 | Which items speak during work? | `work` items, `office` ones at lunch, and urgent ones at lunch. Both lunch rules are settings |
| D2 | A clock time you gave falls in sleep | Send it then, once. An exception to Q2's "silent during sleep" |
| D3 | What is stored? | Sleep, work and lunch only; free time is the rest |
| D4 | What does leave or a holiday change? | The day behaves like a weekend; nothing else pauses |
| D5 | Trip: an item you never marked | Carries on; your correction is remembered per item |
| D6 | Days the government declares non-working | Not preloaded; mark them as days off |
| D7 | May `ticker` read these tables for all users? | Yes, read only, including the settings in `user_setting` |

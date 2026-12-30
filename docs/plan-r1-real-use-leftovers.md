# Plan: R1 real use, phase 4 (leftovers from the live tests)

Roadmap: `docs/plan-r1-real-use.md`. Branch: `feat/r1-real-use-leftovers`. Invented data only (the repository is
public). Every new word goes in `text/es.toml` or `rules/es.toml`, none in Python. Fix the class of problem, not the
sentence. This project is Claude only: a `[worker]` step is done in the main session, `Route: inline:worker
unavailable`.

**Test** (every step): the step's command, then `bash scripts/check.sh`. Paths below are under `src/brain/` and
`tests/`. An existing expected value that changes is a finding, unless the step names it. New parser cases go in
`tests/test_parse.py` unless the step names another file.

## Choices made

Change one before `/next`; the steps follow this list.

| #   | Choice                                                                                          |
| --- | ----------------------------------------------------------------------------------------------- |
| D1  | A snoozed reminder line says when it comes back (mockup below)                                  |
| D2  | No date under «Hoy» stays, as decided in U4                                                     |
| D3  | Typos («recordarmerlo») are not guessed. Matching near words would also catch real things to do |
| D4  | «cuando voy a cobrar» after «que es» stays a note about a date, not a wait                      |

D1, the line of a reminder after «1 hora» in work hours:

```
Regar las plantas
⏰ Pospuesto · aviso hoy 18:00        (today it says only «⏰ Pospuesto»)
[Deshacer]
```

Left as they are (each keeps its words in the title, or only offers):

- A second debt in one message, «Nora me debe 70 soles, Julio 30 soles».
- Something owed that is not money (a later release).
- «pagar 80 soles a Trujillo» saves a place; «a Nora ya le debo» is offered, not saved.
- «Dr. Domingo, Nora me debe» saves Nora alone.
- A sleep note on an item with no pace or repeat stays in the title.

## Step 1: Project names `[worker]`

Files: `read_links.py`, `rules/es.toml`, `tests/test_parse.py`, `docs/spec-capture.md` (section 5, Project).

- `[project] not_a_name` adds words that describe a project: nuevo, nueva, pendiente, grande, pequeño, chico, actual,
  anterior, otro, otra, mismo, próximo, pasado, personal.
- A capitalised word after «proyecto», or after the first word of a name, is part of the name even if listed
  (not the joins). In a message all in capitals the list applies as today.
- `_ProjectName` yields every candidate in order; `_new_project` takes the first that `_is_taken` does not refuse.

| Message                                                   | Offered            |
| --------------------------------------------------------- | ------------------ |
| pintar la sala, es el proyecto nuevo                      | none               |
| avanzar el proyecto pendiente                             | none               |
| comprar pintura, proyecto Casa Final                      | Casa Final         |
| cotizar el proyecto Nueva Era                             | Nueva Era          |
| terminar el proyecto final                                | none               |
| PROYECTO PARA MAÑANA                                      | none               |
| proyecto Feria para Ana                                   | Feria              |
| proyecto de Ana y también el proyecto Terraza (Ana known) | Terraza            |
| comprar tablas, proyecto terraza                          | Terraza (as today) |

Test: `bash scripts/pg.sh uv run pytest -q tests/test_parse.py tests/test_read_links.py tests/test_capture_*.py`

## Step 2: Money kept that names two relatives is nobody's `[inline: money, the wrong owner is a High]`

Files: `parse.py`, `tests/test_parse.py`, `docs/spec-capture.md` (section 5, Relative).

In `_owner_unclear`, two «de mi <relative>» differ when the relative or the capitalised name right after it differs
(one with a name and one without also differ). Today only the relative is compared.

| Message (Rosa known)                                 | Counterparty                 |
| ---------------------------------------------------- | ---------------------------- |
| guardar 300 soles de mi tía Carla y de mi tía Rosa   | none                         |
| guardar 300 soles de mi tía Rosa y de mi tía Carla   | none                         |
| guardar 300 soles de mi tía Carla y de mi tía        | none                         |
| guardar 300 soles de mi tía Rosa                     | Rosa                         |
| guardar 100 soles de mi tía Rosa y 50 de mi tía Rosa | Rosa (as today if it is now) |

Test: `bash scripts/pg.sh uv run pytest -q tests/test_parse.py tests/test_capture_money.py`

## Step 3: More words join two names, so nobody is saved `[inline: money, a wrongly saved person]`

Files: `capture.py` (`_shares`), `rules/es.toml`, `tests/test_capture_review.py`, `docs/spec-capture.md` (section 5,
Shared money).

`[person] joiners = ["&", "/", "+", "más", "junto con", "y al", "y su"]`, used beside «,», «y», «e» in all three
looks of `_shares` (after the name, before it, further off). After a joiner, a possessive or «su» may come first. A
joiner counts only with a capitalised name or «mi …» on its other side.

| Message                                | Saved without a tap |
| -------------------------------------- | ------------------- |
| le debo 50 soles a Nora y al Paco      | nobody              |
| Nora & Paco: a Paco le debo 20 soles   | nobody              |
| a Nora / Paco les debo 20 soles        | nobody              |
| le debo 30 soles a Nora junto con Paco | nobody              |
| Nora y su Paco me debe 40 soles        | nobody              |
| le debo 50 soles a Nora más tarde      | Nora (as today)     |
| le debo 50 soles a Nora, más el pasaje | what it saves today |

Test: `bash scripts/pg.sh uv run pytest -q tests/test_capture_*.py`

## Step 4: «muy urgente» leaves no hanging word `[worker]`

Files: `parse.py`, `read_follow.py`, `rules/es.toml`, `tests/test_parse.py`.

- `[title] urgent_after = ["muy", "súper", "demasiado", "bien", "es", "está"]`: an urgent word right after one of these
  is still read, and stays in the title (`_in_sentence`).
- `[repeat] intensifiers = ["muy", "súper", "tan", "demasiado"]`: «no es muy urgente», «nada urgente» are not urgent.
  The `not_urgent` rule in `read_follow` allows one of them before the urgent word.

| Message                            | Urgent | Title        |
| ---------------------------------- | ------ | ------------ |
| pagar la luz que es muy urgente    | yes    | unchanged    |
| pagar la luz, es demasiado urgente | yes    | unchanged    |
| llamar a Ana, muy urgente          | yes    | unchanged    |
| pagar la luz, urgente              | yes    | pagar la luz |
| pagar la luz, no es muy urgente    | no     | unchanged    |
| pagar la luz, no es tan urgente    | no     | unchanged    |

Test: `bash scripts/pg.sh uv run pytest -q tests/test_parse.py tests/test_read_moments.py`

## Step 5: More ways to say «vence», and «esta semana, no» `[worker]`

Files: `rules/es.toml`, `read_dates.py`, `tests/test_parse.py`, `docs/spec-capture.md` (section 3).

- `[date] due` adds «vencen», «caduca», «caducan». Not the past («vencieron»): the date read would be a week ahead.
- `this_week_not_after`: a comma may stand between «esta semana» and the word («esta semana, no»).

| Message                                | Read                        |
| -------------------------------------- | --------------------------- |
| pagar las cuotas que vencen el viernes | `due` Friday, title whole   |
| los recibos que caducan mañana         | `due` tomorrow, title whole |
| las facturas vencen el viernes         | `due` Friday, as «vence»    |
| llamar al banco, esta semana, no       | no date                     |
| llamar al banco esta semana, nos urge  | `on` this week              |

Test: `bash scripts/pg.sh uv run pytest -q tests/test_parse.py tests/test_capture_*.py`

## Step 6: The «que» after a dated request leaves with it `[worker]`

Files: `parse.py` (`_hanging`), `rules/es.toml`, `tests/test_parse.py`.

When a date part's words start with a request verb («recuérdame», «avísame» …) and «que» follows them, «que» leaves
too. Not before «que viene», «que pueda», «que es».

| Message                                                           | Title                           |
| ----------------------------------------------------------------- | ------------------------------- |
| el 30 tengo feria, recuérdame 3 días antes que debo comprar toldo | tengo feria, debo comprar toldo |
| recuérdame mañana que hay que sacar la basura                     | hay que sacar la basura         |
| avísame el viernes que viene                                      | as today                        |
| avísame que debo llevar sillas                                    | unchanged                       |
| recuérdame mañana que es cumple de Ana                            | as today                        |

The `date` part keeps its own words, so removing it brings back the request and «que» together.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_parse.py tests/test_capture_remove.py tests/test_examples_replay.py`

## Step 7: More ways to say «when I get paid» `[worker]`

Files: `read_follow.py`, `rules/es.toml`, `tests/test_parse.py`, `docs/spec-capture.md` (section 4).

- `[wait] pay` adds «cuando cobre», «apenas cobre», «en cuanto cobre», «apenas me paguen», «en cuanto me paguen»,
  «cuando me depositen», «cuando voy a cobrar», «cuando vaya a cobrar».
- `collect` becomes a list, ["cobrar", "cobre"]: with «a» and a person after it, it is collecting, not a wait.
- Right after «que es», none of them is a wait (D4).

| Message                                        | Wait for pay |
| ---------------------------------------------- | ------------ |
| pagar el gas cuando cobre                      | yes          |
| pagar el gas apenas me paguen                  | yes          |
| pagar el gas cuando me depositen               | yes          |
| pagar el gas cuando voy a cobrar               | yes          |
| avisarme cuando cobre a la señora Nora         | no           |
| comprar pan cuando cobre a fin de mes          | yes          |
| pagar el gas el 30, que es cuando voy a cobrar | no           |

Test: `bash scripts/pg.sh uv run pytest -q tests/test_parse.py tests/test_capture_schedule.py`

## Step 8: A snoozed line says when it comes back `[inline: user-facing text, more than 4 files]`

Files: `channel.py`, `messages.py`, `layout.py`, `text/es.toml`, `tests/test_tap_snooze.py`, `tests/test_layout.py`,
`docs/spec-delivery.md`.

`Line` gets `again_at: datetime | None`, filled for a snoozed line from `follow_up.next_reminder_in` (the real next
reminder, after work hours and sleep, not `paused_until`). Text `state_snoozed_until = "⏰ Pospuesto · aviso {when}"`,
`{when}` as «hoy 18:00», «mañana 9:00» or «vie 15 ene 9:00» in the user's zone, from the words already in `es.toml`.
No next reminder: «⏰ Pospuesto», as today. A grouped message says it on that item's line.

| Snooze                              | Line                              |
| ----------------------------------- | --------------------------------- |
| «1 hora», next reminder today 18:00 | ⏰ Pospuesto · aviso hoy 18:00    |
| «Mañana»                            | ⏰ Pospuesto · aviso mañana …     |
| to a day two weeks ahead            | ⏰ Pospuesto · aviso {day} {time} |
| silent item (held money, no date)   | ⏰ Pospuesto                      |

Test: `bash scripts/pg.sh uv run pytest -q tests/test_tap_snooze.py tests/test_layout.py tests/test_delivery_*.py
tests/test_swipes.py`

## Step 9: «cancelar» gives the keep-or-drop question back `[worker]`

Files: `item_taps.py`, `answers.py`, `tests/test_answers_dates.py`.

«Otra fecha» on the bot's own keep-or-drop message removes its buttons. The prompt asked from there gets a subject that
says so; `_cancel` then sends the question (title, «Seguir», «Otra fecha», «Soltar») again, with the revision of now.
The reminder and item-view cases stay as today. The `shortcut:` comment goes.

| Cancel of «Otra fecha» asked from | After «cancelar»                       |
| --------------------------------- | -------------------------------------- |
| the keep-or-drop message          | said cancelled, and the question again |
| the same, item done meanwhile     | said cancelled only                    |
| a reminder                        | the reminder redrawn (as today)        |
| the item view                     | said cancelled only (as today)         |
| the same cancel message twice     | the same answer                        |

Test: `bash scripts/pg.sh uv run pytest -q tests/test_answers*.py tests/test_tap_snooze.py`

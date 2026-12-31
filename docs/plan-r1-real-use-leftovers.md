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
| D1  | A snoozed reminder line says when it comes back, always as a date and time (mockup below)       |
| D2  | No date under «Hoy» stays, as decided in U4                                                     |
| D3  | Typos («recordarmerlo») are not guessed. Matching near words would also catch real things to do |
| D4  | «cuando voy a cobrar» after «que es» stays a note about a date, not a wait                      |

D1, the line of a reminder after «1 hora» in work hours:

```
Regar las plantas
⏰ Pospuesto · aviso mié 30 dic 18:00    (today it says only «⏰ Pospuesto»)
[Deshacer]
```

Left as they are (each keeps its words in the title, or only offers):

- A second debt in one message, «Nora me debe 70 soles, Julio 30 soles».
- Something owed that is not money (a later release).
- «pagar 80 soles a Trujillo» saves a place; «a Nora ya le debo» is offered, not saved.
- «Dr. Domingo, Nora me debe» saves Nora alone.
- «le debo 50 soles a Ana & Nora» with Ana already saved links Ana alone.
- An old message keeps the time it showed if a settings change later moves the reminder.
- A sleep note on an item with no pace or repeat stays in the title.

## Step 1: Project names `[worker]`

Files: `read_links.py`, `rules/es.toml`, `tests/test_parse.py`, `docs/spec-capture.md`.

- New `[project] describes = ["nuevo", "nueva", "pendiente", "grande", "pequeño", "chico", "actual", "anterior",
"otro", "otra", "mismo", "próximo", "pasado", "personal"]`. A lower-case word of it is no name when it is right after
  «proyecto» with no join. It is not added to `not_a_name`, so «proyecto de la casa nueva» stays «Casa nueva».
- A title-case word (`istitle`, so not «NUEVO») right after «proyecto», or after the first word of a name, is part of
  the name even if listed (not the joins). In a message all in capitals the lists apply as today.
- `_ProjectName` yields every candidate in order; `_new_project` takes the first that is not too long (`MAX_NAME`) and
  that `_is_taken` does not refuse.

«A `describes` word» above means one that is not title-case: «NUEVO» is refused too.

| Message                                                   | Offered     |
| --------------------------------------------------------- | ----------- |
| pintar la sala, es el proyecto nuevo                      | none        |
| avanzar el proyecto pendiente                             | none        |
| el proyecto NUEVO de la semana                            | none        |
| comprar pintura, proyecto Casa Final                      | Casa Final  |
| cotizar el proyecto Nueva Era                             | Nueva Era   |
| terminar el proyecto final                                | none        |
| PROYECTO PARA MAÑANA                                      | none        |
| proyecto Feria para Ana                                   | Feria       |
| proyecto de Ana y también el proyecto Terraza (Ana known) | Terraza     |
| avanzar el proyecto de la casa nueva                      | Casa nueva  |
| el proyecto de la casa grande                             | Casa grande |
| el proyecto de otra tienda                                | Otra tienda |
| comprar tablas, proyecto terraza                          | Terraza     |

Test: `bash scripts/pg.sh uv run pytest -q tests/test_parse.py tests/test_read_links.py tests/test_capture_*.py`

## Step 2: Money kept that names two relatives is nobody's `[inline: money, a wrong owner is a High]`

Files: `parse.py`, `tests/test_parse.py`, `docs/spec-capture.md`.

In `_owner_unclear`, two «de mi <relative>» differ when the relative or the next two words after it differ, in any
case. So a name and no name differ, and so do two names that nobody saved.

| Message (Rosa known)                                  | Counterparty |
| ----------------------------------------------------- | ------------ |
| guardar 300 soles de mi tía Carla y de mi tía Rosa    | none         |
| guardar 300 soles de mi tía Rosa y de mi tía Carla    | none         |
| guardar 300 soles de mi tía rosa y de mi tía carla    | none         |
| guardar 300 soles de mi tía carla y de mi tía rosa    | none         |
| guardar 300 soles de mi tía Rosa Paz y de mi tía Rosa | none         |
| guardar 300 soles de mi tía Carla y de mi tía         | none         |
| guardar 300 soles de mi tía Rosa                      | Rosa         |
| guardar 100 soles de mi tía Rosa y 50 de mi tía Rosa  | as today     |
| guardar 300 soles de mi tía carla y de mi tía lucía   | none         |

Test: `bash scripts/pg.sh uv run pytest -q tests/test_parse.py tests/test_capture_money.py tests/test_read_real_use.py`

## Step 3: More ways to name a second person, so nobody is saved `[inline: money, a wrongly saved person]`

Files: `capture.py`, `rules/es.toml`, `tests/test_capture_review.py`, `docs/spec-capture.md`.

In `_shares`:

- `[person] joiners = ["&", "/", "+", "más", "junto con"]`. The first two looks (after the name, before it) take them
  beside «,», «y», «e». The third (further off) takes them beside «y», «e» only, never the comma, or «Ayer, Nora me
  debe 70 soles» would stop saving Nora. The symbols need no spaces («Nora/Paco»), so no word boundary is asked of them.
- After a joiner may come «a» or «al», then an article («la», «el»), then a title («don», «doña», «señor», «señora»),
  each optional (lists in rules), then «mi» or «su».
- The other side counts as someone with a capitalised name that is no weekday or date word, a `[person.kin]` word with
  or without «mi», «mi …», or «su …» whatever follows. An offer instead of a save is the only cost.

| Message                                       | Saved without a tap |
| --------------------------------------------- | ------------------- |
| le debo 50 soles a Nora y al Paco             | nobody              |
| le debo 50 soles a Nora y a su hermana        | nobody              |
| le debo 50 soles a Nora y su mamá             | nobody              |
| le debo 50 soles a Nora y a la Carla          | nobody              |
| le debo 50 soles a Nora y a don Paco          | nobody              |
| le debo 30 soles a Nora junto con Paco        | nobody              |
| le debo 20 soles a Nora / Paco                | nobody              |
| le debo 20 soles a Nora/Paco                  | nobody              |
| le debo 20 soles a Nora&Paco                  | nobody              |
| Nora y su Paco me debe 40 soles               | nobody              |
| le debo 50 soles a Nora más tarde             | Nora (as today)     |
| le debo 50 soles a Nora y a la vuelta comprar | Nora (as today)     |
| le debo 50 soles a Nora, más el pasaje        | as today            |
| le debo 50 soles a Nora y a la señora Carla   | nobody              |
| le debo 50 soles a Nora y a mamá              | nobody              |
| le debo 50 soles a Nora y a la tía Carla      | nobody              |
| le debo 50 soles a Nora y a su esposo         | nobody              |
| a Nora le debo 50 soles, el Lunes le pago     | Nora (as today)     |
| Ayer, Nora me debe 70 soles                   | Nora (as today)     |

Test: `bash scripts/pg.sh uv run pytest -q tests/test_capture_*.py`

## Step 4: «muy urgente» leaves no hanging word `[inline: more than 3 files]`

Files: `parse.py`, `read_follow.py`, `rules/es.toml`, `tests/test_parse.py`, `docs/spec-capture.md`.

- `[title] urgent_after = ["muy", "súper", "demasiado", "tan", "más", "lo", "bien", "es", "está"]`: an urgent word right
  after one of these is still read, and stays in the title (`_in_sentence`). «lo antes posible» is one listed urgent
  word, so it is not affected.
- `[repeat] intensifiers = ["muy", "súper", "tan", "demasiado"]`; `not_urgent` adds «no está». The `not_urgent` rule in
  `read_follow` allows one intensifier before the urgent word.

| Message                            | Urgent | Title        |
| ---------------------------------- | ------ | ------------ |
| pagar la luz que es muy urgente    | yes    | unchanged    |
| pagar la luz, es demasiado urgente | yes    | unchanged    |
| pagar la luz, es tan urgente       | yes    | unchanged    |
| pagar lo más urgente               | yes    | unchanged    |
| llamar a Ana, muy urgente          | yes    | unchanged    |
| pagar la luz, urgente              | yes    | pagar la luz |
| pagar la luz lo antes posible      | yes    | as today     |
| pagar la luz, no es muy urgente    | no     | unchanged    |
| pagar la luz, no es tan urgente    | no     | unchanged    |
| pagar la luz, no está urgente      | no     | unchanged    |
| pagar la luz, no es lo más urgente | no     | unchanged    |

Test: `bash scripts/pg.sh uv run pytest -q tests/test_parse.py tests/test_read_moments.py tests/test_read_meaning.py
tests/test_read_real_use.py`

## Step 5: More ways to say «vence», and «esta semana, no» `[inline: money and date rules, more than 3 files]`

Files: `rules/es.toml`, `read_dates.py`, `tests/test_parse.py`, `tests/test_read_money.py`, `docs/spec-capture.md`.

- `[date] due` and the `[money]` list `before_date` both add «vencen», «caduca», «caducan»: without the second, «Ana me
  debe 80 vencen el viernes» loses the amount and Ana. Not the past («vencieron»): the date would be a week ahead.
- After a comma, only «no» or «ya no» denies «esta semana», and only where the piece ends there (end or punctuation, not «?»).

| Message                                        | Read                         |
| ---------------------------------------------- | ---------------------------- |
| pagar las cuotas que vencen el viernes         | `due` Friday, title whole    |
| los recibos que caducan mañana                 | `due` tomorrow, title whole  |
| las facturas vencen el viernes                 | `due` Friday, as «vence»     |
| Ana me debe 80 vencen el viernes               | 80 owed by Ana, `due` Friday |
| llamar al banco, esta semana, no               | no date                      |
| llamar al banco esta semana, ya no             | no date                      |
| llamar al banco esta semana, que viene Ana     | `on` this week               |
| llamar al banco esta semana, no la próxima     | `on` this week               |
| llamar al banco esta semana, no puedo el lunes | keeps what is read today     |
| llamar al banco esta semana, no?               | `on` this week               |

Test: `bash scripts/pg.sh uv run pytest -q tests/test_parse.py tests/test_read_money.py tests/test_read_meaning.py
tests/test_read_real_use.py tests/test_capture_*.py`

## Step 6: The «que» after a request leaves with it `[worker]`

Files: `parse.py`, `tests/test_parse.py`, `docs/spec-capture.md`.

In `_hanging`: when a `date`, `repeat`, `pace` or `wait` part's words start with a request verb («recuérdame»,
«avísame» …) and «que» follows them, «que» leaves too. Not before any of `[title] explanations`, «que es» or «que
viene»: read the lists, do not repeat them. These words reach `_requests` as `gone`, so check there that a request
piece that leaves whole today still does.

A date with a time has two spans: «que» is looked for after the last one.

| Message                                                           | Title                           |
| ----------------------------------------------------------------- | ------------------------------- |
| el 30 tengo feria, recuérdame 3 días antes que debo comprar toldo | tengo feria, debo comprar toldo |
| recuérdame mañana que hay que sacar la basura                     | hay que sacar la basura         |
| recuérdame cada día que debo tomar agua                           | debo tomar agua                 |
| recuérdame cuando me paguen que debo pagar el gas                 | debo pagar el gas               |
| comprar pan, recuérdame el lunes que estoy en casa                | comprar pan                     |
| avísame el viernes que viene                                      | as today                        |
| avísame que debo llevar sillas                                    | unchanged                       |
| recuérdame mañana que es cumple de Ana                            | as today                        |
| recuérdame el lunes a las 8 que debo llevar sillas                | debo llevar sillas              |

The part keeps its own words, so removing it brings back the request and «que» together.

An existing expected title changes with this: «viajo, que Ana me debe …» is now «viajo, Ana me debe …».

Test: `bash scripts/pg.sh uv run pytest -q tests/test_parse.py tests/test_read_real_use.py tests/test_read_meaning.py
tests/test_capture_remove.py tests/test_examples_replay.py`

## Step 7: More ways to say «when I get paid» `[inline: a wrong wait silences a reminder]`

Files: `read_follow.py`, `parse.py`, `rules/es.toml`, `tests/test_parse.py`, `docs/spec-capture.md`.

- `[wait] pay` adds «cuando cobre», «apenas cobre», «en cuanto cobre», «apenas me paguen», «en cuanto me paguen»,
  «cuando me depositen», «cuando voy a cobrar», «cuando vaya a cobrar».
- `collect` becomes a list, ["cobrar", "cobre"], with one lookbehind per word (a lookbehind of two widths does not
  compile, and `_read` would then read nothing in any message).
- A pay phrase, old or new («paguen» and «depositen» too), is a wait only when what follows it is one of: the end,
  punctuation, an infinitive, the pay («mi sueldo»), a time (a date, weekday, «hoy», «mañana», «a» and one of
  `times_after_a`, an hour as «a las 5»), a word of `wait_also`, or «me», «te», «le», «les», «se», «nos» (never «la»,
  «lo», «los», «las», which open a thing). Anything else is something collected («el alquiler», «lo de Ana», «50
  soles», a name) or unknown: no wait, and the item reminds as usual. The lists go in `[wait]`.
- What follows is read from the message before the amount was blanked: `parse.py` passes it to `read_follow`.
- No wait either when the original text says «cuándo», when «preguntar», «averiguar», «saber» (with endings) or «sé»
  (with its accent, so «se olvide» does not count) comes right before «cuando», at most a short «en …» between, or
  after «que es» (D4).
- Every «no wait» is in the pattern or returns through `no_repeat`, never a `None` reading: that marks the text refused
  and drops a lone time.
- Changed behaviour, on purpose: «cuando me paguen el alquiler …» no longer waits. So does a conjugated verb with no pronoun
  before it («cuando cobre compro pan»): it reminds early rather than going silent. An existing case that stops
  waiting for another reason is a finding.

| Message                                               | Wait for pay      |
| ----------------------------------------------------- | ----------------- |
| pagar el gas cuando cobre                             | yes               |
| cuando cobre pagar el gas                             | yes               |
| cuando cobre mi sueldo pagar el gas                   | yes               |
| pagar el gas apenas me paguen                         | yes               |
| pagar el gas cuando me depositen                      | yes               |
| pagar el gas cuando voy a cobrar                      | yes               |
| comprar pan cuando cobre a fin de mes                 | yes               |
| avisarme cuando cobre a la señora Nora                | no                |
| preguntar en la oficina cuándo voy a cobrar           | no                |
| averiguar cuándo me depositen el bono                 | no                |
| no sé cuando voy a cobrar, llamar al contador         | no                |
| cuando cobre el alquiler pagar el gas                 | no                |
| cuando cobre la deuda de Ana ir al banco              | no                |
| avisar a Beto cuando me depositen la garantía         | no                |
| cuando cobre Ana pedirle los 50 soles                 | no                |
| pagar el gas el 30, que es cuando voy a cobrar        | no                |
| avisar el 5 de enero que es cuando me paguen          | no                |
| apenas me paguen el alquiler, pagar el gas            | no                |
| en cuanto me paguen los 50 soles, ir al banco         | no                |
| cuando cobre 50 soles de Beto pagar el gas            | no                |
| cuando cobre ana pedirle el recibo                    | no                |
| cuando cobre lo de Ana ir al banco                    | no                |
| que no se olvide pagar el gas cuando cobre            | yes               |
| confirmar la cita cuando me paguen                    | yes               |
| avisar a Beto a las 5 cuando me depositen la garantía | no, the time kept |
| cuando cobre le devuelvo a Ana                        | yes               |
| cuando me paguen me compro zapatos                    | yes               |
| cuando cobre compro pan                               | no                |

Test: `bash scripts/pg.sh uv run pytest -q tests/test_parse.py tests/test_read_moments.py tests/test_read_real_use.py
tests/test_read_meaning.py tests/test_capture_schedule.py tests/test_examples_replay.py`

## Step 8: A snoozed line says when it comes back `[inline: user-facing text, more than 3 files]`

Files: `channel.py`, `messages.py`, `layout.py`, `text/es.toml`, `tests/test_tap_snooze.py`, `tests/test_layout.py`,
`tests/test_messages.py`,
`docs/spec-delivery.md`.

- `Line` gets `again_at: datetime | None = None` and `again_year: int = 0` (the user's year now), filled by
  `messages.py` for a snoozed line from `follow_up.next_reminder_in` (after work hours and sleep, not `paused_until`),
  already in the user's zone. The default matters: `Line` is built by position elsewhere.
- Text `state_snoozed_until = "⏰ Pospuesto · aviso {day} {time}"`, `{day}` by `layout.day_text`. No «hoy» or «mañana»:
  an old message would go wrong at midnight. No next reminder: «⏰ Pospuesto», as today.
- The toast of a repeated tap stays «⏰ Pospuesto».
- `test_tap_snooze.py`: the expected text that ends with «⏰ Pospuesto» changes (named change).

| Snooze                            | Line                              |
| --------------------------------- | --------------------------------- |
| «1 hora», next reminder that day  | ⏰ Pospuesto · aviso {day} 18:00  |
| «Mañana»                          | ⏰ Pospuesto · aviso {day} {time} |
| to a day in another year          | the day with its year             |
| silent item (held money, no date) | ⏰ Pospuesto                      |
| grouped message                   | said on that item's line only     |

Test: `bash scripts/pg.sh uv run pytest -q tests/test_tap_snooze.py tests/test_layout.py tests/test_messages.py tests/test_delivery_*.py
tests/test_swipes.py tests/test_telegram_acceptance.py`

## Step 9: «cancelar» gives the keep-or-drop question back `[inline: guards on moving a date, more than 3 files]`

Files: `item_taps.py`, `answers.py`, `prompts.py`, `tests/test_answers_dates.py`, `docs/spec-telegram.md`.

- «Otra fecha» tapped on the bot's own keep-or-drop message (no `sent_message` row, `sent_id_of` is None) removes its
  buttons: the prompt gets a new subject beside `VIEW_SUBJECT`. `_question` of `item_taps.py` becomes public.
- `_cancel` of such a prompt sends the question («Mantener», «Otra fecha», «Dejar») again only if the item is open, its
  revision still equals `prompt.seen`, and neither `closed_since` nor `moved_on_since` holds since `prompt.created_at`.
  Without this the new message would let a date move the next occurrence. The `shortcut:` comment goes.

| Cancel of «Otra fecha» asked from       | After «cancelar»          |
| --------------------------------------- | ------------------------- |
| the keep-or-drop message                | said cancelled, and asked |
| the same, one-off item done meanwhile   | said cancelled only       |
| the same, repeating item done meanwhile | said cancelled only       |
| the same, skipped meanwhile             | said cancelled only       |
| the same, repeating item reminded again | said cancelled only       |
| the same, snoozed again meanwhile       | said cancelled only       |
| a reminder, also one whose line asks    | the reminder redrawn      |
| the item view                           | said cancelled only       |
| the same cancel message twice           | the same answer           |

Test: `bash scripts/pg.sh uv run pytest -q tests/test_answers*.py tests/test_tap_snooze.py tests/test_view_answers.py`

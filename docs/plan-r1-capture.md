# Plan: R1 phase 7, capture

Phase 7 of `docs/plan-r1.md`. Spec: `docs/spec-capture.md`. Branch: `feat/r1-capture`, from `main`.

Covers P1-P25 and the messages about existing things (spec section 6). No reply wording, no buttons, no Telegram (phase
8): this phase is the Spanish rules, the operations that apply them, and the parts a reply can remove or confirm.

## Rules for every step

- Claude only: nothing goes to `mk-exec`. Commit trailer: `Route: inline:worker unavailable`.
- Test first. Data is invented (Ana, Beto, Rosa, mamá); no secrets or personal data in any file (the repository is
  public).
- Logs and error messages carry ids and codes only: never message text, titles, names or amounts.
- No `now()`, `current_date` or `current_timestamp` in SQL; only `brain/clock.py` reads the time. The parser is given
  the instant and the zone.
- A step runs its own tests only. The whole suite runs once, at the finish. CI is near its time limit, so parser tests
  use no database.
- Every operation is a pair: `name(conn, user_id, ...)` opens `as_user` and calls `name_in(conn, user_id, ...)`. Each
  new `_in` operation is added to `INSIDE` of `tests/test_operations.py`, with a naive instant case there.
- No new role. `ticker` and `sender` get no grant on the new table.
- Anything holding words, names or amounts (`Known`, `Reading`, a part, the results) has `repr=False` on those fields.
  `capture` is added to the logging test and the unstorable-text test.
- Text is NFC before anything: it is what is stored as `source_text` and what spans point into.
- Regular expressions have no nested repeats; a message of 10,000 characters is read in under a second.

## Modules

| Module                   | Holds                                                                                              |
| ------------------------ | -------------------------------------------------------------------------------------------------- |
| `brain/rules/es.toml`    | every Spanish word the rules look for, the day ranges, the city names                              |
| `brain/words.py`         | pure: loads the file, folds text keeping its length, masks quotes and addresses, spans             |
| `brain/read_dates.py`    | pure: days, ranges, role words, offsets, clock times                                               |
| `brain/read_follow.py`   | pure: repeats, pace, on ignore, urgent, turns, wait, moment                                        |
| `brain/read_money.py`    | pure: amounts, currency, direction                                                                 |
| `brain/read_links.py`    | pure: people and their role, project, category, lock                                               |
| `brain/read_about.py`    | pure: messages about what exists (spec section 6)                                                  |
| `brain/parse.py`         | pure: `Known` (what the parser may know of the user), `Reading`, the order of the rules, the title |
| `brain/capture_store.py` | the `capture_part` table, and reading `Known` from the database                                    |
| `brain/capture.py`       | the operations: `capture`, `remove_part`, `confirm_part`                                           |

The `read_*` modules import `words` only. They call no operation and read no database.

## Decisions made in this plan

What the spec leaves open. Change any of them here before `/next`.

| Choice                                       | Value                                                                                                                                                                                                                                                                                                                                                           |
| -------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `dateparser`                                 | **not added** (spec section 7 names it). Every phrase of section 3 is a closed list, and in the spike the library was never needed by a case that passed (`spikes/dates/`). Step 1 edits the spec. To keep it, say so here                                                                                                                                      |
| No amount                                    | no money record, whatever the verb: «debo llamar al médico» is a to-do                                                                                                                                                                                                                                                                                          |
| Which numbers are amounts                    | one with a currency; or a bare one after «debo», «pagarle» or «me debe» when followed by the end, punctuation, «a» or «de» and a person, or a date; or after «guardé» or «guardar» when followed by «de» and a person. A person may be an unknown capitalised name. Never before another noun. The payment phrases of step 16 read their own bare number        |
| «pagar» without «le»                         | `owe`, when the amount has its currency (`spec-telegram.md` section 4)                                                                                                                                                                                                                                                                                          |
| A person with no role words («llamar a Ana») | not linked; the name stays in the title, and the item's view still finds it                                                                                                                                                                                                                                                                                     |
| Category                                     | the category whose word comes first in the text; a word matches whole, with or without a plural «s» or «es»                                                                                                                                                                                                                                                     |
| Decimals                                     | a `.` or `,` followed by three digits separates thousands; by one or two, decimals                                                                                                                                                                                                                                                                              |
| Money at capture                             | the direction and currency are saved with the item; the amount is only offered, and recorded on a tap                                                                                                                                                                                                                                                           |
| Money on a repeating item                    | the record, with no `amount` part (the ledger takes no `principal` there): the sum stays in the title                                                                                                                                                                                                                                                           |
| A currency and no verb                       | no money record; one `direction` part is offered, and the `amount` part waits for it                                                                                                                                                                                                                                                                            |
| A second `held` item                         | never created: the deposit is offered on the open one                                                                                                                                                                                                                                                                                                           |
| A part that an operation refuses             | it is rolled back alone (a savepoint), its words stay in the title, the item is kept                                                                                                                                                                                                                                                                            |
| Parts                                        | saved in a new table, `capture_part`, so a tap carries one id and works after a restart. Amounts are stored as text, days and instants as ISO text. **Needs your yes** (`spec-telegram.md`: ask before storing more from a message). If no: re-read `source_text` at `created_at`, the tap carrying kind and ordinal, and steps 10, 13, 14 and 15 are rewritten |
| Removing a part                              | undone only if the value is still the one the part set, else nothing changes and the reply is told. The title is rebuilt only if it is still the built one                                                                                                                                                                                                      |
| The pay item («cuando me paguen»)            | the one open repeating item whose title or `also_called` has a pay word («sueldo»). None or several: the reply offers to make one or to pick                                                                                                                                                                                                                    |
| City to zone                                 | only the names listed in `rules/es.toml`: «reunión» is not `Indian/Reunion`. Unknown: an item                                                                                                                                                                                                                                                                   |
| A day off today                              | applied at once, removable. A range, a week, a zone and a trip are offered                                                                                                                                                                                                                                                                                      |
| Dates far away                               | a year outside 2000-2100, or a count of more than 1000, is not read: the words stay in the title                                                                                                                                                                                                                                                                |
| «a las N», no period word                    | the earlier of N and N+12, after now, when the user is awake; with a day given, on that day. The part also keeps the other one, the next such time after now, and a tap swaps them                                                                                                                                                                              |
| The same role twice                          | the first date takes it, the rest stay in the title                                                                                                                                                                                                                                                                                                             |
| Messages about what exists                   | only when the phrase, with its person, amount or date, is the whole message, except `trip`. Otherwise it is an item                                                                                                                                                                                                                                             |
| A payment that matches nothing               | with a known person and no open item, or an unknown person: an item with the whole line (phase 8 words the offer of `spec-ledger.md` section 5)                                                                                                                                                                                                                 |
| Known names                                  | masked before the dates («llamar a Julio»), except a name that is also a month where the words make it one: after a day number and «de», after a range word, or after «en»                                                                                                                                                                                      |
| A bare month                                 | read only after «en», «de» or «para»                                                                                                                                                                                                                                                                                                                            |

## What a reply gets

`capture` returns one of:

| Result     | Fields                                                                                |
| ---------- | ------------------------------------------------------------------------------------- |
| `Captured` | `item_id`, `new`, `parts`, `understood` (false when the rules raised or read nothing) |
| `Proposed` | `parts`, with no new item: offered, or an applied `day_off`                           |
| `Answer`   | `kind` (`balance`, `totals`, `no_one`, `which_one`), `person_id`, `rows`              |

A part is `id`, `kind`, `value`, `status` (`applied`, `offered`, `removed`, `confirmed`). Kinds: `date`, `repeat`,
`pace`, `on_ignore`, `urgent`, `turn`, `wait`, `moment`, `money`, `amount`, `direction`, `person`, `new_person`,
`project`, `category`, `lock`, `payment`, `deposit`, `pay_item`, `day_off`, `week`, `timezone`, `trip`.

## Acceptance, in full

Fixed clock: Tuesday 2026-12-22 12:00, `America/Lima`, preset week and categories. Known: people Ana, Beto, Rosa and
mamá; the project «remodelación»; a monthly item «Cobrar sueldo». The spec's rows do not list categories; this table
does, and it is every part.

| #   | Parts besides the category                                                          | Category |
| --- | ----------------------------------------------------------------------------------- | -------- |
| P1  | `on` 25-31 January 2027; `office`                                                   | salud    |
| P2  | `due` 31 December; `free`                                                           | dinero   |
| P3  | money `owe` USD; amount 900 offered; `start` 5, `due` 7 January; Ana `counterparty` | none     |
| P4  | wait on the pay item; money `owe` USD; amount 150 offered; Rosa `counterparty`      | none     |
| P5  | `start` 26, `on` 31 December; Ana `from`; trip offered                              | none     |
| P6  | money `held` PEN; amount 2000 offered; mamá `counterparty`                          | familia  |
| P7  | `on` 1-7 January; Ana `with`                                                        | salud    |
| P8  | repeat 15 days; Ana `for`                                                           | compras  |
| P9  | Beto `for`; project                                                                 | casa     |
| P10 | money `advance` PEN; amount 4000 offered; Beto `counterparty`; project              | casa     |
| P11 | pace 1 hour; `never`                                                                | casa     |
| P12 | money `owed` PEN; amount 80 offered; Rosa `counterparty`; `due` 31 December         | none     |
| P13 | repeat 1 day; `work`                                                                | trabajo  |
| P14 | done repeat 2 to 3 days; mamá `for`                                                 | familia  |
| P15 | turns of 7 days from Monday 21 December; Ana `with`                                 | none     |
| P16 | `urgent`, no date                                                                   | compras  |
| P17 | Beto `from`                                                                         | none     |
| P18 | no date; title keeps the quoted words                                               | dinero   |
| P19 | locked; `on` 25 December                                                            | salud    |
| P23 | no date                                                                             | none     |
| P24 | `at` today 20:00                                                                    | none     |

P20, P21, P22 and P25 are as in the spec.

## Step 1: Spec, words file and the reading basics `[inline: worker unavailable]`

Files: `docs/spec-capture.md`, `src/brain/rules/es.toml`, `src/brain/words.py`, `tests/test_words.py`.

Spec section 5: an amount is needed for a money record, which bare numbers are amounts, and «pagar» (as in «Decisions»). Spec section 7: drop `dateparser`, name `rules/es.toml`. `words`: `fold(text)` lowers and drops accents, keeps «ñ», and
returns a string of the same length as its NFC input; `mask(text)` blanks quoted text («», "", “”) and web addresses,
keeping the length; `load()` reads the file on every call.

Cases: `fold` of accented, «ñ», upper case and an emoji keeps length; NFD input gives the same result as NFC; `mask`
blanks «plan 5 de mayo» in quotes and `https://x.example/5`; an unclosed quote masks nothing; the file loads from the
installed package.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_words.py`

## Step 2: Days and ranges `[inline: worker unavailable]`

Files: `src/brain/read_dates.py`, `src/brain/rules/es.toml`, `tests/test_read_days.py`.

Every row of spec section 3's first table, each returning first day, last day and span. A day with no year, month or
week is the next one, today included; a weekday alone is the next one after today.

Cases, from 2026-12-22: «hoy» 22; «mañana» 23; «pasado mañana» 24; «en 3 días» 25; «en dos semanas» 5 January; «el
viernes» 25; «el martes» 29; «el 22» today; «el 15» 15 January; «15 de marzo» 2027-03-15; «a principios de enero» 1-7;
«mediados de marzo» 12-18; «fines de enero» 25-31; «finales de febrero» 25-28; «fin de mes» and «fin de año» 31
December; «en febrero» the whole month; «en la mañana», «de la mañana», «por la mañana» nothing; «el 31» in April 2027
is 31 May; «en 9999999 días», «31 de diciembre de 9999», «30 de febrero» nothing and no error; «el viernes 15 de enero» and «el lunes 4 de enero» are one day, the number's; «del 3 al 7 de enero» is one range; «del 20 al 26» ends on the first 26th on or after its start; «todos los meses» and «los lunes» are no date; «el próximo viernes» 25; a month alone is read only after «en», «de», «para».

Test: `bash scripts/pg.sh uv run pytest -q tests/test_read_days.py`

## Step 3: Date roles and offsets `[inline: worker unavailable]`

Files: `src/brain/read_dates.py`, `src/brain/rules/es.toml`, `tests/test_read_roles.py`.

`dates(masked, today)` returns `{role: (first, last)}` with spans that include the role words («antes del»,
«recuérdame»).

Cases: «antes de», «a más tardar», «hasta», «vence» give `due`; «desde», «a partir de» give `start`; anything else
`on`; «el 31 viajo, recuérdame 5 días antes» gives `start` 26, `on` 31; two dates with no role words: the earliest is
`on`, the other's words are left; «antes del 7 de enero, recuérdame desde el 5» gives `due` 7, `start` 5 January; the
same role twice keeps the first; «N días antes» with no date reads nothing; «3 días antes del 20 de enero» gives `on` 20, `start` 17 (the offset wins over «antes del»).

Test: `bash scripts/pg.sh uv run pytest -q tests/test_read_roles.py`

## Step 4: Clock times `[inline: worker unavailable]`

Files: `src/brain/read_dates.py`, `src/brain/rules/es.toml`, `tests/test_read_times.py`.

`dates` takes the zone, `now` and an `asleep(instant)` function; a clock time turns its role into an instant.

Cases, at 12:00: «a las 8» today 20:00; «a las 2» today 14:00; «6 pm» today 18:00; «8 de la mañana» tomorrow 08:00;
«al mediodía» tomorrow 12:00; «el viernes a las 9» Friday 09:00; «a las 7» with sleep until 09:00 today 19:00; «a las
23» today 23:00 (said, so kept in sleep); «a las 25» nothing; «a las 8 soles» is not a time; «a las 8:30», «a las 8 y media», «a la 1» keep their minutes; a time not wholly understood is not read at all. A time with no period word also returns the other instant, the next such time after now: for «a las 8» at 12:00, tomorrow 08:00.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_read_times.py`

## Step 5: Repeats, pace and what ignoring does `[inline: worker unavailable]`

Files: `src/brain/read_follow.py`, `src/brain/rules/es.toml`, `tests/test_read_repeats.py`.

Cases: «cada 15 días» date repeat 15 days; «todos los días» 1 day; «cada lunes» 1 week with `on` next Monday; «cada mes» and «todos los meses» 1 month; «los lunes» 1 week; «cada 2 o 3 días» done repeat 2 to 3; «al menos cada 3 días» done repeat 3; «cada hora» and «a diario
cada hora» pace 1 hour and no repeat; «insísteme» escalate; «hasta que lo haga» never; «lo antes posible», «cuanto
antes», «urgente» urgent; «cada 5000 días» and «cada 0 días» nothing.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_read_repeats.py`

## Step 6: Moments, turns, waiting and trips `[inline: worker unavailable]`

Files: `src/brain/read_follow.py`, `src/brain/rules/es.toml`, `tests/test_read_moments.py`.

Moment order: the free words, then «llamar a» with a business word (`office`), then a word of the category «trabajo».

Cases: «en mi rato libre», «en las noches», «los fines de semana» free; «llamar a la clínica» and «llamar al banco»
office; «llamar a Ana» none; «revisar los objetivos» work, given that category's words; free words with a work word
give free; «esta semana me toca el arenero, la próxima a Ana» turns of 7 days from Monday, the name's span; «cuando me
paguen», «después de cobrar» wait for pay; «viajo el 31» offers `trip` and keeps its words for the date.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_read_moments.py`

## Step 7: Money `[inline: worker unavailable]`

Files: `src/brain/read_money.py`, `src/brain/rules/es.toml`, `tests/test_read_money.py`.

Amounts are read before dates, and their spans are masked for the date rules.

Cases: «900 dólares», «S/ 80», «$20», «2 mil soles», «1,400 dólares», «3 mil» after a money verb, «50,50 soles»; no
currency gives the default; «debo», «pagarle» with an amount `owe`; «me debe» with an amount `owed`; «me debe devolver» no money; «guardar», «tengo …
de mamá» `held`; «adelanté» `advance`; «enviar 150 dólares» `owe`, «mandar recordatorio» none; «pagar 80 soles de luz» `owe`; «80 soles de luz» an amount with no direction; «2 mil 500 soles», «S/. 80», «mil soles», «1.400,50 soles»; no money at all, and the words kept, for «debo llamar al médico», «debo terminar el informe», «Ana me debe llamar», «guardar los papeles de mamá», «tengo que comprar el regalo de mamá», «adelanté la reunión con Beto», «enviar 2 correos a Ana», «mandar 3 fotos a mamá», «debo 3 informes a Beto», «guardar 3 cajas de mamá»; «guardé 500 de mamá» is `held` 500 in the default currency, «debo 500 a Carla» `owe` 500; «el 15», «cada 15 días» and «a las 8» are not amounts; a sum above the ledger's limit is
not read.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_read_money.py`

## Step 8: People, project, category and lock `[inline: worker unavailable]`

Files: `src/brain/read_links.py`, `src/brain/rules/es.toml`, `tests/test_read_links.py`.

Names and `also_called` match whole words, folded with `lists.normalise`, the longest first. The role comes from the
words before or after the name (spec section 5; money gives `counterparty`).

Cases: each role of the spec; two people with one word give a choice of both, no link; an unknown capitalised name after
«a», «con», «para» or before «me debe» is offered as `new_person`; «llamar a Ana» no link; a project only when known;
the category that comes first in the text; «🔒 …» and «privado …» locked; «privado» in the middle is not.

A known name that is also a month or a day («Julio», «Abril»): «llamar a Julio» and «escribir a Abril» give no date. With Julio known: «pagar el 15 de julio» is 15 July, «a fines de julio» 25-31 July, «llamar a Julio el 15 de julio» 15 July with the name kept in the title.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_read_links.py`

## Step 9: The whole reading and the title `[inline: worker unavailable]`

Files: `src/brain/parse.py`, `tests/test_parse.py`.

`read(message, now, zone, known, asleep)` masks known names (as in «Decisions»), then runs amounts, dates, follow words and links, and returns the parts with their
spans and the title: the message without those spans, tidied of loose commas and spaces. `title(message, parts)` is the
same function, used again when a part is removed. An empty title gives the whole line.

Cases: every row of «Acceptance, in full» except P20-P22 and P25, with an exact set of parts and the expected title;
P23; a message that is only «mañana» keeps the line as title; 10,000 characters of «cada a las el » under a second.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_parse.py`

## Step 10: The parts table `[inline: worker unavailable]`

Files: `src/brain/migrations/0014_capture.sql`, `src/brain/capture_store.py`, `tests/test_capture_store.py`,
`tests/seed.py`.

`capture_part(id, user_id, source_key, item_id, ordinal, kind, value jsonb, spans jsonb, status, created_at)`, unique
on `(user_id, source_key, ordinal)`, composite key to `item`, forced RLS. `app` can read, insert, and update `status`
and `item_id`. `capture_store` adds, reads and locks parts, and reads `Known`.

Cases: the isolation and catalog tests cover the table; `app` cannot delete or change `value`; `Known` holds only the
user's live people and projects, their categories, the pay item and the open `held` items; an archived person is left
out.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_capture_store.py tests/test_isolation.py tests/test_migrate.py tests/test_item_states_schema.py`

## Step 11: Capture creates the item `[inline: worker unavailable]`

Files: `src/brain/capture.py`, `tests/test_capture_create.py`, `tests/test_operations.py`.

`capture(conn, user_id, at, message, channel, message_id, position=0)`. In one transaction: take an advisory lock on the user and `source_key`; if an `item` or a `capture_part` has that key, return that result; read `Known`; parse; `create_in` with the dates, people, category, project, `urgent` and lock;
then repeat, pace, on ignore, turns and moment, each in its own savepoint. Parts are added only when `Created.new` is
true. A rule that raises logs the item id and the error's type, and makes an item with the whole line.

Cases: two connections with the same message make one item (and, from step 12, one proposal); P1, P7, P8, P11, P13-P19, P23, P24 read back from the database; P20; P22; a turn that `set_turn` refuses leaves
the item, with its words in the title; a message over `MAX_TEXT` is refused and nothing is stored.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_capture_create.py tests/test_operations.py`

## Step 12: Money and waiting `[inline: worker unavailable]`

Files: `src/brain/capture.py`, `tests/test_capture_money.py`.

After the create, only when there is an amount: `set_money_in` with direction and currency, then the amount as an offered part (none on a repeating item). `held` for a person
with an open `held` item of that currency creates no item: it returns `Proposed` with a `deposit`. The wait takes
`lock_waits` at the start of the transaction, then `set_wait_in` on the pay item; with none or several, a `pay_item`
part is offered.

Cases: «guardé 500 de mamá» with an open `held` item offers a deposit; «debo 120 soles de internet cada mes» has the record and no `amount`; a refused record (two counterparties) offers no `amount`; a second deposit; P3, P4, P6, P10, P12 read back, with no ledger entry; P21 and no new item; P4 with no pay item and with two
offers `pay_item`; no money verb offers `direction` and writes no money record.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_capture_money.py`

## Step 13: Remove a part `[inline: worker unavailable]`

Files: `src/brain/capture.py`, `tests/test_capture_remove.py`, `tests/test_operations.py`.

`remove_part(conn, user_id, part_id, at)` first locks every part with the same `source_key`, in `ordinal` order, then the item. It checks that the value is still the one it set, undoes it with the module's own operation, marks it `removed` and rebuilds the title from `source_text` and the parts left, only if the title is still the built one.

`set_repeat_in(None)` keeps the dates the repeat made, and `set_date_in` refuses the repeating date. So the `repeat` part's value records the dates it made: the `repeat` part is unchanged while the item's rule (every, unit, up to, from) is the one it set. Removing it ends the repeat; the dates are deleted and the `date` part's value set back only if they are still the ones it made, else they stay. Removing the date that repeats removes both parts; another role is removed alone. A `date` part with two instants is unchanged when the item has either one. Removing `money` removes its `amount` part.

Cases: each applied kind removed, with the value back to its default and its words back in the title; a second tap
changes nothing; an edited title stays; a date, amount record or category changed since by hand is left as it is; P8, P14, «cada lunes» and «cada 2 o 3 días desde el 5», removing each part; P8 done once, then the repeat removed: the repeat ends and the date stays; «pagar 100 soles antes del 7 cada mes, recuérdame desde el 5»: removing `start` keeps the repeat; a swapped time then removed; removing `money` with a ledger entry is refused and the part stays; removing the
`with` person of a turn removes the turn too; another user's part id is `NotFound`.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_capture_remove.py tests/test_operations.py`

## Step 14: Confirm money `[inline: worker unavailable]`

Files: `src/brain/capture.py`, `tests/test_capture_confirm.py`, `tests/test_operations.py`.

`confirm_part(conn, user_id, part_id, at, choice=None)` takes the same locks in the same order as `remove_part`, applies the part and marks it `confirmed`. This step: `amount`, `direction`, `deposit`, `payment`. `amount`, `deposit` and `payment` call `record_in` with the request key `capture:<part id>`. `amount` passes no currency, so a currency changed since is used; a `choice` of currency sets it first. `amount` needs a money record: it is refused until `direction` is confirmed, which takes a choice and calls `set_money_in`. `payment` and `deposit` pass the currency that was shown, so a record whose currency changed refuses the tap and the part stays offered.

Cases: each of the four kinds; «50,50 soles» records exactly 50.50; «Cambiar moneda» then confirm; a second tap writes one entry; two connections confirming one `payment` with different items write one entry; `remove_part` of `money` against `confirm_part` of `amount` at once ends without error and leaves no entry without a record; an amount above the balance is refused and the part stays offered; a part of an item that was dropped is refused; another user's part id is `NotFound`.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_capture_confirm.py tests/test_operations.py`

## Step 15: Confirm people, the pay item and the other time `[inline: worker unavailable]`

Files: `src/brain/capture.py`, `tests/test_capture_confirm_links.py`, `tests/test_operations.py`.

`person` takes which of the two. `new_person` takes an advisory lock on the user, matches again, archived people included, and links the one found (an archived one is restored) before adding one; with two or more matches nothing is added and the choice is asked. `pay_item` takes a day of the month or an item id. An applied `date` with another instant is swapped: the item gets whichever of the two it does not have, and the part stays `applied`, so a second tap swaps back; an item with neither is left alone. On a repeating item the swap ends the repeat, sets the date and sets the same repeat again, in one savepoint.

Cases: each kind; a second tap makes one person and one item; two connections confirming two «Carla» offers make one person; swap twice; swap on a daily item; swap then remove.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_capture_confirm_links.py tests/test_operations.py`

## Step 16: Questions and payments `[inline: worker unavailable]`

Files: `src/brain/read_about.py`, `src/brain/capture.py`, `src/brain/rules/es.toml`, `tests/test_capture_about.py`.

The questions and the payments of spec section 6, checked by `capture` before the parts are read, and matching only a whole message. A payment is one part: its value holds the open items, and the tap's `choice` names one, so one message records once. A payment with no currency said searches every currency and shows the item's. Its type is decided when confirmed: `occurrence_payment` on a repeating item, else `repayment`. A question about a known person with no open item answers `balance` with empty `rows`.

Cases: «¿cuánto le guardo a mamá?», «¿cuánto me debe Rosa?», «¿cuánto debo?» answer and store nothing; a known person with nothing open has empty rows; two people with the name give `which_one`; an unknown name
gives `no_one`; «le pagué 200 a Ana» offers one `payment` on the open `owe` item, one offer with two choices for two items, an item for none; a USD debt is found with no currency said; a repeating bill records an `occurrence_payment`; «preguntar a Beto cuánto me debe» and «devolví el libro a Ana» are items; «devolví 100 a mamá» on `held`; «me pagó 50 Rosa» on `owed`; the same update twice gives the same parts;
«pagarle 900 dólares a Ana» is still a new item.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_capture_about.py`

## Step 17: Days off, week, zone and trip `[inline: worker unavailable]`

Files: `src/brain/read_about.py`, `src/brain/capture.py`, `src/brain/rules/es.toml`, `tests/test_capture_schedule.py`.

Spec section 6, the other rows. `confirm_part` handles `day_off` (a range), `week`, `timezone` and `trip` (which takes the return day); `remove_part` removes an applied day off. The `day_change` id is in the part's value when it is saved; a day off that already existed offers no removal. These phrases too match only a whole message, except `trip`, which step 6 reads anywhere.

Cases: «hoy no trabajo» adds one day off, removable; «vacaciones del 3 al 7» offered, then added for 3-7 January;
«ahora trabajo de 8 a 5» offers 08:00-17:00 on the present work days; P25 and its confirm; «estoy en la oficina», «estoy en reunión», «cuando estoy en Madrid llamar a Rosa», «comprar pasajes para las vacaciones del 3 al 7» and «avisar a Ana que hoy no trabajo» are items, with no day off; «viajo el 31» is an item with `trip` offered, and the confirm adds the trip; P5.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_capture_schedule.py`

## Step 18: Acceptance and notes for later phases `[inline: worker unavailable]`

Files: `tests/test_capture_acceptance.py`, `docs/plan-r1.md`.

One test per P row, through `capture` against the database, each checking every part and nothing else. In `plan-r1.md`
drop `dateparser` from «Engineering choices», and record for phase 8: it words `Captured`, `Proposed` and `Answer`; a tap carries a part id; what the rules do not read,
as found in this phase.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_capture_acceptance.py`

## Step 19: Review fixes in the Spanish rules `[inline: worker unavailable]`

The finish's full review ran on `2addfd6` (code reviewer and security auditor, Opus high). Steps 19 and 20 are its
one fix round. After them the finish runs **no new review**: only one Opus medium re-review of the fix diff
(`2addfd6..HEAD`), given these two steps as the findings, then the full suite, push and PR with `Review: full`.

Files: `src/brain/read_*.py`, `src/brain/words.py`, `src/brain/rules/es.toml`, their tests.

Write each example as a failing test first: the reviewer traced them by hand and ran none. Test clock: Tuesday
2026-12-22 12:00 Lima. The rule for all: when the words around a match change its meaning, leave them in the title.

1. High. «debo cobrarle 200 soles a Beto», «tengo que cobrar 200 soles de Beto», «debo retirar 500 soles del banco»:
   «debo» or «tengo» before an infinitive gives no direction. A listed verb (`pagarle`) still counts; else offer
   `direction`.
2. High. `read_dates.py`: «el 15/03», «el 15-03», «el 05/03/2027», «el 1° de mayo», «al 20%» must not be read as a day
   of the month. Reading d/m is optional.
3. High. «el viernes de la próxima semana», «el 28 del próximo mes», «el viernes pasado», «el 15 de marzo 2028», «del
   lunes al viernes»: not read (a «spoils» list for days, like the one of `_times`).
4. High. With a repeat or a pace, «hasta …» is not a `due`: «tomar la pastilla todos los días hasta el 31 de enero»,
   «cada 8 horas hasta el 31 de enero».
5. Medium. «reunión de 3 a 5 pm», «taller de las 3 a las 5», «invitar a las 3 hermanas de Beto»: no time.
6. Medium. «cada día 5», «todos los días 15», «los días 15 de cada mes», «cada lunes y jueves»: no repeat.
7. Medium. `words.amount_pattern`: «1 200 soles», «10 500 soles», «1'200 soles» are whole amounts; «2 soles 50» is read
   whole as cents or not at all.
8. Medium. «ya pagué los 200 soles que debo a Ana», «Ana ya no me debe 50 soles»: no money record.
9. Medium. «recordarle a Rosa que me debe 50 soles»: Rosa is also `counterparty`.
10. Medium. «debo 100 soles a Ana María», Ana known and Ana María not: don't link Ana; offer the new person.
11. Medium. «comprar pan, no es urgente» (also «no», «nada», «sin ser»): not urgent.
12. Optional. «comprar tela rosa por 20 soles»: a name with no role words and no capital is not a counterparty.
13. Security, Low. `read_about.py`: `"vacaciones x" + " " * 9986 + "x"` takes 0.8 s. Strip the trailing marks before
    matching, or end `{days}` in another character.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_read_*.py tests/test_parse.py tests/test_words.py tests/test_capture_*.py`

## Step 20: Review fixes in the operations `[inline: worker unavailable]`

Files: `src/brain/capture.py`, `src/brain/capture_store.py`, `src/brain/migrations/0014_capture.sql`, their tests.

1. High. `capture.py` `_deposit`: with a `held` item open, «guardé 500 soles de mamá, devolverlos el viernes» and
   «guardar 200 soles para el regalo de mamá» keep only the deposit, and the line is lost. Take that path only when the
   reading has nothing beyond money, amount, that counterparty and category; otherwise make the item with no money
   record and offer the deposit.
2. Medium. `_swap_time` on «cada 2 o 3 días desde el 5 a las 8»: setting the repeat again rebuilds `start` from `due`,
   so the tap does nothing. Swap both ends.
3. Medium. «esta semana me toca cocinar con Beto, la próxima a Ana»: removing Beto ends Ana's turns. Keep the turn's
   person in the part (`Found.name`) and undo the turn only for that person.
4. Security, Medium. A name over 200 characters («cuánto me debe QQQ…», «le pagué 5 a QQQ…») raises from `match_in`
   and the message is lost. Treat it as no match.
5. Security, Low. A `payment` or `deposit` tap records even if the record's direction changed since. Keep the direction
   in the part and refuse.
6. Optional. «Cambiar moneda» on an `advance` wipes `agreed_total`: pass the current one. An old `direction` tap
   overwrites a record made by hand since: refuse if one exists.
7. Security, Low. No limit on parts («para Ana » repeated makes 1,111): keep one per kind, person or name and role.
8. Security, Low. `0014`: grant `UPDATE (status)` only (the migration is not merged yet).
9. Security, Low. `_confirm_trip` with a bad day quotes it in the error: raise a fixed text `from None`.

Not fixed, on purpose: an `amount` tap with no choice uses the record's present currency (step 14's decision);
an amount already entered by hand can be recorded again by the old button; «12 de la noche» stays 00:00; the missing
annotations in `words`, `parse`, `read_*` and `capture_store`. For phase 8: a blank message raises `ValueError`.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_capture_*.py`

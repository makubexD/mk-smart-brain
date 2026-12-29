# Plan: R1 capture fixes after the first real use

2026-12-29: the installed bot read some real messages wrong. Spec section 8 says a misread message becomes a new case.
Branch: `feat/r1-capture-fixes-3`. Claude only; trailer `Route: inline:worker unavailable`. Test first; invented data
only (the repository is public). Test clock: Tuesday 2026-12-22 12:00 Lima. Every new word or phrase goes in
`rules/es.toml`, `data/categories.es.toml` or `text/es.toml`, none in Python.

New cases go in `tests/test_read_real_use.py` (step 1 creates it). Every step runs:
`bash scripts/pg.sh uv run pytest -q tests/test_read_*.py tests/test_parse.py tests/test_capture_*.py`, then
`bash scripts/check.sh`. No existing expected title or part should change; one that does is a finding, not an edit.

## Decisions for the owner

Change a row before `/next`; the steps follow this table.

| #   | Question                                                              | Proposed                                                                                       |
| --- | --------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------- |
| D1  | What days does «esta semana» mean?                                    | today to Sunday; the words stay in the title                                                   |
| D2  | An amount inside a sentence («los 900 dólares que…»)                  | stays in the title; it is still offered to record                                              |
| D3  | «/dinero» lists an amount not yet confirmed as «Sin monto»            | a new line «Sin confirmar: Pagar a Ana (900 dólares)»                                          |
| D4  | «debo» alone puts a message in «dinero», «análisis» in «salud»        | drop «debo»; «análisis» becomes «análisis de sangre»                                           |
| D5  | «pendientes de mi empresa … facturas» lands in «dinero»               | add «empresa» to «trabajo» (such items also remind at work hours unless the message says when) |
| D6  | A pet written with a capital is still offered as a person             | leave it: the offer is ignored with no effect                                                  |
| D7  | Money kept for «mi tía» with no person saved: a second deposit        | a second item, until the person is saved                                                       |
| D8  | «/guardado» says «sin monto» for an unconfirmed amount too            | leave it for now; D3 covers «/dinero» only                                                     |
| D9  | A title that keeps its sum shows it twice on the «Sin confirmar» line | accept                                                                                         |

D4 and D5 reach only a **new** user: the categories are copied when the user is created. The wipe below does that.

**Finish:** review by **Review tiers** in `skills/next/SKILL.md`, then the full suite in the background, roadmap and
memory, push and PR.

## Step 1: A title keeps the words a sentence needs `[inline: worker unavailable]`

Files: `src/brain/parse.py`, `src/brain/capture.py`, `src/brain/rules/es.toml`, `tests/test_read_real_use.py`,
`tests/test_capture_money.py`, `docs/spec-capture.md` (section 2).

A part is still read and offered, but takes no words from the title when: an amount comes after «los» or «las», or
before «que», «desde» or «de mi»; a date comes before «que es»; a `free` moment comes before «que». The lists are a new
`[title]` table. «para antes» and «para antes de» join `date.due`.

| Message                                             | Title                 | Parts that still apply |
| --------------------------------------------------- | --------------------- | ---------------------- |
| «devolver los 900 dólares que le debo a Ana»        | the whole message     | amount 900 USD         |
| «enviar dinero a Rosa, 150 dólares desde mi cuenta» | the whole message     | amount 150 USD         |
| «tengo 2 mil soles de mi tía»                       | the whole message     | amount 2000 PEN        |
| «pagarle 900 dólares a Ana»                         | «pagarle a Ana»       | amount 900 USD         |
| «terminar el resumen para antes del viernes»        | «terminar el resumen» | due 12-25              |
| «avisar desde el 5 de enero que es cuando cobro»    | the whole message     | start 01-05, no wait   |
| «ordenar papeles en las noches que pueda»           | the whole message     | moment free            |
| «ordenar papeles, en las noches»                    | «ordenar papeles»     | moment free            |

Kept words are still hidden from the readers that run after: a kept date stays out of the name reader, so «avisar
para Enero que es cuando cobro» offers no person «Enero». A date with a clock time is checked after the time.

A message that only adds to kept money stays one: `_says_only_the_deposit` ignores the amount's words even when the
title keeps them. Test: with money already held for mamá, «guardé 500 soles de mi mamá» proposes a deposit and makes
no item.

## Step 2: «cada 2 días o 3» keeps its slack `[inline: worker unavailable]`

Files: `src/brain/read_follow.py`, `tests/test_read_real_use.py`, `docs/spec-capture.md` (section 4).

The second number may also follow the unit, only at the end or before punctuation.

| Message                                  | Result                        | Title                        |
| ---------------------------------------- | ----------------------------- | ---------------------------- |
| «llamar a Rosa al menos cada 2 días o 3» | done repeat 2 to 3 days       | «llamar a Rosa»              |
| «regar cada 2 días o 3, sin falta»       | done repeat 2 to 3 days       | «regar, sin falta»           |
| «regar cada 2 días o 3 veces»            | repeat 2 days, no slack       | «regar o 3 veces» (as today) |
| «regar cada 3 días o 2»                  | no repeat (second not larger) | the whole message            |

Known limit, with its row: «tomar cada 2 días o 3 a las 8 pm» gives no slack, as today. Spec section 4 gets the form.

## Step 3: Other ways to say «when I get paid» `[inline: worker unavailable]`

Files: `src/brain/rules/es.toml`, `tests/test_read_real_use.py`, `docs/spec-capture.md` (section 4).

Add «luego de que me paguen», «después de que me paguen», «luego de cobrar». Not «cuando me pagan»: it explains a date.

| Message                                            | Result            |
| -------------------------------------------------- | ----------------- |
| «luego de que me paguen enviar 150 dólares a Rosa» | wait pay          |
| «después de que me paguen comprar una silla»       | wait pay          |
| «avisar el 5 de enero que es cuando me pagan»      | no wait, on 01-05 |

## Step 4: A turn said another way `[inline: worker unavailable]`

Files: `src/brain/read_follow.py`, `src/brain/parse.py`, `src/brain/rules/es.toml`, `tests/test_read_real_use.py`,
`docs/spec-capture.md` (section 4).

Add `turn.now_kept = ["esta semana le estoy"]`: it makes a turn and its words stay in the title, both phrases. Add
«la próxima semana le toca a» to `turn.next`. «esta semana me toca» behaves as today. Spec section 4 gets the phrase.

| Message                                                                         | Result                                   |
| ------------------------------------------------------------------------------- | ---------------------------------------- |
| «esta semana le estoy dando la comida al loro, la próxima semana le toca a Ana» | turn 7 from 12-21, Ana with; title whole |
| «esta semana me toca el arenero, la próxima a Ana»                              | as today, title «el arenero»             |
| «esta semana le estoy dando la comida al loro»                                  | no turn                                  |

## Step 5: «esta semana» gives days (D1) `[inline: worker unavailable]`

Files: `src/brain/read_dates.py`, `src/brain/parse.py`, `src/brain/rules/es.toml`, `tests/test_read_real_use.py`,
`tests/test_capture_schedule.py`, `docs/spec-capture.md` (section 3).

`date.this_week = ["esta semana"]`: a range from today to Sunday, role `on`. It is applied last, and only when the
message has no other date, no clock time, no refused day or repeat, and no repeat, pace or turn. `read_dates` gives it
its real span (days off and date answers need it); `parse` drops the span, so the title keeps the words.

| Message                                                                         | Result                                |
| ------------------------------------------------------------------------------- | ------------------------------------- |
| «revisar las muestras esta semana»                                              | on 12-22..12-27, title whole          |
| «esta semana llamar a Ana el viernes»                                           | on 12-25 only                         |
| «esta semana correr cada lunes»                                                 | weekly repeat on 12-28, no week range |
| «esta semana correr cada 2 días»                                                | repeat, no date                       |
| «esta semana a las 8 am correr»                                                 | on 12-23 08:00, as today              |
| «reunión el 15/03 esta semana»                                                  | no date                               |
| «lo que pasó esta semana pasada»                                                | no date                               |
| «esta semana me toca el arenero, la próxima a Ana»                              | turn, no date                         |
| «esta semana le estoy dando la comida al loro, la próxima semana le toca a Ana» | turn, no date                         |
| «esta semana le estoy dando la comida al loro» (one phrase, no turn)            | on 12-22..12-27                       |
| «esta semana me toca limpiar» (one phrase, no turn)                             | on 12-22..12-27                       |
| «vacaciones esta semana»                                                        | days off 12-22..12-27 proposed        |
| «esta semana» as the answer to a date question                                  | the range 12-22..12-27                |

## Step 6: Money kept for a relative `[inline: worker unavailable]`

Files: `src/brain/read_money.py`, `src/brain/rules/es.toml`, `tests/test_read_real_use.py`, `tests/test_capture_money.py`,
`docs/spec-capture.md` (section 5).

`person.relatives` (madre, padre, mamá, papá, hermano, hermana, tía, tío, abuela, abuelo): «mi» + one of these counts
as a person where an amount or `held` asks for one. No person is created or offered for it.

| Message                                        | Result                                                                      |
| ---------------------------------------------- | --------------------------------------------------------------------------- |
| «tengo 2 mil soles de mi tía que debo guardar» | held 2000 PEN, no direction question, no new person                         |
| «guardé 500 de mi padre»                       | held 500 PEN                                                                |
| «tengo 200 soles de mi cuenta»                 | no direction, as today                                                      |
| the first one, then the tap                    | the amount is recorded; no counterparty, «/guardado» shows the item's title |

With no person saved, a second «guardé 500 de mi padre» makes a second held item (D7). Spec section 5 gets the rule.

## Step 7: A place after a trip word is no person `[inline: worker unavailable]`

Files: `src/brain/read_links.py`, `src/brain/rules/es.toml`, `tests/test_read_real_use.py`, `docs/spec-capture.md`
(section 5).

`trip.destination_before = ["viajo a", "viajo para", "viajar a", "vuelo a"]`: a capitalised name right after one is not offered.

| Message                           | Result                |
| --------------------------------- | --------------------- |
| «el 31 viajo a Chile»             | trip, no new person   |
| «viajo para Chile el 31»          | trip, no new person   |
| «viajo con Carla»                 | new person Carla      |
| «viajo a Cusco, escribir a Carla» | new person Carla only |

## Step 8: Better starting categories (D4, D5) `[inline: worker unavailable]`

Files: `src/brain/data/categories.es.toml`, `tests/test_read_real_use.py`.

`dinero` loses «debo»; `salud` has «análisis de sangre» in place of «análisis»; `trabajo` gains «empresa»; `familia`
gains «madre» and «padre». These cases read the categories from the data file.

| Message                                             | Category | Moment |
| --------------------------------------------------- | -------- | ------ |
| «debo buscar una mochila»                           | none     | none   |
| «ver el análisis de factibilidad»                   | none     | none   |
| «sacar el análisis de sangre»                       | salud    | none   |
| «pendientes de mi empresa: facturas, en las noches» | trabajo  | free   |
| «escribir a mi madre»                               | familia  | none   |

## Step 9: «/dinero» names what waits for a yes (D3) `[inline: worker unavailable]`

Files: `src/brain/screens.py`, `src/brain/screen_text.py`, `src/brain/capture_store.py`, `src/brain/text/es.toml`,
`tests/test_money_screens.py`, `docs/spec-telegram.md` (the `/dinero` row).

An item whose record has no amount and whose capture still offers one goes on a «Sin confirmar: {titles}» line, each
«title (sum)», and not on «Sin monto». A new `capture_store` function gives the offered `amount` parts of a list of
items; the currency is the **record's**, not the part's. `Summary` does not change (the API reads it).
`money_screen` takes the new list as an optional third argument, counts it before saying there is no money, and
shortens the titles of both lines by one shared length, never a sum. User-facing: it gets the hardest review.

| Case                                             | «/dinero» shows                                                         |
| ------------------------------------------------ | ----------------------------------------------------------------------- |
| captured «pagarle 900 dólares a Ana», not tapped | «Sin confirmar: pagarle a Ana (900 dólares)», no «Sin monto»            |
| the currency changed before the tap              | the sum in the record's currency                                        |
| the amount tapped                                | it counts under «Debes», no «Sin confirmar»                             |
| the offered amount removed                       | under «Sin monto»                                                       |
| an item with no amount and no offer              | under «Sin monto», as today                                             |
| only unconfirmed amounts                         | the «Sin confirmar» line, not «no money»                                |
| 200 long titles in both lines                    | one message that fits, every sum shown whole or left out with its title |

Also run: `bash scripts/pg.sh uv run pytest -q tests/test_money_screens.py tests/test_api_*.py`

## Step 10: The new cases in the spec `[inline: worker unavailable]`

Files: `docs/spec-capture.md` (section 8), `tests/test_capture_acceptance.py`.

Add each row to the spec table and to `ROWS`, with every part listed; the test file's docstring says P1 to P31.

| #   | Message                                                                   | Parts                                                    |
| --- | ------------------------------------------------------------------------- | -------------------------------------------------------- |
| P26 | luego de que me paguen enviar 150 dólares a Rosa                          | wait pay; owe USD; amount 150 offered; Rosa counterparty |
| P27 | escribir a mamá al menos cada 2 días o 3                                  | done 2-3 days; mamá for; category familia                |
| P28 | esta semana le estoy regando las plantas, la próxima semana le toca a Ana | turn 7 from 12-21; Ana with                              |
| P29 | recordarle a Beto las muestras esta semana                                | on 12-22..12-27; Beto for                                |
| P30 | tengo 3 mil soles de mi tía guardados                                     | held PEN; amount 3000 offered                            |
| P31 | el 31 viajo a Chile                                                       | on 12-31; trip offered                                   |

## After the merge (not plan steps; `/next` must not run these)

1. `bash scripts/deploy.sh update`.
2. Wipe the live database and recreate the owner. **Permanent: list what goes (items, people, settings), take
   `deploy.sh admin backup`, and get the owner's yes just before.** Keep `~/brain/config`, the age key and the Drive link
   if possible.
3. The owner's test messages are sent again and compared with the first run, the untried buttons included.

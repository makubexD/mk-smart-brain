# Plan: R1 real use, phase 1 (capture)

Roadmap: `docs/plan-r1-real-use.md`. Branch: `feat/r1-real-use`. Claude only; trailer
`Route: inline:worker unavailable`. Test first; invented data only (the repository is public). Test clock: Tuesday
2026-12-22 12:00 Lima. Every new word or phrase goes in `rules/es.toml` or `text/es.toml`, none in Python. Fix the
class of problem, not the sentence: each table has variants and negatives.

**Test** (every step), then `bash scripts/check.sh`:
`bash scripts/pg.sh uv run pytest -q tests/test_read_*.py tests/test_parse.py tests/test_capture_*.py
tests/test_private_capture.py tests/test_replies.py tests/test_api_capture.py`

An existing expected title or part that changes is a finding, unless the step says so.

## Decisions for the owner

Change a row before `/next`; the steps follow this table.

| #   | Question                                             | Proposed                                                                                              |
| --- | ---------------------------------------------------- | ----------------------------------------------------------------------------------------------------- |
| D1  | Who is saved without a tap (decided 2026-12-29)      | whoever the item needs: a turn partner; who is owed, owes, was advanced or whose money is kept        |
| D2  | A name only mentioned («con», «escribir a», «para»)  | offered with a button, as today                                                                       |
| D3  | A company paid («pagar 50 soles a Movistar»)         | saved like a person; «Deshacer» takes it off                                                          |
| D4  | How «mi madre» is saved                              | «Mamá», also called «madre» and «mamá»; «mi padre» → «Papá»; «mi tía» → «Tía»; «mi tía Rosa» → «Rosa» |
| D5  | «Deshacer» on a saved person                         | unlinks them; archives them if this message made them and no other item has them                      |
| D6  | The words «mandar recordatorio…» and when to send it | leave the title, but stay in the kept original message                                                |
| D7  | «no mandar notificaciones cuando duermo»             | leaves the title, with no new line in the reply: the app never sends in sleep (clock times aside)     |
| D8  | A reminder day already past («5 días antes»)         | only say so in the reply; the dates stay as read                                                      |
| D9  | A pet written with a capital is offered as a person  | leave it                                                                                              |

**Finish:** review by **Review tiers** in `skills/next/SKILL.md`, then the full suite in the background, roadmap and
memory, push and PR, merge. Then `bash scripts/deploy.sh update`, wipe the database (owner, 2026-12-29: no backup, no
further yes; keep the config, the age key and the Drive link), recreate the owner, and send the real messages again.

## Step 1: A request to be reminded leaves the title `[inline: worker unavailable]`

Files: `src/brain/parse.py`, `src/brain/rules/es.toml`, `tests/test_read_real_use.py`, `docs/spec-capture.md`
(section 2).

A piece of the message (cut at `,` `;` `.`) that starts with a request («recuérdame», «avísame», «avisarme», or
«mandar», «mandarme», «enviarme», «ponme» + «recordatorio(s)», «aviso(s)») and, apart from the words parts took,
holds only fillers («también», «sobre todo», «y», «o», «desde», «a») or an explanation that starts with «que es cuando»,
«que estoy» or «que pueda» (all after it) is taken whole. It needs at least one date, time, repeat, pace, wait or
moment in it. The piece is given to that part's `spans`, so removing the part puts the words back and `title` needs no
change. It runs after `_in_sentence`, and wins over it. Lists in `[title]`.

| Message                                                                                   | Title                      |
| ----------------------------------------------------------------------------------------- | -------------------------- |
| «regar, mandar recordatorio todos los días»                                               | «regar»                    |
| «ordenar la cochera, avisarme en las noches»                                              | «ordenar la cochera»       |
| «pagar la luz antes del 9 de enero, mandar aviso desde el 6 de enero que es cuando cobro» | «pagar la luz»             |
| «estudiar, mandarme recordatorios sobre todo en las noches que estoy libre»               | «estudiar»                 |
| «mirar la puerta, avísame a diario cada hora hasta que lo haga»                           | «mirar la puerta»          |
| «mandar recordatorio a Bruno que revisemos el plano»                                      | the whole message          |
| «avisarme de pagar la luz el viernes»                                                     | «avisarme de pagar la luz» |
| «mandar aviso todos los días» (nothing else)                                              | the whole message          |
| «enviar 90 dólares a Nora, el viernes»                                                    | keeps «enviar»             |

Also: removing the repeat of the first row gives the whole message back.

## Step 2: Words left hanging go with their part `[inline: worker unavailable]`

Files: `src/brain/parse.py`, `src/brain/rules/es.toml`, `tests/test_read_real_use.py`, `docs/spec-capture.md`
(section 2).

The same mechanism (more `spans` on a part): «también»/«además» right after a wait that started the message;
«recordar que», «avisar que», «recuérdame que» right before a turn's «esta semana me toca»; a piece that holds a sleep
word («duermo», «durmiendo») and a no-notice phrase («no mandar notificaciones», «no quiero avisos», «no avisar»,
«no molestar»), in a message with a pace or repeat part, goes to that part. «del» and «de la» join
`title.amount_before`.

| Message                                                             | Title                                    |
| ------------------------------------------------------------------- | ---------------------------------------- |
| «luego de que me paguen también comprar una silla»                  | «comprar una silla»                      |
| «comprar también una silla»                                         | unchanged                                |
| «avisar que esta semana me toca la basura, la próxima a Pia»        | «la basura»                              |
| «revisar el caño cada hora, ojo que cuando duermo no quiero avisos» | «revisar el caño»                        |
| «comprar tapones porque duermo mal»                                 | unchanged                                |
| «adelanté a Tito 2 mil soles del arreglo»                           | the whole message (amount still offered) |
| «pagarle 900 dólares a Ana»                                         | «pagarle a Ana»                          |

## Step 3: A relative is a person `[inline: worker unavailable]`

Files: `src/brain/read_links.py`, `src/brain/parse.py`, `src/brain/rules/es.toml`, `tests/test_read_real_use.py`.

«mi» + a word of `person.relatives`, when no known name matches it, reads as `new_person` with the saved name and its
other words from a new `[person.kin]` table (D4), with the role the words around it give. «de mi …» with money kept has
role `counterparty`. A capitalised name right after the relative is the person instead. `_owner_unclear` stays: two
owners, nobody.

| Message                                      | Person read                  |
| -------------------------------------------- | ---------------------------- |
| «tengo 2 mil soles de mi madre»              | Mamá, counterparty           |
| «guardé 300 soles de mi papá»                | Papá, counterparty           |
| «escribir a mi abuela el viernes»            | Abuela, for                  |
| «tengo 2 mil soles de mi tía Rosa»           | Rosa only                    |
| «tengo 300 soles de mi tía y de Carla»       | none                         |
| «escribir a mi madre», Mamá known as «madre» | the known person, no new one |
| «ordenar mi cuarto»                          | none                         |

## Step 4: A person the item needs is saved `[inline: worker unavailable]`

Files: `src/brain/capture.py`, `tests/test_capture_create.py`, `tests/test_private_capture.py`,
`docs/spec-capture.md` (sections 4, 5 and 8).

In `_create`, before the item is made (so turns and money find them): a `new_person` part is saved and linked, status
`APPLIED`, when its role is `counterparty` and the message has a `money` part (not `direction`), or its role is `with`
and its name is the turn's. Under `lists.take_turns_adding`, then `named_in`; `add_in` with the other words only when
none is found. The part keeps `person_id` and whether it was made. A name the caller may not see stays offered.
The spec: section 5 drops «no person is made or offered» for relatives; section 8 «Never» becomes «create a project
without a tap, or a person the item does not need».

| Message                                                                         | Saved and linked                                                             |
| ------------------------------------------------------------------------------- | ---------------------------------------------------------------------------- |
| «pagarle 900 dólares a Nora antes del viernes»                                  | Nora `counterparty`                                                          |
| «Raul me debe 70 soles»                                                         | Raul                                                                         |
| «tengo 2 mil soles de mi madre»                                                 | Mamá; a second «guardé 500 soles de mi mamá» proposes a deposit, no new item |
| «esta semana me toca la basura, la próxima a Pia»                               | Pia `with`; the turn is set                                                  |
| «esta semana le estoy dando la comida a Michi, la próxima semana le toca a Pia» | Pia saved, Michi only offered                                                |
| «ir al banco con Nora», «escribir a Nora»                                       | nobody; offered                                                              |
| «me debe devolver la maleta Nora»                                               | nobody; offered                                                              |
| «Nora, 90 dólares» (no verb)                                                    | nobody; the direction is asked                                               |
| the same message twice                                                          | one person                                                                   |
| two messages owing «Nora»                                                       | one person                                                                   |
| «🔒 Nora me debe 70 soles»                                                      | saved; a caller without private access does not see them                     |

Existing tests that expect an offer for these roles change with the rule; each one is listed in the commit message.

## Step 5: «Deshacer» a saved person `[inline: worker unavailable]`

Files: `src/brain/capture.py`, `src/brain/replies.py`, `src/brain/text/es.toml`, `tests/test_capture_remove.py`,
`tests/test_replies.py`, `docs/spec-capture.md` (section 2).

A saved person's part shows «👤 Nora» and a button «Deshacer: Nora». Its removal unlinks them, takes the turn with
them (as the `person` branch does), and archives them when this message made them and no other item has them (D5).

| Case                                                | Result                                       |
| --------------------------------------------------- | -------------------------------------------- |
| undo on a new person                                | unlinked, archived; the amount stays offered |
| undo, the person existed before                     | unlinked, not archived                       |
| undo, another item has them since                   | unlinked, not archived                       |
| undo a turn partner                                 | turn and person gone                         |
| undo of the money first, then the person            | both undone                                  |
| the ledger or items refuse (money already recorded) | nothing changes, the button answers «ya no»  |
| the same tap twice                                  | one effect                                   |
| the next message names them again                   | restored, not a second entry                 |

## Step 6: A part that could not be set is said `[inline: worker unavailable]`

Files: `src/brain/capture.py`, `src/brain/replies.py`, `src/brain/text/es.toml`, `tests/test_capture_create.py`,
`tests/test_replies.py`, `docs/spec-capture.md` (section 2).

`_apply_rest` drops a refused part in silence. `Captured` carries the refused kinds, and the first reply adds
«No pude aplicar: turnos» (names in `text/es.toml`). No new status, so no migration.

| Case                                     | Reply                                    |
| ---------------------------------------- | ---------------------------------------- |
| a turn whose partner has several matches | «No pude aplicar: turnos», and who is it |
| a repeat that `follow-up` refuses        | names it                                 |
| money refused                            | names money once, no amount offered      |
| nothing refused                          | no line                                  |

## Step 7: Say when the reminder day is past `[inline: worker unavailable]`

Files: `src/brain/replies.py`, `src/brain/text/es.toml`, `tests/test_replies.py`, `docs/spec-capture.md` (section 3).

A `start` date before the message's day adds «(ya pasó)» to its line. Nothing else changes.

| Message, sent 2026-12-22                             | `start` line             |
| ---------------------------------------------------- | ------------------------ |
| «el 24 viajo, recuérdame 5 días antes»               | «… sáb 19 dic (ya pasó)» |
| «el 31 viajo, recuérdame 5 días antes»               | no mark                  |
| «viajo el 24, recuérdame 2 días antes» (start today) | no mark                  |
| the reply redrawn days later                         | same mark as when sent   |

## Step 8: The cases in the spec `[inline: worker unavailable]`

Files: `docs/spec-capture.md` (section 8), `tests/test_capture_acceptance.py`.

Add, as new rows from P32 with their tests: a reminder request that leaves the title (step 1), a sleep note (step 2),
money kept for «mi madre» and its second deposit (step 4), a turn with a new partner and a pet (step 4), a past
reminder day (step 7).

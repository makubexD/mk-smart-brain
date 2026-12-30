# Plan: R1 real use, phase 1 (capture)

Roadmap: `docs/plan-r1-real-use.md`. Branch: `feat/r1-real-use`. Claude only; trailer
`Route: inline:worker unavailable`. Test first; invented data only (the repository is public). Test clock: Tuesday
2026-12-22 12:00 Lima. Every new word or phrase goes in `rules/es.toml` or `text/es.toml`, none in Python. Fix the
class of problem, not the sentence: each table has variants and negatives.

**Test** (every step), then `bash scripts/check.sh`:
`bash scripts/pg.sh uv run pytest -q tests/test_read_*.py tests/test_parse.py tests/test_capture_*.py
tests/test_private_capture.py tests/test_private_writes.py tests/test_replies.py tests/test_part_taps.py
tests/test_api_capture.py tests/test_api_parts.py tests/test_api_write_acceptance.py`

An existing expected title or part that changes is a finding, unless the step names it.

## Decisions for the owner

Change a row before `/next`; the steps follow this table.

| #   | Question                                                     | Proposed                                                                                              |
| --- | ------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------- |
| D1  | Who is saved without a tap (decided 2026-12-29)              | whoever the item needs: a turn partner; who is owed, owes, was advanced or whose money is kept        |
| D2  | A name only mentioned («con», «escribir a», «para»)          | offered with a button, as today                                                                       |
| D3  | A company paid («pagar 50 soles a Movistar»)                 | saved like a person; «Deshacer» takes it off. With another name too, neither is saved                 |
| D4  | How «mi madre» is saved                                      | «Mamá», also called «madre» and «mamá»; «mi padre» → «Papá»; «mi tía» → «Tía»; «mi tía Rosa» → «Rosa» |
| D5  | «Deshacer» on a saved person                                 | unlinks them; archives them if this message made them and no other item has them                      |
| D6  | The words «mandar recordatorio…» and when to send it         | leave the title, but stay in the kept original message                                                |
| D7  | «no mandar notificaciones cuando duermo»                     | leaves the title, with no new line in the reply: the app never sends in sleep (clock times aside)     |
| D8  | A reminder day already past («5 días antes»)                 | only say so in the reply; the dates stay as read                                                      |
| D9  | A pet written with a capital is offered as a person          | leave it                                                                                              |
| D10 | Two people owed or owing in one message                      | nobody is saved; both are offered, as today                                                           |
| D11 | A name not tied to the money («pagar la luz, avisar a Nora») | offered, not saved                                                                                    |

**Finish:** review by **Review tiers** in `skills/next/SKILL.md`, then the full suite in the background, roadmap and
memory, push and PR, merge. Then `bash scripts/deploy.sh update`, wipe the database (owner, 2026-12-29: no backup, no
further yes; keep the config, the age key and the Drive link), recreate the owner, and send the real messages again.

## Step 1: A request to be reminded leaves the title `[inline: worker unavailable]`

Files: `src/brain/parse.py`, `src/brain/rules/es.toml`, `tests/test_read_real_use.py`, `docs/spec-capture.md`
(section 2).

A piece of the message starts with a request: a verb alone («recuérdame», «recordarme», «avísame», «avisarme», also
with an ending: «recuérdamelo», «recordármelo», «avísamelo»), or «mandar», «mandarme», «enviarme», «ponme» + an optional
«un» + «recordatorio(s)» or «aviso(s)». There is one list of these verbs: `date.remind` moves into it. A piece ends at a line break, or at `,` `;` `.` followed by a space or the
end and outside every part's words («8 p.m.», «1.400» and «10.30» stay whole). The piece leaves the title when it holds
at least one date, time, repeat, pace, wait or moment, and besides the words parts took only fillers («también», «sobre
todo», «y», «o», «desde», «a») or an explanation («que es cuando», «que estoy», «que pueda» and what follows). An
explanation counts only when no part is inside it and it has no infinitive after «para» or «y»; else the piece stays.

The first of those parts gets only the words no part took, so each part still brings back its own words when removed.
This runs after `_in_sentence` and wins over it: a part it emptied gets its words back as spans. Lists in `[title]`.

| Message                                                                                       | Title                      |
| --------------------------------------------------------------------------------------------- | -------------------------- |
| «regar, mandar recordatorio todos los días»                                                   | «regar»                    |
| «ordenar la cochera, avisarme en las noches»                                                  | «ordenar la cochera»       |
| «pagar la luz antes del 9 de enero, mandar aviso desde el 6 de enero que es cuando cobro»     | «pagar la luz»             |
| «repasar inglés, ponme un aviso en las noches que pueda»                                      | «repasar inglés»           |
| «regar, recuérdamelo el viernes», «regar, recordármelo el viernes»                            | «regar»                    |
| «regar, avísamelo mañana», «regar, recordarme mañana», «regar, mandar un recordatorio mañana» | «regar»                    |
| «mirar la puerta, avísame a diario cada hora hasta que lo haga»                               | «mirar la puerta»          |
| «llamar a Nora, avísame el viernes a las 8 p.m.»                                              | «llamar a Nora»            |
| «comprar pan, recuérdame el lunes que estoy libre para llamar a Ana»                          | keeps «llamar a Ana»       |
| «mandar recordatorio a Bruno que revisemos el plano»                                          | the whole message          |
| «avisarme de pagar la luz el viernes»                                                         | «avisarme de pagar la luz» |
| «mandar aviso todos los días» (nothing else)                                                  | the whole message          |
| «enviar 90 dólares a Nora, el viernes»                                                        | keeps «enviar»             |

Also: removing the repeat of the first row, and removing only «no preguntar» of the fifth, bring back those words.

## Step 2: Words left hanging go with their part `[inline: worker unavailable]`

Files: `src/brain/parse.py`, `src/brain/rules/es.toml`, `tests/test_read_real_use.py`, `docs/spec-capture.md`
(section 2).

The same mechanism (more `spans` on a part): «también»/«además» right after a wait that started the message; «recordar
que», «avisar que», «recuérdame que» right before a turn's «esta semana me toca»; and a sleep note, in a message with a
pace or repeat part. A sleep note is a sleep word («duermo», «durmiendo») and a no-notice phrase («no mandar
notificaciones», «no quiero avisos», «no avisar», «no molestar») in one piece: only the words from the first of the two
(with fillers before it: «ojo que», «y», «considera que», «a la hora que», «cuando») to the end of the last leave, never
the rest of the piece. «del» and «de la» join `title.amount_before`.

| Message                                                             | Title                                    |
| ------------------------------------------------------------------- | ---------------------------------------- |
| «luego de que me paguen también comprar una silla»                  | «comprar una silla»                      |
| «comprar también una silla»                                         | unchanged                                |
| «avisar que esta semana me toca la basura, la próxima a Pia»        | «la basura»                              |
| «revisar el caño cada hora, ojo que cuando duermo no quiero avisos» | «revisar el caño»                        |
| «comprar pan, revisar el caño cada hora y no avisar cuando duermo»  | «comprar pan, revisar el caño»           |
| «comprar tapones porque duermo mal»                                 | unchanged                                |
| «adelanté a Tito 2 mil soles del arreglo»                           | the whole message (amount still offered) |
| «pagar 100 soles del 5 de enero»                                    | as today                                 |
| «pagarle 900 dólares a Ana»                                         | «pagarle a Ana»                          |

## Step 3: A relative is a person `[inline: worker unavailable]`

Files: `src/brain/read_links.py`, `src/brain/parse.py`, `src/brain/capture.py`, `src/brain/lists.py`,
`src/brain/rules/es.toml`, `tests/test_read_real_use.py`, `tests/test_capture_acceptance.py`,
`tests/test_capture_confirm_links.py`, `docs/spec-capture.md` (sections 5 and 8).

- «mi» + a word of `person.relatives`, when no known name matches it and the words around it give a role, reads as
  `new_person` with the saved name (new `[person.kin]` table, D4). No role: nothing.
- With money, a relative is the counterparty only as «de mi X» when the money is held, and as «a mi X» or «mi X me
  debe» otherwise.
- A capitalised name right after «mi X» is the person and the relative is skipped, known or not. The role patterns allow
  a relative between their words and the name.
- `_owner_unclear` also takes «y de» + a capitalised word as a second owner.
- The other words are kept when saved by a tap: `lists.take_in` gets `words=()`, used only when it adds; the part
  carries them; the name of a `payment_new` goes through `[person.kin]` too.

| Message                                              | Person read                          |
| ---------------------------------------------------- | ------------------------------------ |
| «tengo 2 mil soles de mi madre»                      | Mamá, counterparty                   |
| «guardé 300 soles de mi papá»                        | Papá, counterparty                   |
| «escribir a mi abuela el viernes»                    | Abuela, for                          |
| «tengo 2 mil soles de mi tía Rosa», Rosa new         | Rosa only                            |
| the same, Rosa and Tía both known                    | Rosa only                            |
| «escribir a mi tía Carla»                            | Carla, for                           |
| «tengo 300 soles de mi tía y de Carla»               | none                                 |
| «debo 200 soles de la torta de mi hermana»           | none                                 |
| «Raul me debe 70 soles del regalo de mi abuela»      | Raul only                            |
| «escribir a mi madre», Mamá known as «madre»         | the known person, no new one         |
| «escribir a mi madre», then the tap                  | Mamá, also called «madre» and «mamá» |
| «le pagué 200 a mi madre», nobody saved              | offers Mamá, not «madre»             |
| «cuidar al perro de mi hermano», «ordenar mi cuarto» | none                                 |

Named changes to existing tests: `test_read_real_use.py` (no `new_person` for «mi tía», «mi padre») and acceptance row
P30, which gain the relative.

## Step 4: A person the item needs is saved `[inline: worker unavailable]`

Files: `src/brain/capture.py`, `src/brain/capture_store.py`, `tests/test_capture_create.py`,
`tests/test_capture_money.py`, `tests/test_private_capture.py`, `docs/spec-capture.md` (sections 4, 5 and 8),
`docs/spec-items.md` (the «without a tap» line), `docs/spec-api.md` (sections 5 and 6.2).

Who qualifies (a `new_person` part):

- a turn partner: role `with` and the name's first word is the turn's (as `_is_named` compares);
- a money counterparty: the message has a `money` part (not `direction`); it is the only counterparty of the message,
  counting `person` and `new_person`, tied or not; it is tied to the money (before «me debe»/«me deben» with at most
  one listed adverb between: «todavía», «aún», «ya», «también»; right after that verb; or after «a», or «de» when held,
  in the same piece as the money verb or amount); and it is no city of `about.cities`.

It is saved before the item is made, and becomes a `person` part, `APPLIED`, with `people`, `role` and what was done
(`made`, `restored`), so the existing reply line, removal (with its turn) and privacy filter apply.

- Lock order: `capture_in` takes `lists.take_turns_adding` before `follow_up_store.lock_waits` when a part qualifies.
- `lists.take_in` with the other words; it restores an archived person. `SeveralPeople`: the part stays offered.
- A name the caller may not see is dropped as today, checked again under the lock, for every kin word.

| Message                                                                              | Saved and linked                                                                                       |
| ------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------ |
| «pagarle 900 dólares a Nora antes del viernes»                                       | Nora `counterparty`                                                                                    |
| «Raul me debe 70 soles»                                                              | Raul                                                                                                   |
| «tengo 2 mil soles de mi madre»                                                      | Mamá; «/guardado» lists «Mamá»; a second «guardé 500 soles de mi mamá» proposes a deposit, no new item |
| «esta semana me toca la basura, la próxima a Pia Soto»                               | Pia Soto `with`; the turn is set                                                                       |
| «esta semana le estoy dando la comida a Michi, la próxima semana le toca a Pia»      | Pia saved, Michi only offered                                                                          |
| «Raul todavía me debe 70 soles», «me debe Raul 70 soles»                             | Raul                                                                                                   |
| «Raul dice que me debe 70 soles»                                                     | nobody; offered                                                                                        |
| «pagar 120 soles a Movistar, llamar a Nora»                                          | nobody; both offered                                                                                   |
| «pagar 50 soles de luz, avisar a Nora»                                               | nobody; offered                                                                                        |
| «enviar 100 dólares a Lima»                                                          | nobody                                                                                                 |
| «debo 50 soles a Nora y a Raul»                                                      | nobody; the money record stays                                                                         |
| «debo 100 soles a Ana, avisar a Nora», Ana known                                     | Ana linked, Nora offered                                                                               |
| «ir al banco con Nora», «escribir a Nora»                                            | nobody; offered                                                                                        |
| «me debe devolver la maleta Nora»                                                    | nobody, nothing offered                                                                                |
| «Nora, 90 dólares» (no verb)                                                         | nobody; the direction is asked                                                                         |
| the same message twice; two messages owing «Nora»                                    | one person                                                                                             |
| «🔒 Nora me debe 70 soles»                                                           | saved; a caller without private access does not see them                                               |
| «cuando me paguen pagarle 900 dólares a Nora» racing a pay-day tap (two connections) | both finish                                                                                            |

Known limits: a country is no city, so «enviar 100 dólares a Colombia» saves it («Deshacer»); a turn whose partner
matches several people is dropped, and picking one afterwards does not bring it back.

Named changes to existing tests: `test_capture_money.py` (the two that expect no linked person and a second item) and
those expecting an offer for these roles; each is listed in the commit message.

## Step 5: «Deshacer» a saved person `[inline: worker unavailable]`

Files: `src/brain/capture.py`, `src/brain/replies.py`, `src/brain/text/es.toml`, `tests/test_capture_remove.py`,
`tests/test_replies.py`, `docs/spec-capture.md` (section 2), `docs/spec-telegram.md` (section 4).

A saved person's button reads «Deshacer: Nora» instead of «✕ …». Removal also archives them when this message made or
restored them and no other item has them (D5); the `person` row is locked `FOR UPDATE` before that check, so a new link
waits. A counterparty is not removed from a record that has ledger entries (also for a tapped one): `_require`, and the
button answers as any refusal («Eso ya no aplica»).

| Case                                             | Result                                       |
| ------------------------------------------------ | -------------------------------------------- |
| undo on a new person                             | unlinked, archived; the amount stays offered |
| undo, the person existed before                  | unlinked, not archived                       |
| undo, the person was archived before the message | unlinked, archived again                     |
| undo, another item has them since                | unlinked, not archived                       |
| undo a turn partner                              | turn and person gone                         |
| undo of the money first, then the person         | both undone                                  |
| undo after «Confirmar monto»                     | refused; nothing changes                     |
| the same tap twice                               | one effect                                   |
| the next message names them again                | restored, not a second entry                 |

## Step 6: A part that could not be set is said `[inline: worker unavailable]`

Files: `src/brain/replies.py`, `src/brain/text/es.toml`, `tests/test_replies.py`, `docs/spec-telegram.md` (section 4).

`Captured.not_recorded` already holds the refused kinds (the API returns it). The first reply adds «No pude aplicar:
turnos» from it, with `money` and `amount` as one name. A redraw after a tap does not have it, so the line goes.

| Case                                     | Reply                                    |
| ---------------------------------------- | ---------------------------------------- |
| a turn whose partner has several matches | «No pude aplicar: turnos», and who is it |
| a repeat that `follow-up` refuses        | names it                                 |
| money refused                            | names money once, no amount offered      |
| nothing refused                          | no line                                  |

## Step 7: Say when the reminder day is past `[inline: worker unavailable]`

Files: `src/brain/capture.py`, `src/brain/replies.py`, `src/brain/text/es.toml`, `tests/test_replies.py`,
`docs/spec-capture.md` (section 3), `docs/spec-telegram.md` (section 4).

`capture` marks a `start` date part whose day is before the day of `said_at` (of `at` without it) and stores the mark in
the part; its reply line adds «(ya pasó)». Nothing else changes.

| Message, said 2026-12-22                             | `start` line             |
| ---------------------------------------------------- | ------------------------ |
| «el 24 viajo, recuérdame 5 días antes»               | «… sáb 19 dic (ya pasó)» |
| «el 31 viajo, recuérdame 5 días antes»               | no mark                  |
| «viajo el 24, recuérdame 2 días antes» (start today) | no mark                  |
| said 23:55, handled after midnight, start that day   | no mark                  |
| the reply redrawn days later                         | same mark as when sent   |

## Step 8: The cases in the spec `[inline: worker unavailable]`

Files: `docs/spec-capture.md` (section 8), `tests/test_capture_acceptance.py`.

Add, as new rows from P32 with their tests: a reminder request that leaves the title (step 1), a sleep note (step 2),
money kept for «mi madre» and its second deposit (step 4), a turn with a new partner and a pet (step 4), a past
reminder day (step 7).

# Second research pass: method

Written before any run, so that results are judged against fixed rules. Scope: the four areas the first pass did not
compare as features in use (capture, vague search, nagging, proof), plus links and export. All data is invented.

## Verdicts

Each idea ends as **take** or **skip** with a reason and the module it affects. Take it when it is easier for the user
or does more than the roadmap design, and costs no paid service and no AI call that the design does not already allow.
Evidence level is recorded for every claim: **run**, **code** or **docs**. Every project considered gets a run or a
skip line with its reason.

## Probes

**Capture** (C): type each line; record what was understood (title, date, repeat, amount, person) and the steps to save.
Today is 2026-12-22, a Tuesday, time zone America/Lima.

| # | Line | Expected |
|---|---|---|
| C1 | llamar a la clínica a fines de enero para la cita de febrero | date about 2027-01-25..31 |
| C2 | pagarle 1400 dólares a un amigo antes del 7 de enero | 2027-01-07 deadline, 1400 USD |
| C3 | recuérdame desde el 5 de enero enviar 200 dólares | start 2027-01-05, 200 USD |
| C4 | comprar flores cada 15 días | repeat 15 days |
| C5 | revisar los objetivos del trabajo todos los días | repeat daily |
| C6 | arreglar el foco, recuérdame cada hora | repeat hourly |
| C7 | escribir a mamá cada 2 o 3 días | interval 2-3 days |
| C8 | comprar arena para el gato lo antes posible | urgent, no date |
| C9 | un conocido me debe 250 soles a más tardar a fin de mes | 2026-12-31, 250 PEN |
| C10 | el 31 viajo, recuérdame 5 días antes buscar una maleta | 2026-12-26 |

**Vague search** (S): store these 15 notes: the ten lines above plus N11 "guardo 3000 soles de un familiar", N12 "ir al
seguro de salud en enero por la piel y el estómago", N13 "colores para la remodelación del departamento", N14 "esta
semana me toca limpiar el arenero", N15 "preguntar por el estudio del aire acondicionado".

| Query | Expected | Query | Expected |
|---|---|---|---|
| maleta | C10 | plata que me deben | C9 |
| dermatólogo | N12 | la obra del depa | N13 |
| gastro | C1 or N12 | mascota | C8 or N14 |
| ahorros de mi familia | N11 | calor en la casa | N15 |
| lámpara | C6 | regalo | C4 |

A hit counts when the expected record is in the first three results.

**Nagging** (G): make an overdue item, ignore it, restart the service, snooze it. Record the cadence, whether it is set
per item, what stops it, and what survives the restart.

**Proof** (P): close an item with a photo or note. Record whether it stays attached to that completion in the history.

**Links and export** (L): link two items and export. Record what the export holds and whether chosen items can be left
out.

## Decision rules for the two measurements

- **Spanish dates:** `dateparser` (with our own rules on top) is the default. A separate parser service is taken only if
  it solves at least 3 more of C1-C10 and idles under 200 MiB.
- **Private search:** PostgreSQL full-text (`spanish`) plus `pg_trgm` is the default. A local embedding model is taken
  only if it finds at least 3 more of the 10 queries in the top 3, runs on CPU under 1 GiB, and answers under 1 second.

## Scoring rules for the two measurements (fixed before any run)

**Dates.** A row is solved when its time cell is right: the date, any date inside the stated range, the start date, or
the repeat interval. "Urgent, no date" is solved when no date comes out. Money is not scored: the same small rule of
ours would read it in either case. Three arms: bare `dateparser` (`search_dates`), `dateparser` with our rules, and
Duckling as it comes (locale `es`, repeat only if it returns one). The decision compares the last two. Our rules are
written once, before the first run, and not edited afterwards. Because they are written knowing C1-C10, a held-out set
is scored too and reported next to the result; it does not change the threshold.

| # | Held-out line | Expected |
|---|---|---|
| H1 | renovar el DNI a mediados de marzo | 2027-03-11..20 |
| H2 | pagar la luz el 15 | 2027-01-15 |
| H3 | llamar al banco pasado mañana | 2026-12-24 |
| H4 | regar las plantas cada 3 días | repeat 3 days |
| H5 | pagar el alquiler todos los meses | repeat monthly |
| H6 | ir al dentista el próximo viernes | 2026-12-25 or 2027-01-01 |
| H7 | en dos semanas revisar el seguro | 2027-01-05 |
| H8 | sacar la basura los lunes | repeat weekly, Monday |
| H9 | antes de fin de año cerrar la cuenta | 2026-12-31 |
| H10 | 3 días antes del 20 de enero comprar el regalo | 2027-01-17 |

**Search.** Default arm: `unaccent` on note and query; rows matching `websearch_to_tsquery('spanish', q)` come first by
`ts_rank`, then the rest with `word_similarity(q, note) >= 0.3`, highest first. Model arm:
`intfloat/multilingual-e5-small` (ONNX, CPU) with `query:` and `passage:` prefixes, ranked by exact cosine, no cut-off.
Exact cosine outside the database gives the same order as `pgvector` without an index. Memory is the peak of the
embedding process; latency is per query, embedding included, after the model has loaded.

## Follow-up: model memory, cut-off and combined search (fixed before the run; the owner asked for it)

**Arms.** Models on ONNX, CPU: `intfloat/multilingual-e5-small` as measured before, the same model in int8
(`Xenova/multilingual-e5-small`), and `Xenova/paraphrase-multilingual-MiniLM-L12-v2` in int8. Each runs with the default
settings and with "low memory" (no ONNX memory arena, one text per batch), each in its own process.

**Memory.** Resident size after imports, after loading the model, after indexing the 15 notes and after the queries,
plus the peak. "Start to first answer" is the cost of loading on demand instead of staying loaded.

**Ranking.** Words only (as before), model only, and combined: `1.25/(60+word rank) + 1/(60+model rank)`. The cut-off
("not found") is per model: the highest top score of the five tuning null queries; a model hit must score above it.

**Queries.** Tuning: the ten earlier queries plus null queries `horario del cine`, `declaración de impuestos`, `fiesta
del colegio`, `zapatillas nuevas`, `pronóstico del tiempo`. Held out, scored once: equipaje (C10), doctor (N12, C1),
deuda (C9), pintura (N13), gato (C8, N14), ventilador (N15), luz de la sala (C6), obsequio para alguien (C4), plata de
mis parientes (N11), metas laborales (C5); null: receta de ceviche, partido de fútbol, contraseña del wifi, clases de
guitarra, cambiar las llantas.

**Choice.** Among the model and setting pairs whose combined held-out hits are within 1 of the best and at least 3 above
words only, take the one with the smallest resident size after the queries. If none qualifies, stay with words only.

## Safety

One stack at a time, ports on 127.0.0.1 only, no API keys, no personal data, no accounts on outside services, no Docker
socket or privileged containers, removed afterwards with its volumes.

## Handoff (2026-12-22)

State: method fixed; nothing run yet. The owner asked to run and inspect each project, has time, and wants anything
that is better or easier to be considered.

Next, in order:

1. Measure the two decisions above: `dateparser` against Duckling on C1-C10; PostgreSQL search against a small
   multilingual embedding model in pgvector on S.
2. **Do not start the projects** (owner, 2026-12-22, replaces the earlier "run each one"). Read docs and source code
   for every first-pass project that touches an area, plus one or two new candidates per area. Answer the probes from
   the code, mark the evidence level, and give each project a verdict line. If a likely "take" cannot be settled from
   code, ask the owner before starting that one app.
3. Read public docs for closed apps (Todoist, Due, Habitica, Obsidian core). Doc reading may go to subagents.
4. Write `notebook/12-*.md` with the raw results and a take/skip table; put only the takes into
   `docs/spec-roadmap.md`. A finding against Q1-Q7 goes to the owner as a challenge, not a silent edit.
5. Then recommend the release order (`capture` before `whatsapp`, or not) using the parser result. Still undecided.

Shallow clones of the 21 first-pass repositories are in `../mk-smart-brain-refs` (cloned 2026-12-22, outside this
repository). Read them there; never run or build them. New candidates are cloned there too. Letta's main branch has no
source (use its archive branch if needed). Shallow clones have no history.

Docker 29 is available here; about 9 GiB of memory free, so one stack at a time. Downloads go in the scratchpad, never
in the repo.

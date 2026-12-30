# Roadmap: R1 fixes from the first real use

2026-12-29: the installed bot got the first real messages. What it read or showed badly is fixed in phases 1 and 3; phase 2 checks the follow-up rules.

| Phase | What                                   | Plan                               |
| ----- | -------------------------------------- | ---------------------------------- |
| 1     | Capture: people, turns, titles, hints  | `docs/plan-r1-real-use-capture.md` |
| 2     | No open item gets stuck (test)         | written when phase 2 starts        |
| 3     | Telegram: reminders, lists and screens | written when phase 3 starts        |

Phase 1 is merged, deployed and tried (the same messages sent again to an empty database) before phase 2 is planned.

## Phase 2: no open item gets stuck

A Python test that runs every order of the actions done, snooze, wait, turn and undo on the real code, and checks
after each that every open item can still remind. TLA+ only if that test is too slow or the design keeps changing.

## Decisions for phase 3

Only the person rule of phase 1 is decided. These are proposals: change a row now, or walk through them with mockups
when phase 3 starts, before its plan is written.

| #   | Question                                                | Proposed                                                                                     |
| --- | ------------------------------------------------------- | -------------------------------------------------------------------------------------------- |
| U1  | A grouped reminder cuts its button titles, two per item | number the lines; buttons «✓ 1» and «Más 1», two items per row                               |
| U2  | An item with no date reminds seconds after it is saved  | a setting, default 60 minutes of quiet after saving; urgent items and said times do not wait |
| U3  | Lists show long raw titles                              | one line per item, cut at 40 characters; the item's view has the whole title                 |
| U4  | «/hoy» looks like «/pendientes»                         | «/hoy» groups under «Vencido», «Hoy» and «Sin fecha»                                         |
| U5  | «/dinero» says nothing of money kept                    | one line per person, «Guardo de Mamá: 800 soles»                                             |
| U6  | A question has no way to cancel (Telegram allows either | the answer «cancelar» closes it, and the question says so                                    |
|     | a forced reply or buttons, not both)                    |                                                                                              |
| U7  | A project is never offered, only linked when it exists  | «proyecto X», or a listed word such as «remodelación», offers «Crear proyecto»               |

Not in either phase: something owed that is not money («me debe una maleta») as its own record. It is a new
capability, for a later release.

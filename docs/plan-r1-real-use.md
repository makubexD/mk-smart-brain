# Roadmap: R1 fixes from the first real use

2026-12-29: the installed bot got the first real messages. What it read or showed badly is fixed in phases 1 and 3; phase 2 checks the follow-up rules.

| Phase | What                                   | Plan                                            |
| ----- | -------------------------------------- | ----------------------------------------------- |
| 1     | Capture: people, turns, titles, hints  | done 2026-12-30                                 |
| 2     | No open item gets stuck (test)         | done 2026-12-30                                 |
| 3     | Telegram: reminders, lists and screens | `plan-r1-real-use-telegram.md`, done 2026-12-30 |
| 4     | Leftovers from the live tests          | `plan-r1-real-use-leftovers.md`, done 2026-12-30 |
| 5     | «1 hora», «/hoy» and «que X debe»      | `plan-r1-one-hour.md`, done 2026-12-31           |

Phase 1 is merged, deployed and tried (the same messages sent again to an empty database) before phase 2 is planned.

## Phase 2: no open item gets stuck

A Python test that runs every order of the actions done, snooze, wait, turn and undo on the real code, and checks
after each that every open item can still remind. TLA+ only if that test is too slow or the design keeps changing.

Result (`tests/test_follow_up_stuck.py`): one stuck path, fixed (a repeat waiting for a done one-off item). Since then
no broken rule in every order of 3 actions from 14 starts (15 minutes) or in 200 random walks of 8 actions from each
(the whole file, 31 minutes). CI runs depth 2 and 5 walks, about 2.5 minutes. Depth 2 alone does not reach the fixed
path, which takes 3 actions; step 1's own tests cover it. TLA+ is not needed now.

## Decisions for phase 3

The owner decided these on 2026-12-30, with mockups.

| #   | Decided                                                                                                                                             |
| --- | --------------------------------------------------------------------------------------------------------------------------------------------------- |
| U1  | A grouped reminder numbers its lines; one row of buttons per item, «✓ 1» and «Más 1». A single item is unchanged.                                   |
| U2  | 60 minutes of quiet after saving, a setting. Said times and urgent items do not wait.                                                               |
| U3  | List rows are cut at 40 characters (a setting), at a whole word, date first. The item's view has the whole title.                                   |
| U4  | «/hoy» groups under «Vencido», «Hoy» and «También»; empty groups hidden, numbers run on, no ⚠️, no date under «Hoy».                                |
| U5  | «/dinero» adds «Guardo de Mamá: 800 soles», one line per person. An unconfirmed held amount reads «3000 soles, sin confirmar», also in «/guardado». |
| U6  | The answer «cancelar» closes a question, and the question says so. The word is in the Spanish text files.                                           |
| U7  | «proyecto X», or a listed word such as «remodelación», offers a «Crear proyecto» button; nothing is created without the tap.                        |

Not in either phase: something owed that is not money («me debe una maleta») as its own record. It is a new
capability, for a later release.

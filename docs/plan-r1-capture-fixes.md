# Plan: R1 phase 7, second fix round

Owner, 2026-12-24: what the re-review of steps 19 and 20 of `docs/plan-r1-capture.md` found. Branch:
`feat/r1-capture`. Claude only; trailer `Route: inline:worker unavailable`. Test first; invented data only.

**Finish:** this finishes phase 7. No full review again: one Opus medium `py-code-reviewer` re-review of this round's
diff only (from this plan's commit to `HEAD`), given these steps as the findings. Then the full suite, the roadmap and
memory, push and PR with `Review: full`. The finish commit carries `Plan-Done: docs/plan-r1-capture.md` and
`Plan-Done: docs/plan-r1-capture-fixes.md`. The unfixed findings are already in `docs/plan-r1.md`.

## Step 1: An hour followed by «horas» is a time `[inline: worker unavailable]`

Files: `src/brain/read_dates.py`, `tests/test_read_times.py`.

The count-word rule (`_PLURAL`) takes «horas» for a counted thing. «hora» and «horas» after a clock time are part of
the time, and leave the title with it. Test clock: Tuesday 2026-12-22 12:00 Lima.

| Message                          | Result                        |
| -------------------------------- | ----------------------------- |
| «reunión a las 15 horas»         | 12-22 15:00, title «reunión»  |
| «reunión mañana a las 15 horas»  | 12-23 15:00, title «reunión»  |
| «invitar a las 3 hermanas»       | no time (unchanged)           |
| «tomar la pastilla cada 8 horas» | a repeat, no time (unchanged) |

Test: `bash scripts/pg.sh uv run pytest -q tests/test_read_*.py tests/test_parse.py`

## Step 2: No time when its day or repeat was refused `[inline: worker unavailable]`

Files: `src/brain/read_dates.py`, `src/brain/read_follow.py`, `src/brain/parse.py` if needed, their tests.

When a day or a repeat is recognised and refused (`date.unread`, d/m, «cada lunes y miércoles», «cada día 5»), a time
with no other readable day is not read: no date part, and the words stay in the title. Test clock as in step 1.

| Message                                              | Result          |
| ---------------------------------------------------- | --------------- |
| «reunión el 15/03 a las 8 pm»                        | no date         |
| «reunión el viernes de la próxima semana a las 8 pm» | no date         |
| «reunión el 28 del próximo mes a las 10 am»          | no date         |
| «reunión el 15 de marzo 2028 a las 10 am»            | no date         |
| «del lunes al viernes a las 8 trabajar»              | no date         |
| «cada lunes y miércoles a las 7 pm gimnasio»         | no date, repeat |
| «cada día 5 a las 9 am pagar»                        | no date, repeat |
| «reunión a las 8 pm» and «reunión mañana a las 8 pm» | read as before  |

«no date, repeat» means neither is read. In every «no date» row the title is the whole message.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_read_*.py tests/test_parse.py tests/test_capture_*.py`

## Step 3: Swapping a start leaves the due alone `[inline: worker unavailable]`

Files: `src/brain/capture.py`, `tests/test_capture_schedule.py`.

`_swap_time` moves `due` with `start` on any repeat. Only a «2 o 3» repeat (`repeat_up_to` set) builds one end from
the other, so call `_move_due` only then.

| Case                                                                           | Result on tapping the start's other time |
| ------------------------------------------------------------------------------ | ---------------------------------------- |
| «informe cada semana desde el 4 de enero a las 8 antes del 8 de enero a las 8» | `start` moves, `due` stays 01-08 20:00   |
| a «2 o 3» repeat (the existing test of phase step 20)                          | both ends move (unchanged)               |

Test: `bash scripts/pg.sh uv run pytest -q tests/test_capture_*.py`

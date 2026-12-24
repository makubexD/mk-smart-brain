# Plan: R1 phase 7, third fix round

2026-12-24: the check of review-fix commit `2f612dc` found two High regressions that the commit itself brought in.
The one fix round of `docs/plan-r1-capture-fixes.md` was used, so these wait for the owner's review. Branch:
`feat/r1-capture`. Claude only; trailer `Route: inline:worker unavailable`. Test first; invented data only. Test
clock: Tuesday 2026-12-22 12:00 Lima.

**Finish:** this finishes phase 7. One Opus medium `py-code-reviewer` review of this round's diff only (from this
plan's commit to `HEAD`). Then the full suite (it has not run since these rounds began), the roadmap and memory, push
and PR with `Review: full`. The finish commit carries `Plan-Done:` for `docs/plan-r1-capture.md`,
`docs/plan-r1-capture-fixes.md` and this plan.

## Step 1: «cada día 1» counts a thing only before a listed word `[inline: worker unavailable]`

Files: `src/brain/read_follow.py`, `src/brain/rules/es.toml`, `tests/test_parse.py`.

Today any word after the 1 makes it a count. Turn the test round: it is a count only before a word listed in
`es.toml` (pastilla, tableta, cápsula, gota, vaso, vez, hora, capítulo, página), in place of `before_a_day`.

| Message                                            | Result                   |
| -------------------------------------------------- | ------------------------ |
| «tomar cada día 1 pastilla a las 8 pm»             | daily, 12-22 20:00       |
| «todos los días 1 pastilla a las 8 pm»             | daily, 12-22 20:00       |
| «pagar cada día 1 del mes a las 9 am»              | no daily repeat, no date |
| «cada día 1 y 15 a las 9 am pagar»                 | no daily repeat, no date |
| «cada día 1 pago la renta»                         | no daily repeat          |
| «cada día 1 pagarle a Ana», «cada día 1 sin falta» | no daily repeat          |
| «pagar los días 1 y 15 de cada mes a las 9 am»     | no date                  |

Test: `bash scripts/pg.sh uv run pytest -q tests/test_read_*.py tests/test_parse.py tests/test_capture_*.py`

## Step 2: The 1 to 31 limit is for «el N» alone `[inline: worker unavailable]`

Files: `src/brain/read_dates.py`, `tests/test_parse.py`.

The limit also reached the rules that name a month and the «del N al N» range, so a later rule reads half of an
impossible date. Those rules take any two digits again. Also two smaller findings of the same check.

| Message                                                    | Result      |
| ---------------------------------------------------------- | ----------- |
| «reunión el 32 de enero a las 8 pm»                        | no date     |
| «reunión el lunes 32 de enero a las 8 pm»                  | no date     |
| «viaje del 5 al 32 de enero»                               | no date     |
| «reunión 15/3/27 a las 8 pm», «reunión 15-3-27 a las 8 pm» | no date     |
| «reunión el 15/13 a las 8 pm»                              | no date     |
| «tomar el 45 a las 8 pm», «ver el 2-45 a las 8 pm»         | 12-22 20:00 |

«no date» means the title is the whole message.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_read_*.py tests/test_parse.py tests/test_capture_*.py`

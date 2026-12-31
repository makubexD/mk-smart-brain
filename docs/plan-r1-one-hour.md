# Plan: «1 hora» means one hour, and two leftovers

Found in the live test of 2026-12-30. Branch: `feat/r1-one-hour`. Invented data only (the repository is public).

## Choices made

| #   | Choice                                                                                                                              |
| --- | ----------------------------------------------------------------------------------------------------------------------------------- |
| D1  | «1 hora» sends in one hour, also during sleep or work (the owner, 2026-12-31). «Más tarde», «Mañana» and «Otra fecha» are unchanged |
| D2  | It stays silent where nothing reminds today: a trip that pauses the item, a waiting item, money held with no date                   |
| D3  | «/hoy» shows no «Hoy» heading when that group comes first, right under the title                                                    |
| D4  | A name found only by the new «que … debe» rule is offered with a button, never saved by itself                                      |

Left as it is: the cat offered as a person, typos in a title, and owed things that are not money (a later release).

## Step 1: «1 hora» is sent in one hour `[inline: design, a migration and timing rules]`

Files: `src/brain/migrations/0023_snooze_exact.sql` (new), `src/brain/follow_up.py`, `src/brain/follow_up_store.py`,
`src/brain/pacing.py`, `src/brain/delivery.py`, `docs/spec-follow-up.md` section 5.

- New column `follow_up.paused_exact boolean NOT NULL DEFAULT false`. The table grants of `0010` cover it.
- `_save_snooze` writes it: true for the choice `hour`, false otherwise. `Snoozed` carries the previous value, so an
  undo puts it back. `clear_pause` sets it false. A standing snooze and `keep` behave as today.
- `pacing.Facts.paused_exact`: a standing exact pause is fired as a clock time (`_settle(paused, paused)`), so sleep,
  work and another person's turn do not move it. A trip that pauses the item still does.
- `delivery`: a due row at the exact pause counts as a clock row, so the sender does not hold it. A row sent later than
  `late_after_minutes` follows the normal rules.

Cases, in `tests/test_follow_up_operations.py` and `tests/test_delivery_due.py`,
with the preset week:

| Case                                                  | Sent at                                      |
| ----------------------------------------------------- | -------------------------------------------- |
| «1 hora» tapped 23:05                                 | 00:05                                        |
| «1 hora» tapped 10:00 of a working day, a `free` item | 11:00                                        |
| «1 hora» tapped 23:05, item urgent                    | 00:05                                        |
| «1 hora» then undo                                    | what it was before, `paused_exact` as before |
| «1 hora», then «Mañana»                               | the next day's first allowed instant         |
| «1 hora» on a waiting item                            | not sent (as today)                          |
| «1 hora» into a trip that pauses the item             | after the trip (as today)                    |
| «1 hora», the sender runs 2 hours late, in sleep      | held by the normal rules                     |
| after the exact message is sent                       | the next one follows the normal rules        |

Test: `bash scripts/pg.sh uv run pytest -q tests/test_follow_up_*.py tests/test_delivery_*.py tests/test_tap_snooze.py
tests/test_messages.py tests/test_layout.py -k "not stuck"`

## Step 2: «/hoy» says «Hoy» once `[inline: user-facing text]`

Files: `src/brain/screen_text.py`, `tests/test_screen_text.py`, `tests/test_screens.py`, `docs/spec-telegram.md`
section 4.

| Groups on the page       | Text                                                       |
| ------------------------ | ---------------------------------------------------------- |
| only «Hoy»               | title, blank line, rows; no heading                        |
| «Hoy», then «También»    | title, blank line, «Hoy» rows, blank line, «También», rows |
| «Vencido», «Hoy»         | both headings, as today                                    |
| page 2 starting in «Hoy» | no heading                                                 |
| empty                    | «Nada para hoy», as today                                  |

Test: `bash scripts/pg.sh uv run pytest -q tests/test_screen_text.py tests/test_screens.py
tests/test_telegram_acceptance.py tests/test_week_settings.py tests/test_api_lists.py`

## Step 3: «que Ana debe traer» offers Ana `[inline: rules for people, a wrongly saved person]`

Files: `src/brain/rules/es.toml`, `src/brain/read_links.py`, `tests/test_parse.py`,
`docs/spec-capture.md` section 8.

A capitalised name between «que» and «debe», «tiene que» or «me tiene que» is offered, with no role. The words go in
`rules/es.toml`. `not_names` and the sentence openers still apply.

| Message                                        | Offered  | Saved without a tap |
| ---------------------------------------------- | -------- | ------------------- |
| comprar pan y que Ana debe traer leche         | Ana      | nobody              |
| la maleta que Ana tiene que darme              | Ana      | nobody              |
| pagar el recibo que Luz debe revisar, 50 soles | Luz      | nobody              |
| recordar que debo llamar                       | nobody   | nobody              |
| creo que Mañana debe llover                    | nobody   | nobody              |
| el informe que Siempre debe salir              | nobody   | nobody              |
| dile que ana debe venir (lower case)           | nobody   | nobody              |
| Nora me debe 40 soles                          | as today | as today            |

Test: `bash scripts/pg.sh uv run pytest -q tests/test_parse*.py tests/test_capture*.py`

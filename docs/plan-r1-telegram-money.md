# Plan: R1 phase 8e, money in Telegram

Phase 8e of `docs/plan-r1.md`. Specs: `docs/spec-ledger.md` (all), `docs/spec-telegram.md` (sections 3 to 5). Branch:
`feat/r1-telegram-money`.

The money record and its entries from an item's view, history and «Anular», paying more than what is left, the usual
amount of a bill, a payment that matches nothing, `/guardado`, and refusing «Pagado» when the balance changed.

Left for 8f: `/ajustes`, the week, trips, the 17 examples and the real-phone tries. Not in this phase: a past date for
an entry typed in the bot, opening an item from `/dinero`, payments by person typed on a view. **Change this here if
you want any of them.**

## Rules for every step

- Claude only: nothing goes to `mk-exec`. Commit trailer: `Route: inline:worker unavailable`.
- Test first. Data is invented; no secrets or personal data in any file (the repository is public).
- Logs and error messages carry ids and codes only: never titles, names, amounts, message text or provider text.
- No `now()`, `current_date` or `current_timestamp` in SQL; Python passes the instant in.
- No test calls the real Telegram: every test uses `tests/fake_bot_api.py`.
- A step runs its own tests only, as `bash scripts/pg.sh uv run pytest -q <paths>`. The whole suite runs at the finish.
- The bot holds no rules: a button calls an operation of `ledger` or `items`, in its `_in` form inside one `as_user`
  (`as_user` does not nest). A change to one item goes through `item_taps.on_item`, so its lock is taken and its sent
  messages are redrawn.
- Every money write goes through `ledger`. A request key starts with `tg:`, never `ledger:`, `fix:`, `rest:`, `undo:`.
- A button on a view has the code `VIEW_ACT`. It carries what to do, never «toggle», so a double tap has one effect.
  A step that adds an action adds its longest form to `tests/test_callbacks.py` (64 bytes, G8).
- An amount in a button is whole cents (16 digits at most).
- Every view tap and answer checks, under the item's lock, that the item is `open` («Deshacer», «Historial» and
  «Anular» aside); otherwise `bot.gone`.
- A module that shows text declares its keys in `brain.texts`, is in `texts.MODULES` and adds the keys to
  `src/brain/text/es.toml` in the same step. Every step's files include `src/brain/texts.py`, `src/brain/text/es.toml`,
  `src/brain/callbacks.py`, `tests/test_callbacks.py` and `tests/test_texts.py` when it needs them.
- A text the bot already has is reused, not copied.
- One migration (step 1). No new role.

## Modules

| Module | Holds |
|---|---|
| `brain/view_money.py` (new) | what a money tap and a money answer do; `view_taps` and `answers` route to it |
| `brain/view_money_text.py` (new) | pure: the `money.*` texts, the money menus and the history |

## Decisions made in this plan

What the specs leave open. **Owner: change any of them here before `/next`.**

| Choice | Value |
|---|---|
| «Pagado» after the balance changed | **refused**, and asked again with the new balance. A reminder says «Queda 200». You then pay 50 from the view, and tap «Pagado» on the old message: nothing is written, it asks again with 150 |
| Payment above what is left | two buttons: «Anotar solo {left}» and, for a debt, «Subir la deuda y anotar {amount}». You owe 100 and type 120: the second raises the debt by 20 and records 120 paid |
| «le pagué 200 a Juan» with no open debt | the message is saved as an item, as today, and offers «Anotar como pagado»: one tap records a debt of 200 to Juan and its payment, and the item is done. «Deshacer» removes the payment only, so the debt stays open |
| A bill with a usual amount | ✓ asks «¿Cuánto fue?» with a button for the usual amount and «Otro monto». The morning-check tick still asks in words |
| Day of an entry typed in the bot | today |
| History | on the view of any item with money, closed ones too. «Anular» on a paid debt opens it again; a dropped item shows its history with no «Anular» |
| `/guardado` «Nuevo…» | asks whose money it is, then opens an item «Dinero de {name}» in your default currency; if you already hold money of that person in it, that item opens. «Guardé» then records the amount |
| «✓ Hecho» on held money | is labelled «Cerrar» |
| `/dinero` | only shows, as today |

## Screens (**owner: check the layout and wording**)

The view gains «Dinero» beside its other buttons. It replaces the buttons:

```
No record:   [Debo] [Me deben] [Lo guardo] [Adelanté]
             [‹ Volver]
A debt:      [Debo] [Pagué]                      (owed: [Me deben] [Me pagaron])
             [Subió] [Bajó] [Me perdonaron]      (owed: [Perdoné])
             [Historial] [Moneda] [Dirección]
             [Quitar dinero]
             [‹ Volver]
Held:        [Guardé] [Devolví]
             [Historial] [Moneda] [Dirección]
             [Quitar dinero]
             [‹ Volver]
Advance:     [Adelanté] [Me devolvieron]
             [Total acordado] [Historial] [Moneda] [Dirección]
             [Quitar dinero]
             [‹ Volver]
A bill:      [Monto habitual] [Historial] [Moneda] [Dirección]
             [Quitar dinero]
             [‹ Volver]
```

«Moneda», «Dirección» and «Quitar dinero» are left out when the ledger would refuse them.

```
Historial: Luz

1. 12 ene · Pagué · 50 soles
2. 3 ene · Debo · 200 soles
   5 ene · Debo · 20 soles (anulado)

[Anular 1] [Anular 2]
[‹ Volver]
```

```
/guardado:  Dinero guardado
            1. Ana: 500 soles
            2. Beto: sin monto

            [1] [2]
            [Nuevo…]
```

## Texts (**owner: check the wording**)

| Key | Text |
|---|---|
| `money.menu` / `money.history` / `money.remove` | `Dinero` / `Historial` / `Quitar dinero` |
| `money.currency` / `money.direction` / `money.total` / `money.usual` | `Moneda` / `Dirección` / `Total acordado` / `Monto habitual` |
| `money.principal_owe` / `_owed` / `_held` / `_advance` | `Debo` / `Me deben` / `Guardé` / `Adelanté` |
| `money.repayment_owe` / `_owed` / `_held` / `_advance` | `Pagué` / `Me pagaron` / `Devolví` / `Me devolvieron` |
| `money.up` / `money.down` / `money.forgiven` / `money.forgave` | `Subió` / `Bajó` / `Me perdonaron` / `Perdoné` |
| `money.history_title` / `money.no_entries` / `money.reversed` | `Historial: {title}` / `Sin movimientos` / `(anulado)` |
| `money.reverse` / `money.cannot_reverse` | `Anular {number}` / `No se puede anular: el saldo quedaría negativo` |
| `money.above` / `money.rest` / `money.raise` / `money.skip` | `Solo queda {left}. ¿Qué hago?` / `Anotar solo {left}` / `Subir la deuda y anotar {amount}` / `No anotar` |
| `money.changed` | `El saldo cambió` |
| `money.unknown` | `No sé cuánto es. Anota primero el monto` |
| `money.refused` | `Ese cambio no se puede hacer` |
| `money.held_open` | `Ya guardas dinero de {name} en «{title}»` |
| `money.usual_line` | `💰 Monto habitual: {sum}` |
| `money.other_amount` | `Otro monto` |
| `money.no_debt` / `money.paid_new` | `No tengo una deuda abierta con {name}` / `Anotar como pagado` |
| `money.close` / `money.new_held` / `money.held_title` | `Cerrar` / `Nuevo…` / `Dinero de {name}` |
| `ask.money_amount` | `¿Cuánto? {what} · «{title}»` |
| `ask.held_name` | `¿De quién es el dinero?` |

## Step 1: what the database needs `[inline: worker unavailable]`

Files: `src/brain/migrations/0017_money_bot.sql` (new), `src/brain/ledger.py`, `src/brain/prompts.py`,
`tests/test_ledger_money.py`, `tests/test_ledger_money_schema.py`, `tests/test_prompts.py`.

- `set_usual_amount(item_id, amount)`: `SECURITY DEFINER`, fixed `search_path`, revoked from `PUBLIC`, granted to
  `app`, as the functions of `0006` to `0008`. It sets or clears (`NULL`) `money.usual_amount`; refused on an item with no
  record, and on an amount the entry rules refuse. Only setting needs a repeating item: clearing works on any item
  with a record, so a change of currency is never refused by it. `set_money` already leaves the column
  alone. `ledger.set_usual_amount` and `_in`; `Balance` gains `usual_amount`. `ledger.set_money_in` clears it when the currency changes, so «50 soles» never becomes «50 dólares».
- `ledger.revision_in(conn, user_id, item_id)`: how many entries the item has. Entries are never removed, so it only
  grows.
- `bot_prompt.kind` also takes `money`; its `subject` is an entry type, `agreed_total` or `usual_amount`.

Cases: set, change, clear; refused on a one-off, without a record, with 0, a negative, three decimals, too large; a
direct `UPDATE` by `app` still fails; another user's item; a change of currency clears the usual amount, any other change keeps it; a bill that stopped repeating changes currency; the revision
after an entry and after its reversal; the new kind saved and read back.

Test: `tests/test_ledger_money.py tests/test_ledger_money_schema.py tests/test_prompts.py tests/test_migrate.py`.

## Step 2: «Pagado» when the balance changed `[inline: worker unavailable]`

Files: `src/brain/ledger.py`, `src/brain/errors.py`, `src/brain/item_taps.py`, `src/brain/view_taps.py`,
`src/brain/view_edit_text.py`, `tests/test_ledger_close.py`, `tests/test_tap_done.py`, `tests/test_tap_check.py`,
`tests/test_view_taps.py`, `tests/test_tap_more.py`, `tests/test_telegram_acceptance.py`.

`ledger.done_in` and `drop_in` take an optional `seen`, the revision the question showed; with `rest` or «forgive» and
a different revision they raise `errors.BalanceChanged`, a `HasBalance` with the balance now. A retry of a tap that
already wrote is still the same request (check the key first). It raises that only while something is still due; with nothing due it stays today's `ValueError`. The buttons carry the revision: `dp:item:count:revision[:outbox]`, the same for `df`, and `xf:item:revision` for `DROP_FORGIVING`. The question is drawn again with `money.changed`. A button without it says `bot.gone`.

Cases: paid and forgiven, from a reminder, a tick and a view, unchanged and changed; drop and forgive changed; an entry reversed since (same amount, still refused); nothing left since the question (`bot.gone`); a double tap has one effect; `callback_data` of the tick form.

Test: `tests/test_ledger_close.py tests/test_tap_done.py tests/test_tap_check.py tests/test_view_taps.py tests/test_tap_more.py tests/test_telegram_acceptance.py tests/test_callbacks.py
tests/test_texts.py`.

## Step 3: the money record on the view `[inline: worker unavailable]`

Files: `src/brain/view_money.py` (new), `src/brain/view_money_text.py` (new), `src/brain/view_taps.py`,
`src/brain/view_edit_text.py`, `src/brain/screens.py`, `src/brain/item_taps.py`, `src/brain/bot.py`,
`tests/test_view_money.py` (new).

«Dinero» on an open view, unless the item repeats from when it is done and has no record. Direction buttons call `ledger.set_money_in` (only `owe` and `owed` on a repeating item); «Moneda» lists the
currencies of the words file and passes the record's other fields, so an advance keeps its agreed total; «Dirección»
lists the directions, and leaving `advance` drops the total (`set_money` refuses one elsewhere). «Quitar dinero» calls `remove_money_in`. `errors.HeldOpen` says `money.held_open` and offers
that item's view; a second counterparty and any other refusal say `money.refused`, nothing changed.

The buttons of the «no record» menu pass no currency (the default of a new record) and say `bot.gone` when a record
already exists, so an old message never rewrites one. `view_money` supplies the value readers of its own actions.
`item_taps.Result` gets a field of its own for a ready-made screen or notice: today `view_taps` takes any follow-up
with buttons for the question about money left and rewraps its buttons. `bot._item_tap` sends the new field, and so
does `swipes._on_item` (step 8).

Cases: each direction; the repeating item's two; currency changed with no entry and with a single principal (rewritten);
an advance with a total keeps it on
a currency change and drops it on a direction change; buttons left out with entries; remove; the held pair taken; two counterparties; a closed item; an old «no record» menu after money was set; another user's id; «Volver» returns to the same list and page.

Test: `tests/test_view_money.py tests/test_view_taps.py tests/test_item_view.py tests/test_callbacks.py
tests/test_texts.py`.

## Step 4: entries from the view `[inline: worker unavailable]`

Files: `src/brain/view_money.py`, `src/brain/view_money_text.py`, `src/brain/answers.py`, `tests/test_view_money.py`,
`tests/test_view_answers.py`.

Each entry button asks `ask.money_amount` (kind `money`, subject the entry type). The buttons offered are exactly the
types `record_entry` accepts for the direction. The answer is read by `read_answers.amount`, recorded with the key
`tg:entry:<prompt id>`, and the view comes as a new message. An answer in another currency, or with no amount, is asked
again. A payment that settles the debt shows the done view with «Deshacer».
A repeating item has no entry buttons: its payment is ✓.

With no live `principal` (the amount missing) only the principal button is offered: the others would leave a balance
that never closes the item, or read the amount as zero.

Cases: each type by direction; settle and «Deshacer»; a write-off to zero; an advance paid above its total; held to zero
stays open; other currency; not a number; the same update twice; the item dropped since; reminders redrawn; no live
`principal`, a live raise with its principal reversed included: only the principal button.

Test: `tests/test_view_money.py tests/test_view_answers.py tests/test_answers.py tests/test_texts.py`.

## Step 5: more than what is left `[inline: worker unavailable]`

Files: `src/brain/ledger.py`, `src/brain/view_money.py`, `src/brain/view_money_text.py`,
`src/brain/answers.py`, `tests/test_ledger_entries.py`, `tests/test_view_money.py`, `tests/test_view_answers.py`.

`errors.AboveBalance` on an answer shows `money.above` with «Anotar solo {left}», «Subir la deuda y anotar {amount}»
(a `repayment` on `owe` or `owed` only) and «No anotar». `ledger.pay_above_in` records `adjustment_up` of the difference and then the
payment in one transaction, with one caller key for both (`<key>:up` and `<key>`). A changed revision says `money.changed` and offers again. With nothing left (`left` 0) there is no «Anotar solo».

The buttons name the item, a one-letter type, the cents and the revision. Their key is `tg:above:<item>:<revision>`,
looked up before the open check and before the revision is compared («Subir la deuda» closes the item). A second tap
answers as already recorded only when the entry's type and amount match the button; otherwise (another offer at the
same revision) it says `money.changed`. If the send of the offer fails and the update comes again, the rebuild finds no
entry with `tg:entry:<prompt id>` and draws the offer again. That rule is for an entry-type subject only:
`agreed_total` and `usual_amount` (step 7) write no entry and draw the view. With no
live `principal` there are no buttons, only `money.unknown`.

Cases: both buttons on a debt; held, advance, `write_off` and `adjustment_down` offer only the rest; a zero balance
(principal 100, up 20, paid 100, the raise reversed): only the raise; an amount missing; the same update twice above the balance; a double tap; a second tap after «Subir la deuda»; two offers at one revision, the other tapped; a stale revision; the raise and payment undone together when the second fails; «Deshacer» after
the settling payment leaves the raise.

Test: `tests/test_ledger_entries.py tests/test_view_money.py tests/test_view_answers.py tests/test_callbacks.py
tests/test_texts.py`.

## Step 6: the same from a confirmed payment `[inline: worker unavailable]`

Files: `src/brain/capture.py`, `src/brain/replies.py`, `src/brain/bot.py`, `tests/test_capture_confirm.py`,
`tests/test_part_taps.py`.

A «Confirmar» above the balance (today only a toast) offers the choices of step 5 under the reply. They name the part, the item, a one-letter choice and the revision; `capture.confirm_part` takes an optional `above` (`rest` or `raise`) and `seen`, so the part ends `confirmed`
and a second «Confirmar» cannot record again. «No anotar» redraws the reply.

A changed revision says `money.changed` and offers again. With the amount missing it says `money.unknown`.

Cases: each choice; a part already confirmed; the balance changed between the offer and the tap; a payment on several
items; a bill never offers it.

Test: `tests/test_capture_confirm.py tests/test_part_taps.py tests/test_replies.py tests/test_callbacks.py
tests/test_texts.py`.

## Step 7: agreed total and usual amount `[inline: worker unavailable]`

Files: `src/brain/view_money.py`, `src/brain/view_money_text.py`, `src/brain/answers.py`, `src/brain/screen_text.py`,
`tests/test_view_money.py`, `tests/test_item_view.py`.

«Total acordado» (advance) and «Monto habitual» (bill) ask an amount (subject `agreed_total`, `usual_amount`); when
one is set the menu offers «Cambiar» and «Quitar». The view of a bill shows `money.usual_line`.

Cases: set, change, remove each; another currency asked again; the view line on and off; an item no longer repeating or
no longer an advance since the question → `bot.gone`.

Test: `tests/test_view_money.py tests/test_item_view.py tests/test_view_answers.py tests/test_callbacks.py
tests/test_texts.py`.

## Step 8: a bill's ✓ with its usual amount `[inline: worker unavailable]`

Files: `src/brain/item_taps.py`, `src/brain/view_taps.py`, `src/brain/view_money.py`, `src/brain/bot.py`,
`src/brain/swipes.py`, `tests/test_tap_done.py`, `tests/test_view_money.py`, `tests/test_swipes.py`.

✓ on a bill with a usual amount, from a reminder or a view, sends «¿Cuánto fue?» with a button for that amount and
«Otro monto» (which asks as today). The amount button names the item, that count and the cents, records an `occurrence_payment` with the key `tg:bill:<item>:<count>`, and says `bot.recorded` with «Deshacer». The count is `line_facts.completion_count` (undone ones and ticks included, so it never falls): with the standing count, paying again after «Deshacer» would reuse the key and record nothing. A count that moved, or a payment `ledger` reports as not new, says `bot.already`. Without a usual amount, and on a tick, nothing changes.

The payment function lives in `item_taps` (the views call it), so `item_taps` does not import `view_money`. A
swipe-reply «hecho» goes the same way and gets the two buttons. «¿Cuánto fue?» and «Anotado» travel in the field of
step 3, which `bot._item_tap` and `swipes._on_item` both send.

Cases: both buttons; a double tap; pay, undo and pay again with the same amount (a second live payment); a swipe-reply «hecho»; a payment made meanwhile; the next occurrence shows; undo; the usual amount changed
since (the button records what it shows); the longest `callback_data`.

Test: `tests/test_tap_done.py tests/test_view_money.py tests/test_swipes.py tests/test_answers_bills.py tests/test_callbacks.py
tests/test_texts.py`.

## Step 9: history and «Anular» `[inline: worker unavailable]`

Files: `src/brain/view_money.py`, `src/brain/view_money_text.py`, `src/brain/view_taps.py`, `src/brain/screens.py`,
`src/brain/screen_text.py`, `src/brain/view_edit_text.py`, `src/brain/ledger.py`, `tests/test_view_money.py`,
`tests/test_item_view.py`, `tests/test_ledger_entries.py`.

«Historial» replaces the message with the entries, newest first, `list_page_size` a page, a reversed one marked and
reversals not listed. Each live one has «Anular {number}», which calls `ledger.reverse_in` with `tg:rev:<entry id>` and
draws the history again. The closed view of an item with money gains «Historial». A reversal that would go below zero
says `money.cannot_reverse`.

On a `done` item «Anular» is offered only when its standing completion's key starts with `ledger:`, which the reversal
undoes. Any other closed item (held money closed with «Cerrar») shows the history without it: «Deshacer» first, or the
money would come back on a closed item that no screen lists. `history_in` orders entries of one instant by type
(reversal, then principal and raise, then the rest) before the id.

Cases (the order of entries of one instant in `tests/test_ledger_entries.py`): empty; two pages with full pages; reverse a payment on a paid debt (opens); the only principal (amount missing);
a bill's payment (the date moves back); a principal under repayments; a dropped item and a closed held item have no «Anular»; raise and payment listed in order; a double tap;
another user's entry; the longest text within Telegram's limit.

Test: `tests/test_view_money.py tests/test_item_view.py tests/test_screens.py tests/test_ledger_entries.py
tests/test_ledger_close.py tests/test_callbacks.py
tests/test_texts.py`.

## Step 10: a payment that matches nothing `[inline: worker unavailable]`

Files: `src/brain/capture.py`, `src/brain/replies.py`, `tests/test_capture_money.py`, `tests/test_capture_confirm.py`,
`tests/test_part_taps.py`.

When `_offer_payment` finds no item for an `owe` or `owed` payment, the message is still saved as an item, and gains an offered part `payment_new`
(amount, direction, currency, name) worded `money.no_debt` with «Anotar como pagado». Confirming it, in one
transaction: the person of that name (found or added) as counterparty, `set_money`, a `principal` and a `repayment` of
the amount, which closes the item; the reply gets the `settled` notice with «Deshacer». Several people of that name:
pick one first, as for a new person.
Any `money`, `amount` or `direction` part the line rules read from the same message is dropped, as for a deposit that
says more, so the reply never holds two money offers.

A `held` or `advance` payment («le devolví 200 a Ana») stays a plain item, as today: those never close by
themselves. The repayment's key is `capture:<part id>` (the `settled` notice looks for it), the principal's
`capture:<part id>:principal`.

Cases: owe and owed, with and without a currency (no other money offer); held and advance offer nothing; a known and a new name; two people of the name; a double tap; the item given money meanwhile; a
repeating item refused; the part removed with ✕; a payment that does match is unchanged.

Test: `tests/test_capture_money.py tests/test_capture_confirm.py tests/test_part_taps.py tests/test_replies.py
tests/test_callbacks.py tests/test_texts.py`.

## Step 11: `/guardado` opens its items `[inline: worker unavailable]`

Files: `src/brain/screens.py`, `src/brain/screen_text.py`, `src/brain/view_taps.py`, `src/brain/view_money_text.py`, `src/brain/view_edit_text.py`, `src/brain/answers.py`, `tests/test_view_answers.py`,
`tests/test_money_screens.py`, `tests/test_screen_text.py`, `tests/test_view_money.py`.

The lines are numbered, `list_page_size` a page, and each number opens the item. A new list code (`g`) makes «‹ Volver»
and `screens.place_in` come back to the page. A held view labels ✓ «Cerrar»; with money left it asks «Devuelto» or «No
cerrar», as today. A «Deshacer» of «Cerrar» refused by `HeldOpen`, or a counterparty change on held money refused by
it, says `money.held_open`.

A typed counterparty name refused by `HeldOpen` is caught in `answers._name_apply` as `bot.gone` today; it says
`money.held_open` instead.

Cases: none, one, two pages; open from page 2 and «Volver»; close at zero and undo; close with a balance; the refused
undo; a settled held item shows 0.

Test: `tests/test_money_screens.py tests/test_screen_text.py tests/test_screens.py tests/test_view_money.py
tests/test_view_answers.py tests/test_callbacks.py tests/test_texts.py`.

## Step 12: `/guardado` «Nuevo…» `[inline: worker unavailable]`

Files: `src/brain/screens.py`, `src/brain/view_money.py`, `src/brain/answers.py`, `src/brain/bot.py`,
`src/brain/callbacks.py`, `tests/test_view_answers.py`, `tests/test_money_screens.py`.

The screen always has «Nuevo…», which asks `ask.held_name` (kind `new_name`, no item, subject `held`). The answer finds
or adds the person as step 7 of 8d does (`lists`, archived restored), then opens their open held item in the default
currency, or creates one with `items.create_in` (request key from the prompt), the counterparty and `set_money`, under
the ledger's pair check. The view comes as a new message, its «Volver» going to `/guardado`. Several people of the
name: pick one.

There is no item yet, so these are not `VIEW_ACT`: two codes in `callbacks.py`, «Nuevo…» and the pick among several
people (prompt id and person id). `bot.tap` routes them straight to `view_money`, not through `screens.CODES`
(`screens` would then import `view_money`, which imports `screens`). The pick runs the same find-or-create with the prompt's key.

Cases: new and known name; an existing held item; one in another currency only; two people; a blank or too long name;
the same update twice → one item.

Test: `tests/test_view_answers.py tests/test_money_screens.py tests/test_callbacks.py tests/test_texts.py`.

## Step 13: the specs `[inline: worker unavailable]`

Files: `docs/spec-telegram.md`, `docs/spec-ledger.md`.

Telegram section 5: «Dinero», «Historial», `/guardado`, and that only `/ajustes` and the week are left for 8f. Section
2: the kind `money`. Sections 3 and 5: the revision on the money buttons and the usual-amount button. Ledger section 4:
«paid» and «forgive» are refused when the balance changed since it was shown; section 5: set usual amount, and what a
payment that matches nothing offers.

Test: none (docs); `tests/test_texts.py` stays green.

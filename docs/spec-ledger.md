# Spec: ledger

Module `ledger` of `docs/spec-roadmap.md`, release R1. Status: **written**. Section 10 records the decisions taken on
2026-12-22.

## 1. Scope

The money on an item: who it is owed to, what was paid and what is left. It covers debts both ways, money held for
someone and advances. Items follow `spec-items.md`; isolation follows `spec-accounts.md` section 3.

Not here: when to remind (`follow-up`), reading amounts from text (`capture`), proof files (`proof`), screens
(`telegram`), currency conversion, bank or card accounts.

## 2. Data

Every table has `id` and `user_id`, left out below. It builds on ADR-06 and `spikes/ledger/`, with `commitment`
replaced by `item`.

| Table | Field | Rule |
|---|---|---|
| `money` | `item_id` | at most one record per item, by composite key |
| | `direction` | `owe`, `owed`, `held`, `advance` |
| | `currency` | ISO 4217 |
| | `agreed_total` | optional, `advance` only |
| | `usual_amount` | optional, repeating items only |
| `ledger_entry` | `item_id` | references `money` |
| | `entry_type` | section 3 |
| | `amount` | `numeric(18,4)`, above zero; shown with two decimals |
| | `currency` | the record's currency when written |
| | `occurred_on` | `date`, may be in the past |
| | `recorded_at` | |
| | `reverses_entry_id` | set on a `reversal`, only there; an entry is reversed at most once |
| | `request_key` | unique per user |

- **An item has money** exactly when it has a `money` record. The amount is **missing** when there is no live entry.
  A live entry is one that is not a reversal and has not been reversed.
- The other side is the item's `counterparty`, which may be missing.
- `item_balance` is a view (`security_invoker`): per item, the currency, the outstanding amount and whether the amount
  is missing. **No balance is stored.**
- Entries are never updated or deleted. A correction is a `reversal`.

**Setting** (roadmap section 2): `default_currency`, used when none is said; default `PEN` (L6).

## 3. Entries

| `entry_type` | Balance | `owe` | `owed` | `held` | `advance` |
|---|---|---|---|---|---|
| `principal` | + | «debo» | «me deben» | «guardé» | «adelanté» |
| `repayment` | − | «pagué» | «me pagaron» | «devolví» | «me devolvieron» |
| `adjustment_up` | + | «subió la deuda» | «subió la deuda» | - | - |
| `adjustment_down` | − | «bajó la deuda» | «bajó la deuda» | - | - |
| `write_off` | − | «me perdonaron» | «perdoné» | - | - |
| `occurrence_payment` | none | «pagué» | «me pagaron» | - | - |
| `reversal` | undoes one entry | «anular» | «anular» | «anular» | «anular» |

A `-` is refused. For `advance` the balance is the money given so far; what is still to pay is `agreed_total` minus
the balance, shown only when a total was given.

- An entry that would take the balance below zero is refused. The user is offered to record only what is left, or to
  raise the debt first.
- A reversal has the same amount and currency as its original. A reversal cannot be reversed.
- Totals are per currency and never converted.

## 4. Closing and reopening

For `owe`, `owed` and `held` items that do not repeat. The first two rows are for `owe` and `owed` only:

| When | Effect |
|---|---|
| an entry leaves the balance at zero, with a live `principal` | the entry is written, then `complete_item`; a notice with undo (I1) |
| an entry leaves the balance above zero on an item closed that way | that completion is undone with `reopen_item` |
| reversals leave no live entry | the item stays `open` with the amount missing; never shown as paid |
| the user taps undo on a completion that an entry caused | the entry is reversed, which reopens the item |
| the user taps done while there is a balance | ask: record the rest as paid, forgive it (`write_off`, not `held`), or «no cerrar» |
| done while the amount is missing | closes as any item, no entry |
| the user taps drop while there is a balance | ask: forgive it (not `held`), drop it anyway, or «no cerrar» |
| «paid» or «forgive», and the entries changed since the balance was shown | refused; asked again with the balance now |
| drop | the entries stay; the item leaves the totals; undo brings both back |

- An item closed by hand is not reopened or completed again by an entry.
- A dropped item takes no entries until it is reopened.
- `advance` never closes by itself. The user taps done when the work or thing is delivered.
- `held` never closes by itself: at zero it stays `open` as a running account, and the user closes it with «Cerrar»
  (done). There is one open `held` item per `counterparty` and currency, and a later deposit is a new `principal` on
  it. `set_money` checks this under a lock on that pair, because no single table holds it.
- The completion's `request_key` is `ledger:` plus the entry's. This links the two, without a column on the
  append-only entry, and keeps a retried entry to one completion.

**Repeating items** (a monthly bill) have no running balance. Each payment is one `occurrence_payment`, allowed only on a repeating item, that completes that
occurrence, and reversing it undoes that completion. `usual_amount` prefills it; it is not summed in totals. No
`principal`, no overpayment check. An item with a live `principal` cannot be made repeating.

## 5. Operations

Each is reachable by command, button, API and tool.

| Operation | Notes |
|---|---|
| set money | add the record, or change direction, currency or agreed total |
| set usual amount | set it on a repeating item, or clear it; a change of currency clears it |
| remove money | only while the item has no entry at all |
| record entry | any type in section 3 |
| reverse entry | |
| balance | for one item, one person or one project |
| history | the entries of an item, reversed ones marked |
| totals | open items by direction and currency; items with a missing amount are listed, not summed |
| closed without proof | entries with no file, once `proof` exists |

- **Direction and currency** can change only while there is no live entry. When the only live entry is one
  `principal`, a wrong currency is fixed in one step: it is reversed, the currency set and it is written again, in one
  transaction. Otherwise the user reverses the entries first.
- **Payment by person** («le pagué 200 a Juan»). The verb gives the direction. Exactly one open money item with that
  `counterparty`, direction and currency (if said) gets the entry. Several: ask which. None: the message is saved as an
  item and, for `owe` and `owed`, offers «Anotar como pagado»: the counterparty, the record, a `principal` and a
  `repayment`, which closes it. An entry understood from free text is recorded only after the user confirms.
- **A retry is not a second payment.** The function locks the `money` row, then looks up `request_key`, and returns the
  entry already written. This order also covers the retry of the payment that settled the debt (Phase 0, finding 1).

## 6. Database rules

- `app` can read `money`, `ledger_entry` and `item_balance`, and write none of them.
- Writes go through `set_money`, `set_usual_amount`, `remove_money`, `record_entry` and `reverse_entry`: `SECURITY DEFINER`, owned by
  `owner`, so forced RLS still applies; fixed `search_path` with `pg_temp` last; `TEMP` revoked from `PUBLIC`.
- A trigger refuses `UPDATE` and `DELETE` on `ledger_entry` for every role.
- The functions require `read committed` and refuse other isolation levels.
- Section 4 also holds against direct calls to the `items` functions:
  - `complete_item` refuses a non-repeating `owe`, `owed` or `held` item with a balance above zero.
  - `reopen_item` refuses a `ledger:` completion while its entry is live, unless the item has a balance above zero.
    Such an undo goes through `reverse_entry`.
  - `reopen_item` refuses to undo «Cerrar» on a `held` item when another is open for the same person and currency, and
    says why.
- The ask before a drop is made by the operation that command, button, API and tool all call. `drop_item` does not
  refuse, since a drop keeps the entries and can be undone.

This closes, for money, the open point in `spec-accounts.md` section 3 about `app` editing `currency` and `kind`.

## 7. Contracts and privacy

| Module | Contract |
|---|---|
| `items` | Done, or undo, on a money item goes through `ledger` when section 4 says so |
| `telegram` | `held` items are listed under «Guardado», apart from pending things |
| `follow-up` | Says whether an item repeats and which occurrence a payment closes: the oldest unpaid. Refuses to make an item with a live `principal` repeat. A `held` or `advance` item with no date is not reminded |
| `capture` | Calls set money and record entry. AI never records an entry without the user's tap |
| `proof` | A file belongs to one `ledger_entry` and can be added later |
| `operations` | Export leaves a locked item's money and entries out unless asked |

- A locked item's amounts are never sent to AI.
- Logs carry `user_id`, item ids and entry ids, never amounts or names.
- The repo is public: tests use invented names and amounts.

## 8. Acceptance

Automated, against a real PostgreSQL. The new tables also pass `accounts` A1 to A6.

| # | Given | Then |
|---|---|---|
| M1 | principal 500, paid 200 and 100 | 200 left, `open` |
| M2 | then 200 more | zero, `done`, one completion |
| M3 | that last payment sent again with its key | the same entry, no overpayment error, one completion |
| M4 | two payments of 300 at once on 500 | one succeeds, one is refused |
| M5 | the same key twice at once, settling the debt | one entry, both calls get it |
| M6 | a payment above the balance | refused, balance unchanged |
| M7 | an entry in another currency, or a `repeatable read` write | refused |
| M8 | the settling payment reversed | `open`, the completion marked undone |
| M9 | an earlier payment reversed on a settled item | `open` again |
| M10 | the only principal reversed | `open`, amount missing |
| M11 | money with no amount | not closed by the ledger, not in totals |
| M12 | `app` | any direct write to `money` or `ledger_entry` fails |
| M13 | any role | update or delete of an entry fails |
| M14 | a live entry | changing direction or currency fails |
| M15 | user B | cannot record or reverse on user A's item |
| M16 | a repeating item paid twice | `open`, two entries, two completions |
| M17 | an advance with a total, paid in full | the rest is zero, still `open` |
| M18 | a dropped item | not in totals, refuses entries |
| M19 | two open debts to one person, same currency | a payment by person asks which |
| M20 | `complete_item` called on a debt with a balance | refused |
| M21 | `reopen_item` called on the completion of a live settling payment | refused |
| M22 | held money returned in full, then a new deposit | the same item, `open` throughout |
| M23 | a repeating bill paid twice | the `owe` totals are unchanged |

Shape check against the roadmap's examples (invented amounts):

| # | Stored as |
|---|---|
| 3 | `owe`, USD, principal 900, `counterparty` the friend; dates on the item |
| 4 | `owe`, USD, principal 150, `counterparty` the relative; the account name in the item's note; the payday trigger is `follow-up` |
| 6 | `held`, PEN, principal 2000; «¿cuánto le guardo?» reads the balance |
| 10 | `advance`, PEN, principal 4000, project "remodelación" |
| 12 | `owed`, PEN, principal 80, `due` month end |

## 9. Boundaries

- **Always:** write through the database functions; compute balances; keep currencies apart.
- **Ask first:** a new direction or entry type; conversion between currencies.
- **Never:** edit or delete an entry; record an entry from AI without a tap; close an advance on an amount.

## 10. Decisions

Taken by the owner on 2026-12-22.

| # | Question | Decision |
|---|---|---|
| L1 | What must an advance answer: how much was given, how much is left, was it delivered? | All three: the sum, an optional agreed total, and done when delivered |
| L2 | Money held: more deposits later, and what at zero? | Deposits add up on one item; at zero it stays open until the user closes it; no reminders without a date |
| L3 | Undo right after the last payment closed a debt | Removes that payment, not only the close |
| L4 | Bills that repeat | No balance; each payment closes one occurrence, also when it is only part of the usual amount |
| L5 | Done or drop while money is still owed | Ask what happens to the money, or do not close. Never close silently |
| L6 | Currency when none is said | Soles (PEN), shown in the reply with one tap to change it |
| L7 | A named account to pay from | Kept as text in the note; no accounts or their balances |

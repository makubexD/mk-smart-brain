# Spec: items

Module `items` of `docs/spec-roadmap.md`, release R1. Status: **written**. Section 10 records the decisions taken on
2026-12-22.

## 1. Scope

The things kept: what an item is, its states and completions, the people in it, categories, projects, links and "also
called" words. Isolation follows `spec-accounts.md` section 3.

There is one kind of item (roadmap Q1). Money, a person, a repeat and proof can each be added at any time.

Not here: amounts and balances (`ledger`), cadence, snooze, repeats and turns (`follow-up`), sleep, work and trips
(`availability`), turning text into fields (`capture`), indexing and ranking (`search`), files (`proof`), screens and
bot wording (`telegram`).

## 2. Data

Every table has `id` and `user_id`, left out below.

| Table | Field | Rule |
|---|---|---|
| `item` | `title` | required, not empty |
| | `note` | free text, optional |
| | `state` | `open`, `done` or `dropped`; section 4 |
| | `closed_at` | set with `done` or `dropped`, cleared on reopen |
| | `category_id`, `project_id` | optional, one of each |
| | `is_private` | the lock mark, default false |
| | `urgent` | "as soon as possible", default false |
| | `proof` | `none` (default), `ask` or `required` |
| | `also_called` | list of words |
| | `source_text` | the message as received, never edited; empty if not made from a message |
| | `source_key` | unique per user; section 5 |
| | `created_at`, `updated_at` | |
| `item_date` | `item_id`, `role` | one date per role: `start`, `due`, `on`; section 3 |
| | `first_day`, `last_day` | `date`; equal for an exact day; empty when `at` is set |
| | `at` | `timestamptz`, only when a clock time was given |
| `person` | `name`, `also_called` | names may repeat |
| | `phone`, `telegram_username` | optional, typed by the user |
| | `note`, `archived_at` | |
| `item_person` | `item_id`, `person_id`, `role` | `counterparty`, `from`, `for`, `with` |
| `category` | `name`, `also_called` | name unique per user, ignoring case |
| `project` | `name`, `also_called`, `archived_at` | name unique per user, ignoring case |
| `item_link` | `item_a`, `item_b` | one "related" kind; stored once per pair, shown on both |
| `completion` | `item_id` | one row each time something was done |
| | `done_on` | `date`, may be in the past (morning check) |
| | `occurrence_on` | which repeat it closes; set by `follow-up`, else empty |
| | `request_key` | unique per user: the Telegram update or tap, or the API idempotency key |
| | `note`, `recorded_at`, `undone_at` | the note can be added or corrected later |

Person roles:

| Role | Meaning | Example |
|---|---|---|
| `counterparty` | the other side of the money | pay a friend |
| `from` | I expect a thing or an answer from them | the suitcase, the study result |
| `for` | it is done for them, or sent to them | flowers, writing to a parent |
| `with` | we do it together, or take turns | the insurer visit, pet care |

The user is not a `person` row. A money item has at most one `counterparty`.

- **Category** says what an item is about (salud, casa). **Project** ties items to one effort (a renovation).
- There is no consent table: the app sends nothing to contacts. The user taps send on a prefilled link (ADR-14).

## 3. Dates

| Role | Meaning |
|---|---|
| `start` | do not remind before this |
| `due` | the deadline |
| `on` | the day the thing happens, or the day asked to be reminded |

- A day is stored as a `date`, so changing time zone (trip mode) does not move it. A loose date is a range: "early
  January" or "February" is `first_day` to `last_day`. `capture` decides which days a phrase means.
- With a clock time, only `at` is stored. Its day is read in the user's current zone.
- An item may have no date.
- "5 days before the trip" is `start` five days before and `on` the trip day.
- Derived, never stored: **overdue** is an open item whose `due` has passed (`last_day`, or `at`) in the user's zone.

## 4. States

| From | Action | To | Effect |
|---|---|---|---|
| `open` | done | `done` | writes a `completion` |
| `open` | done, on a repeating item | `open` | writes a `completion`; `follow-up` sets the next date |
| `open` | drop | `dropped` | kept, not reminded |
| `done` | undo | `open` | the named completion gets `undone_at` |
| `open`, repeating | undo | `open` | the named completion gets `undone_at` |
| `dropped` | undo | `open` | |

- "Cancel" and Q2's "drop" are the same action.
- `complete_item` takes a `request_key`. A repeat returns the completion already written, so a second tap does nothing.
- Undo has no time limit. It names a completion, or the item if dropped. Undoing twice changes nothing.
- Only done or drop closes an item (Q2). Nothing closes it because time passed or a send failed.
- Items are never deleted in R1.

State changes go through functions `complete_item`, `drop_item` and `reopen_item`, so `app` cannot set `state` directly:

- On `item`, `app` can insert and update the content columns only: not `state`, `closed_at`, `source_text` or
  `source_key` (`source_*` can be set on insert), and it cannot delete.
- `app` can read `completion` and update only its `note`.
- The functions are `SECURITY DEFINER`, owned by `owner`, so forced RLS still applies to the current user (unlike the
  pre-login functions of `accounts`). Fixed `search_path` with `pg_temp` last; `TEMP` revoked from `PUBLIC`.

## 5. Operations

Each is reachable by command, button, API and tool.

| Operation | Notes |
|---|---|
| create | saves `source_text` even when nothing is understood: it becomes the title |
| edit | any content field, dates, people, category, project, lock, proof |
| done, drop, undo | section 4 |
| note on a completion | add or correct, at any time |
| list | open items, filtered by category, project, person or date; done and dropped on request |
| link, unlink | two items |
| people, categories, projects | add, rename, edit words, archive or remove |

- **No duplicates.** `source_key` is built from the channel, the message and the item's position in it. The same update
  or a second tap returns the item already made. The same text in a new message is a new item.
- **Linking a person.** Only when the text matches one known name or `also_called` word. Two matches: ask. No match:
  the word stays in the title, and no person is created without a tap, except by capture for a person the item needs
  (`spec-capture.md` section 5).
- **Removing a category** leaves its items uncategorised. People and projects are archived, not removed.
- **Unlinked mentions.** An item's view also lists open items whose title or note names it. Computed, not stored.

## 6. What other modules build on

| Module | Contract |
|---|---|
| `ledger` | No `kind` column. An item has money exactly when `ledger` has a record for it; that record holds the direction (owe, owed, held, advance) and currency, and the amount may still be missing. The other side is the `counterparty`. `ledger` closes an item only through `complete_item`, and makes `complete_item` and `reopen_item` refuse some calls on money items (`spec-ledger.md` section 6) |
| `follow-up` | Reads `state`, `item_date`, `urgent` and the people. Owns cadence, snooze, repeats and turns. Says whether an item repeats, moves `item_date` of a repeating one to the next occurrence and passes `occurrence_on` to `complete_item`. Any `ticker` grant is decided there |
| `capture` | Fills fields through create and edit |
| `proof` | A file belongs to one `completion` (or ledger entry). Money makes `none` behave as `ask` |
| `search` | Reads title, note, names and every `also_called` |
| `operations` | Export leaves locked items out unless asked, with their dates, people links and completions |

## 7. Privacy and safety

- A locked item's text is never sent to AI. Phone numbers and usernames are never sent to AI for any item.
- Locking cannot recall text already sent.
- Logs carry `user_id` and item ids, never titles, notes or names.
- The repo is public: tests use invented names and amounts.

## 8. Acceptance

Automated, against a real PostgreSQL. All new tables also pass `accounts` A1 to A6.

| # | Given | Then |
|---|---|---|
| B1 | user B's person, category or project id | user A cannot attach it to an item, by composite key |
| B2 | `app` | a direct update of `state` or `closed_at`, a delete of an item, or a write to `completion` fails |
| B3 | user B | the three state functions do nothing to user A's item |
| B4 | an open item, done | `done`, one completion |
| B5 | that item, undo | `open`, the completion kept and marked undone |
| B6 | a one-off or repeating item, the same done tap twice | one completion |
| B7 | a repeating item, done on two occurrences | still `open`, two completions |
| B8 | the same source message twice | one item |
| B9 | the same text in two messages | two items |
| B10 | a date-only item, then the zone changes | the same days |
| B11 | a due range "February" | not overdue on the last day, overdue the next, in the user's zone |
| B12 | an item with no date | allowed, never overdue |
| B13 | a link from A to B | visible from both; linking B to A adds nothing; no self-link |
| B14 | a removed category | its items remain, uncategorised |
| B15 | an edit | `source_text` unchanged |
| B16 | two people matching one word | no automatic link |
| B17 | undo tapped twice on a repeating item | one completion undone |
| B18 | `app` | can update a completion's `note`, nothing else on it |

Shape check against the roadmap's examples:

| # | Stored as |
|---|---|
| 1 | `on` late January; the February appointment in the title or note |
| 3 | `start` on payday, `due` the deadline, person `counterparty`, the money in `ledger` |
| 5 | `start` five days before, `on` the trip day, person `from` |
| 7 | `on` range in early January, person `with` |
| 9 | project "remodelación", person `for` |
| 16 | `urgent`, no date |
| 17 | person `from`, no money |

## 9. Boundaries

- **Always:** composite keys on every reference; change state through the three functions.
- **Ask first:** a new state, a new person role, a delete.
- **Never:** close an item on a timer or a failure; edit `source_text`; create a contact without a tap; send a message
  to a contact.

## 10. Decisions

Taken by the owner on 2026-12-22.

| # | Question | Decision |
|---|---|---|
| I1 | When the whole amount is paid, does the item close by itself? | Yes, with a notice and an undo button. Recording the last payment is the "done" of Q2 |
| I2 | How are categories inferred with no AI in R1? | A few starting categories as editable rows, each with its words. No match: no category, one tap to choose |
| I3 | One category per item, or several tags? | One category and one project |
| I4 | Can something typed by mistake be erased for good? | Not in R1: drop only. Comes with account purge (`accounts` P4) |

Left to `availability`: whether an item needs a "needs being in Peru" mark for trip mode.

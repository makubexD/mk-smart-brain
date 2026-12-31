# Spec: delivery

Module `delivery` of `docs/spec-roadmap.md`, release R1. Status: **written**. Section 9 records the decision taken on
2026-12-22. Builds on ADR-07, ADR-08 and ADR-14.

## 1. Scope

Getting what `follow-up` decided to say into the user's chat: the outbox, the send worker, retries, grouping, late
notices, voiding, the channel adapter, and the links for writing to a contact. Isolation follows `spec-accounts.md`
section 3.

Not here: when to remind (`follow-up`, `availability`), bot wording, buttons and replies to commands (`telegram`), the
24-hour window and message budget (`whatsapp`).

A direct answer to something the user just did (a command, a tap) is sent by the adapter at once and is not in the
outbox.

## 2. Data

Every table has `id` and `user_id`, left out below. References between them are composite keys.

| Table | Field | Rule |
|---|---|---|
| `outbox` | `attempt_id` or `daily_check_id` | exactly one; each unique, so one source is queued once |
| | `item_id` | empty for the morning check |
| | `kind` | `reminder`, `ask`, `turn`, `check` |
| | `scheduled_for`, `skipped` | from the attempt; for `check`, the end of sleep |
| | `status` | `pending`, `sent`, `merged`, `void`, `failed` |
| | `tries`, `next_try_at`, `error_code` | no provider text, no titles. `error_code` says the last try of the row failed: a row held for the calendar loses it, and a «wait» answer sets `429` on the rows of the message sent |
| | `delivered_at` | set on each row sent, also when one message carries several |
| | `message_id` | the `sent_message` that carried it; set on `merged` rows too |
| | `stale_at` | set when a sent message has to be edited; the sender clears it |
| `sent_message` | `channel`, `provider_message_id`, `sent_at` | one per chat message; many outbox rows point to it |

No message text is stored: it is built at send time from the item as it is then.

| Role | Grant |
|---|---|
| `ticker` | insert and read `outbox` (as F9) |
| `app` | read and update `outbox`; read, insert and update `sent_message`; neither deletes |

No new role or grant to `ticker`. The worker asks as `ticker` only which users have due pending rows or marked rows,
then does the rest as `app`, one user at a time. Locking rows needs `UPDATE`, which `ticker` does not have. The worker sets `app.user_id` from
the outbox row's `user_id`, through the same transaction-local function as `accounts` section 3: that row is its second
allowed source, beside a resolved identity.

## 3. Sending

For each user with pending rows that are due (`next_try_at` empty or past), in one transaction:

1. Lock them (`FOR UPDATE SKIP LOCKED`). `follow_up` rows are read, never locked.
2. Skip the user if disabled or the identity is blocked; the rows stay pending.
3. Drop to `void` a row whose item is not `open`, is snoozed (`paused_until` ahead), or is outside the user's turn.
   A `check` with nothing left open is void too, and so is an `ask` scheduled before `follow_up.last_response_at`.
4. If the instant is not allowed (a retry that reached sleep), set `next_try_at` to `next_allowed`. A clock time the
   user gave is exempt only while it is not yet late.
5. Several rows of one item become one line: the newest row is sent, the others are `merged`, their count added to the
   late notice. `ask` wins over `reminder`, which wins over `turn`.
6. Send, write `sent_message`, mark the rows `sent`, commit.

Delivery writes nothing on items or follow-up, so a failure never closes, snoozes or counts as ignored. It is
at-least-once: a crash between send and commit repeats that one message. A repeated tap does nothing (`request_key`).

Each message has its own transaction, with a non-waiting lock per user, so two workers send each row once.
`delivered_at` is the instant read before the send, so a tap during it counts as after. A tap during a send waits on the
row locks until the commit.

- All pending rows of an item go in one line when one is due, also those still backing off. Only the sent row of each
  line is checked for the instant.
- A clock time is a `scheduled_for` with the local time of an `at` date of the item. A one-off's clock time is the
  user's own: it goes outside the user's turn too.
- A «1 hora» row (spec-follow-up.md section 5) no more than `late_after_minutes` late goes at its instant, also
  outside the user's turn and for a repeating item.
- A morning check is held only by sleep, and is void after its day.
- A channel says whether a message fits; a group that does not is cut shorter. A morning check is not cut.

**Grouping.** Reminders and turns pending together go in one message, up to `group_max_items` and the channel's text
length, then a next message. It does not wait for more. Each question (`ask`) and the morning check are their own message.

```
1. Arreglar el foco
2. Escribir a mamá

[✓ 1] [Más 1]
[✓ 2] [Más 2]
[Posponer todo]
```

**Late.** Sent more than `late_after_minutes` after `scheduled_for`, the line says so:

```
Arreglar el foco
(atrasado: era para las 09:00; se juntaron 3 avisos)
```

A message held for sleep is not late: `follow-up` schedules it for the first allowed instant. Lateness is measured
from the oldest `scheduled_for` of the line, and the count is its rows plus what each `skipped`.

**Replacing (S1).** When an item is sent again, its earlier lines that still have buttons lose them and point down, so
each item has one live set of buttons. This covers `reminder`, `ask` and `turn` lines. A morning check is left as it is:
its ticks are dated yesterday.

```
Arreglar el foco
↓ recordado más abajo
```

The edit happens after the new message is committed, so a failed send removes nothing. Other items in the old message
keep their lines and buttons; «Posponer todo» covers those and goes when none is left. If an edit fails, the new message
stands and ids and code are logged. A button left behind acts on the item as it is now.

**Edits.** The transaction that changes an item only sets `stale_at` on the latest sent row of the item; the sender
edits after that commit, up to one poll later, so the bot and the API need no channel. The text of each line is derived
then: `below`, `dropped`, `done`, `skipped`, `snoozed` or `live`. A snoozed line says when it comes back, by day and
time and never «hoy» or «mañana» («⏰ Pospuesto · aviso mié 30 dic 18:00»); with no next reminder, «⏰ Pospuesto». Messages go first, then edits. A rejected edit clears
the mark. Any other failure keeps it and ends that user's edits of the pass; after 24 h the mark is cleared and logged.

**Voiding.** Done, snooze and drop set the item's pending rows to `void` in their own transaction, and messages already
sent with a live line for the item are edited: the line is marked, its buttons give way to undo. Skip, a wait and the
other person's turn void the pending row the same way. After a done on a repeating item, a pending
message scheduled from the first day (user's zone) of the occurrence the item now stands on is not voided. A sent one
is not edited either, except a bill's, whose owed dates the payment changes. A line is `done` only if an occurrence
closed since it fired was still the current one on its day. Undoing a snooze does not bring a voided message back: the next
firing reminds. A tap that arrives while the
worker is sending waits for it, so at most one stale message gets out, and it is edited the same way.

## 4. Channels

One interface per channel: `can_send(user)`, `send(user, message)`, `edit(sent_message, message)`. `send` answers:

| Answer | Telegram | Effect |
|---|---|---|
| sent | provider message id | rows `sent` |
| wait | 429 with `retry_after` | `next_try_at` after that time |
| transient | network, 5xx | retry with a doubling delay up to the cap; no limit of tries |
| misconfigured | 401, bad token | rows stay pending; `operations` is alerted |
| blocked | 403, the user blocked the bot | set `blocked_at`; rows stay pending |
| rejected | other 4xx | a group is resent line by line; only a rejected line is `failed`, ids and code logged; the next firing tries again |

- `wait` holds every pending row of the user, and the sender holds the user until then, rows queued meanwhile included.
- `transient`, which an adapter that raises also counts as, ends that user's messages in this pass.
- `misconfigured` leaves rows and marks as they are, records the code and ends the pass.
- A rejected group commits nothing; each line is then checked and sent in a transaction of its own.

After a block or an outage, what piled up goes out as one line per item, grouped, with the late notice.

- **R1:** Telegram only, long polling. Sends to one chat are spaced `send_gap_seconds`.
- **R2:** one channel per message, never both: WhatsApp inside its free window, else Telegram. `can_send` is where the
  `whatsapp` spec puts the window and the budget.
- **A channel that fails or is blocked** (ADR-08): reported on the other channel in R2; in R1 it is an `operations`
  alert.

Limits (Bot API, read 2026-12-22): 1 to 4096 characters of text, so a title is cut at `line_max_chars`;
`callback_data` 1 to 64 bytes, so a button carries an action code and a short id. No limit on button count was found;
`group_max_items` is checked against the real API in `telegram`. No time limit on a bot editing its own message was
found (only deleting is limited, to 48 hours).

## 5. Writing to a contact

The app never sends to a contact (ADR-14). A reminder for an item with a linked person has a button that opens a chat
with the text filled in; the user presses send from their own account. The app cannot know if they did, so the tap
closes nothing.

| The person has | Buttons |
|---|---|
| `phone` | `https://wa.me/<phone>?text=` |
| `telegram_username` | `https://t.me/<username>?text=` |
| both | both |
| neither | `https://wa.me/?text=`, which asks which contact (`t.me/share/url` needs a web address, so it is not used) |

`wa.me` takes the full international number, digits only. A number typed without a country code gets
`default_country_code`; one that still cannot be read counts as no phone.

The text comes from the Spanish text file, by person role, and the user can change it before sending. For a locked item
it is left empty. Roadmap examples 9 and 17.

```
Preguntar el resultado del estudio

[Escribirle] [✓ Hecho] [⏰]
```

## 6. Operations and settings

Operations (command, button, API, tool): list what is pending and what failed, and retry a failed one. A failure of
an item that is done or dropped is not listed; it is listed again if the item is reopened.

| Per-user setting | Default |
|---|---|
| `late_after_minutes` | 15 |
| `group_max_items` | 8 |
| `line_max_chars` | 200 |
| `default_country_code` | 51 |

| Server configuration | Default |
|---|---|
| poll interval | 10 s |
| first retry delay, cap | 1 min, 30 min |
| `send_gap_seconds` | 1 |
| send timeout | 10 s |

| Module | Contract |
|---|---|
| `follow-up` | Writes `outbox` rows with the attempt. Ignored days are read from `delivered_at` |
| `items`, `follow-up` | Done and drop (`items`) and snooze (`follow-up`) call `void_pending(item)` in their transaction |
| `telegram` | Wording, button layout, the adapter; clears `blocked_at` on the user's next message |
| `whatsapp` | A second adapter; the window rule of section 4 |
| `operations` | Alerting when nothing can be sent; export leaves a locked item's rows out unless asked |

Nothing here is sent to AI. Logs carry ids and codes only.

## 7. Acceptance

Automated, against a real PostgreSQL, a fake channel, a fixed clock, invented data. The new tables also pass `accounts`
A1 to A6.

| # | Given | Then |
|---|---|---|
| E1 | three items due at once | one message, a button row each, three `delivered_at` |
| E2 | more than `group_max_items` due | two messages, none lost |
| E3 | done before the send | that line is not sent; the others are |
| E4 | done while the send is in progress | at most that message, then edited |
| E5 | an outage over three firings of one item | one line, marked late, with the count |
| E6 | a retry that reaches sleep | held to the next allowed instant |
| E7 | 429, 5xx, then success | waits as told, backs off, sends once |
| E8 | the user blocks the bot, then writes | nothing while blocked, then one line per item |
| E9 | every send failing | rows keep retrying; no item or follow-up change |
| E10 | a kill after send, before commit | that message again, once |
| E11 | two workers | each row sent once |
| E12 | a morning check with all items done by send time | nothing sent |
| E13 | a person with phone, username, both, neither | the links of section 5; a locked item has no text |
| E14 | `ticker` | cannot update `outbox` or read `sent_message` |
| E15 | «Mantener» or an edit after an `ask` is queued | the question is not sent |
| E16 | a group with one line the channel rejects | the others arrive; only that row is `failed` |
| E17 | an item sent again, its last message in a group and unanswered | only its old line loses its buttons and points down |
| E18 | the edit of the old line fails | the new message stands; rows stay `sent` |
| E19 | a morning check, then a reminder for an item in it | the check keeps its tick |

## 8. Boundaries

- **Always:** check the item again just before sending; keep what could not be sent.
- **Ask first:** a new role or grant, a new channel, storing message text.
- **Never:** message a contact; close or move anything because of a send; an unofficial WhatsApp library.

## 9. Decisions

| # | Question | Decision |
|---|---|---|
| S1 | An item reminds again and the last message is unanswered. What happens to the old one? | **Decided:** its line loses its buttons and points down |

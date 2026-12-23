# Spec: telegram

Module `telegram` of `docs/spec-roadmap.md`, release R1. Status: **draft**; section 9 has the open decisions. Builds on
`accounts`, `items`, `ledger`, `availability`, `follow-up` and `delivery`.

## 1. Scope

The bot as the user sees it: updates in, commands, buttons, wording, settings, and the Telegram adapter behind
`delivery`.

Not here: turning words into fields (`capture`), what an operation does (its module), photos and files (`proof`, R3),
finding by a vague word (`search`, R3), linking WhatsApp (`whatsapp`, R2).

The bot holds no rules of its own: every button and command calls the operation that the API and the tools call.

## 2. Updates

- Long polling, private chats only. The sender is resolved as in `accounts`; a stranger or a disabled user gets nothing.
- An update is confirmed (`getUpdates` offset) only after it is handled, so a crash repeats it. A repeat has one effect
  (`accounts` A14).
- An update from a user clears `blocked_at`.
- An update that fails is retried `update_tries` times, then confirmed, logged by id, and the user is told it was not
  saved. One bad update never stops the rest.
- **Telegram keeps updates for 24 hours at most.** What is sent while the machine is off longer than that is lost. A
  message with no reply from the bot was not saved. `operations` alerts when the bot has been down.

| Table | Field | Rule |
|---|---|---|
| `bot_prompt` | `user_id` | one open question per user; a new one replaces it |
| | `kind`, `item_id`, `expires_at` | «Otra fecha», an amount, a new title |

While a prompt is open, a message that reads as the answer is used as one. Anything else is captured as usual and the
prompt stays until `prompt_minutes` pass or «Cancelar».

## 3. Buttons

- `callback_data` is 1 to 64 bytes: an action code, the short id (the uuid in 22 characters) and, for done, the item's
  completion count and the occurrence shown.
- **Taps repeat safely.** The `request_key` of a done is built from the item and that count: a double tap returns the
  same completion, a button drawn again after an undo has a new count, and an old button answers «Ya estaba hecho» and
  never closes the next occurrence.
- Every tap is answered at once (`answerCallbackQuery`), and the message is edited to show the new state.
- Every done, snooze and drop offers undo.
- A tap on something that no longer applies says so and redraws the line.

```
✓ Arreglar el foco

[Deshacer]
```

«Más» opens the rest without leaving the message:

```
Arreglar el foco

[1 hora] [Más tarde] [Mañana] [Otra fecha]
[Editar] [Dejar] [Volver]
```

«Posponer todo» offers the same snooze choices for every line that still has buttons.

## 4. Capture and reply

Any text that is not a command or an answer goes to `capture`. It is saved first, then the bot replies with what was
understood; each part can be removed with one tap, and there is no confirm step (roadmap section 8). Money read from
free text is the exception: the entry needs a tap (`spec-ledger.md`).

```
Guardado: Pagar la luz
📅 vence vie 15 ene
💰 120 soles (debo)

[Confirmar monto] [✕ Fecha] [✕ Monto] [Editar]
```

A forwarded message is captured the same way; who it was forwarded from is not stored. A photo, voice note or file is
answered «Todavía no guardo archivos», and its caption is captured. Editing an already sent message changes nothing.

## 5. Commands

Telegram allows only lowercase letters, digits and underscores in a command name, so no accents.

| Command | Shows |
|---|---|
| `/hoy` | T2 |
| `/pendientes` | open items, filtered by category, project or person |
| `/hechos` | done and dropped, latest first, with undo |
| `/dinero` | totals by direction and currency, and missing amounts |
| `/guardado` | money held for someone |
| `/horario` | the week (`spec-availability.md` section 5) |
| `/ajustes` | every setting and the time zone; tap one to change it |
| `/ayuda` | what can be written, with examples |

`/start` from a known user shows `/ayuda`. Lists are numbered, `list_page_size` per page; a tap on a number opens the
item: its dates, people, money, note, links, unlinked mentions, pace and next reminder, with the buttons to change
them.

## 6. Texts and settings

All bot text is in one file, `text/es.toml`, keyed by name, with named placeholders. A test fails on a missing key, an
unused key or a placeholder that does not match.

| Per-user setting | Default |
|---|---|
| `list_page_size` | 8 |
| `prompt_minutes` | 30 |

| Server configuration | Default |
|---|---|
| bot token | from the environment or a file |
| long-poll timeout | 30 s |
| `update_tries` | 3 |

## 7. Adapter and contracts

`delivery` section 4 defines `can_send`, `send` and `edit`. In R1 `can_send` is true for a linked identity that is not
blocked. `edit` treats «message is not modified» as done.

| Module | Contract |
|---|---|
| `capture` | Given a message, saves it and returns the parts understood, each removable |
| `delivery` | Calls the adapter; layouts follow its sections 3 and 5 |
| `operations` | Alerting on a bad token and on downtime |

No message text goes to logs; ids and codes only.

## 8. Acceptance and boundaries

Automated, against a real PostgreSQL, a fake Bot API, a fixed clock, invented data. `bot_prompt` also passes `accounts`
A1 to A6.

| # | Given | Then |
|---|---|---|
| G1 | the same message update twice | one item, one reply |
| G2 | done tapped twice; then undo; then done | one completion; undone; one new completion |
| G3 | an old done button on a repeating item | «Ya estaba hecho»; the next occurrence stays open |
| G4 | a crash before the update is confirmed | handled again, one effect |
| G5 | an update that always fails | told it was not saved; later updates are handled |
| G6 | a stranger, a group, a disabled user | no reply, nothing stored |
| G7 | an open date prompt, then an unrelated message | captured as an item; the prompt stays |
| G8 | every button, at the longest ids | `callback_data` within 64 bytes |
| G9 | a tap on a dropped item | says so; nothing changes |
| G10 | a message from a blocked identity | `blocked_at` cleared |

- **Always:** reply to everything a known user sends; offer undo; take text from the file.
- **Ask first:** a new command, storing anything from Telegram beyond what section 2 and `items` name.
- **Never:** answer a stranger; message a contact; put a rule in the adapter.

## 9. Open decisions

| # | Question | Recommended |
|---|---|---|
| T1 | How do you reach the lists from the phone: the command menu only, or buttons always under the text box? | Buttons: «Hoy», «Pendientes», «Dinero», «Ajustes» |
| T2 | What does «Hoy» show? | What is due, overdue or will remind today; the rest is in «Pendientes» |
| T3 | Can you swipe-reply to a reminder with «mañana» or a note? | Yes: a date snoozes, other text is added to the item's note |

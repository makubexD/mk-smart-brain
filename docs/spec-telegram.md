# Spec: telegram

Module `telegram` of `docs/spec-roadmap.md`, release R1. Status: **written**. Section 9 records the decisions taken on 2026-12-22. Builds on
`accounts`, `items`, `ledger`, `availability`, `follow-up` and `delivery`.

## 1. Scope

The bot as the user sees it: updates in, commands, buttons, wording, settings, and the Telegram adapter behind
`delivery`.

Not here: turning words into fields (`capture`), what an operation does (its module), photos and files (`proof`, R3),
finding by a vague word (`search`, R3), linking WhatsApp (`whatsapp`, R2).

The bot holds no rules of its own: every button and command calls the operation that the API and the tools call.

## 2. Updates

- Long polling, private chats only. The sender is resolved as in `accounts`; a stranger or a disabled user gets nothing.
- Updates are handled one at a time, in order. An update is confirmed (`getUpdates` offset) only after it is handled,
  and confirming one confirms all before it. A crash repeats it; a repeat has one effect (`accounts` A14).
- An update from a user clears `blocked_at`.
- **The database or network is down:** nothing is confirmed; the bot backs off and resumes.
- **One update fails on its own** (the sender is known, and it is a bug or bad content): it is tried `update_tries`
  times, then confirmed, logged by id, and the user is told it was not saved. Later updates carry on.
- **Telegram keeps updates for 24 hours at most.** What is sent while the machine is off longer than that is lost. A
  message with no reply from the bot was not saved. `operations` alerts when the bot has been down.

| Table | Field | Rule |
|---|---|---|
| `bot_prompt` | `provider_message_id` | the question the bot asked, or a swipe-reply it acted on (`handled`), unique per user |
| | `kind`, `item_id`, `used_at` | «Otra fecha», an amount, a new title, a note (`note`), the day of one of the item's dates (`date`), the name of a new category, project or person, or of whose money to keep (`new_name`), an amount typed from a view's money buttons (`money`), a setting's value (`setting`), a city or zone (`zone`), new hours (`hours`), days off or worked (`days`), a trip's dates (`trip_days`) |
| | `subject` | what an answer from a view is about, or empty: `view`, a date role, or what a new name is for (`category`, `project`, `person_<role>`, `held`), `keep_or_drop` for a date asked from that message, or what a typed amount is (an entry type, `agreed_total`, `usual_amount`), the setting's key, the block kind of the new hours, or `off` or `work`. A code name, never what the user typed |
| | `part_id`, `sent_message_id`, `outbox_id`, `seen` | what the question is about, and what its button named. For `hours`, `seen` is the weekdays as seven bits, Monday the lowest |
| | `trip_id` | the trip being changed; empty for a new one. Removing the trip removes its questions |
| | `answer_message_id` | the reply that answered it, so a repeat of its update gets its answer again |

Only ids, numbers and code names are stored, never message text.

A question is sent with `ForceReply`, so the next message arrives as a reply to it. Only a reply to a question answers
it; anything else is captured as usual. An answer that cannot be read is asked again. If the reply is closed and the
answer typed plain, it is captured as a new item, which the capture reply lets you drop.

Every question ends with «(o escribe «cancelar»)». The answer «cancelar» closes it: the bot says «Cancelado» and
nothing changes. A reminder whose buttons went when its date was asked gets them back. After the bot's own
keep-or-drop message the question is sent again, unless the item was closed, skipped, kept, moved, snoozed again or,
repeating, reminded again since. «cancelar» that is not a reply
is captured as usual.

## 3. Buttons

- `callback_data` is 1 to 64 bytes: an action code, the short id (the uuid in 22 characters) and, for done and ticks, a
  count.
- **Taps repeat safely.** The count is the item's completions, undone ones included, morning-check ticks left out. The
  `request_key` of a done is the item and that count; of a tick, the check, the item and the count of all completions.
  So a double tap has one effect, a button drawn again after an undo is new, and a tick never blocks today's done.
- A done whose key exists, or whose count is behind, answers «Ya estaba hecho», redraws the line and never closes the
  next occurrence. Count and completion are checked in one transaction, under the item's `follow_up` lock.
- Every tap is answered at once (`answerCallbackQuery`), and the message is edited to show the new state.
- Every done, snooze and drop offers undo.
- A button that settles or forgives a balance, or records an amount above it, carries the revision of the money (how
  many entries the item has). If it changed since, nothing is written and it is asked again with the balance now.
- An amount in a button is whole cents. ✓ on a repeating bill with a usual amount asks «¿Cuánto fue?» with a button for
  that amount and «Otro monto»; the morning-check tick asks in words.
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
💰 120 soles (debo), sin confirmar

[Confirmar monto] [Cambiar moneda]
[✕ Fecha] [✕ Monto] [Editar]
```

A person saved without a tap has «Deshacer: Nora» in place of «✕ Persona»: it unlinks them and archives them if the
message added them and no item has them.

A part that could not be set is said in the first reply, «No pude aplicar: turnos», with its words left in the title. A
reply drawn again after a tap no longer says it.

A project that does not exist yet (`spec-capture.md` section 5) reads «📁 Remodelación del baño (sin crear)», with
«Crear proyecto «Remodelación del baño»». Nothing is created without the tap. The tap links the project of that name,
adding one only when there is none. A name that only private items use is not offered.

A day to be reminded from that was already past when the message was sent reads «… sáb 19 dic (ya pasó)».

Before «Confirmar monto», the money record holds direction and currency and the amount is missing; the amount travels in
the button. A currency that was not said is `default_currency` (L6).

A forwarded message is captured the same way; who it was forwarded from is not stored. A photo, voice note or file is
answered «Todavía no guardo archivos», and its caption is captured. Editing an already sent message changes nothing.

**Replying to a reminder (T3).** A swipe-reply to a reminder acts on its item:

| The reply is | Effect |
|---|---|
| a done word («hecho», «listo», «ya está») | done |
| only a date («mañana», «el viernes») | snoozed to that day, as «Otra fecha» |
| anything else | added to the item's note, shown back |

Each has undo; undoing a note removes the line shown. If the message holds several items, the bot asks «¿Para cuál?»,
replying to the user's message so the tap carries the text and nothing is stored. A reply to a question (section 2) is
its answer. A reply to anything else, the morning check included, is captured as usual.

On a repeating item, a done word or a date replied to a reminder with a newer one below it says `bot.gone` and changes
nothing: the item may have moved on with nothing recorded. Other words still go to the note. A date question left
unanswered until a newer reminder, and «Otra fecha» on a keep-or-drop notice older than one, say the same.

## 5. Commands

Four buttons stay under the text box (T1): «Hoy», «Pendientes», «Dinero» and «Ajustes», which run `/hoy`,
`/pendientes`, `/dinero` and `/ajustes`. A message that is exactly one of those words, spaces around it aside, is not
captured; one that answers a question or a reminder is that answer first. They are sent with `/start`, `/ayuda` and a
command's screen that has no buttons of its own, since a message takes either them or buttons on itself. The command
menu (`setMyCommands`) has every command and is set each time `bot` starts. Whether the buttons stay after a
`ForceReply` question is not documented; it is tried on a real phone. Telegram allows only lowercase letters, digits and
underscores in a command name, so no accents.

| Command | Shows |
|---|---|
| `/hoy` | what is for today (below) |
| `/pendientes` | open items, filtered by category, project or person |
| `/hechos` | done and dropped, latest first, with undo |
| `/dinero` | totals by direction and currency; then the amounts still to be confirmed, each «title (sum)», the items with no amount, and one «Guardo de {name}: {sum}» line per person and currency held, never added to a total |
| `/guardado` | money held for someone; an amount not yet confirmed reads «3000 soles, sin confirmar», also in `/dinero` |
| `/horario` | the week (`spec-availability.md` section 5) |
| `/ajustes` | every setting and the time zone |
| `/ayuda` | what can be written, with examples |

`/start` from a known user and an unknown command show `/ayuda`. Lists are numbered, `list_page_size` per page; a tap
on a number opens the item. A row is its number, marks, date and title: «1. jue 15 ene · Pagar la luz». A title longer
than `list_title_chars` is cut at a whole word and ends with «…»; the item's view has the whole title. The view has its dates, people, money, note, links, unlinked mentions, repeat, pace and next reminder; and, only when set away from the default, urgent, private,
when it reminds, pauses on a trip, what ignoring does, turns and what it waits for.

«Hoy» holds the open items that are overdue; dated today (`on`, any day of an `on` or `due` range, the first day of
`start`); whose next reminder is before the end of today; with a message still queued for today; or reminded today and
not answered since. Money `held` is in neither «Hoy» nor «Pendientes»: it is under `/guardado`.

«Hoy» is shown in groups: «Vencido» (overdue), «Hoy» (dated today) and «También» (the rest). An empty group is not
shown, and the numbers run on. The «Hoy» group has no heading when the page starts with it, as the title says it. It has no «⚠️», and no date under «Hoy».

Lists only show. `/ajustes` and `/horario` also change what they show:

- `/ajustes` numbers the time zone and every setting. A number opens one with its value, its default, «Volver al
  predeterminado» and how to change it: «Sí» and «No», or «Cambiar», which asks for the value. The time zone has a button
  per zone of the known cities and «Otra…», and no default.
- `/horario` changes the hours of sleep, work and lunch for chosen weekdays (saved only on «Guardar»), days off and work
  days, and trips with their review (`spec-availability.md` section 5).

`/guardado` numbers its lines, and a number opens the item. Its «Nuevo…» asks whose money it is (several people of the
name: pick one) and opens the open `held` item of that person in `default_currency`, or creates «Dinero de {name}».

**An item's view** changes the item. A closed one has only «Deshacer», «Volver» and, with money, «Historial».

| Button | Does |
|---|---|
| «✓ Hecho», «Dejar» | done or drop. With money left, the reminder's choices, plus «No cerrar»; `held` money is never forgiven and its ✓ is «Cerrar». A repeating bill asks the amount |
| «Dinero» | the money record (below). Not on an item that repeats from when it is done and has no record |
| «Posponer» | the snooze choices of `spec-follow-up.md` section 5 |
| «Editar» | title, note, category, project, people by role, links, urgent, private, when it reminds, pauses on a trip |
| «Fecha» | «Vence», «Es el», «Empieza»: an empty one asks for the day, one with a date offers «Cambiar» (a clock time keeps its hour, a range its length) or «Quitar» |
| «Avisos» | how often, repeat, what ignoring does, turns, wait for another item |
| «Saltar esta vez» | a repeating item without money |
| «Cambiar turno» | an item with turns |
| «‹ Volver» | from a menu, the view; from the view, its list, filter and page |

- A menu replaces the buttons only. After a change the view is drawn again in the same message, with «Deshacer» after a
  done, snooze or drop. A snooze that reaches `snooze_limit` shows keep, another date or drop there.
- An answer typed to a question asked from a view gets the view as a new message, whose «Volver» goes to the first page
  of «Pendientes».
- A button says what to do (set, add, remove), never «toggle», so a double tap has one effect. A stale tap, or one on a
  closed item other than «Deshacer», says `bot.gone` and changes nothing.
- On a repeating item, the date that repeats has no «Quitar», and no date that would rank above it is offered.
- A money item's counterparty is replaced, never removed. Removing the last «con» person ends the turns.
- The choices of how often, repeat and turns are in `data/presets.toml`.
- Renaming and archiving categories, projects and people has no screen.

**«Dinero»** replaces the buttons:

- With no record: the direction («Debo», «Me deben», «Lo guardo», «Adelanté»; only the first two on a repeating item).
- With one: the entries its direction takes (with no principal, only that one), each asking its amount in words; «Total
  acordado» (advance) and «Monto habitual» (repeating) to set, change or remove; «Moneda», «Dirección» and «Quitar
  dinero» where `spec-ledger.md` allows them; «Historial».
- A payment, a discount or a forgiving above the balance writes nothing and offers «Anotar solo {left}», for a payment
  on a debt «Subir la deuda y anotar {amount}», and «No anotar».

«Historial» shows the entries in pages, newest first, reversed ones marked, on open and closed items. «Anular» reverses
one. A dropped item, or one closed by anything other than an entry, shows no «Anular»: «Deshacer» first.

## 6. Texts and settings

All bot text is in one file, `text/es.toml`, keyed by name, with named placeholders. A test fails on a missing key, an
unused key or a placeholder that does not match.

| Per-user setting | Default |
|---|---|
| `list_page_size` | 8, from 1 to 20 |
| `list_title_chars` | 40, from 10 to 100 |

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

`delivery` leaves `group_max_items` to be checked here. Telegram documents no maximum number of buttons (read
2026-12-22), so it is tried once on the real Bot API: that many lines with their buttons, plus «Posponer todo».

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
| G7 | a date question, then a message that is not a reply to it | captured as an item; a later reply still works |
| G8 | every button, at the longest ids | `callback_data` within 64 bytes |
| G9 | a tap on a dropped item | says so; nothing changes |
| G10 | a message from a blocked identity | `blocked_at` cleared |
| G11 | a morning-check tick, then today's done on a daily item | yesterday and today closed |
| G12 | today's done, then the tick | yesterday and today closed |
| G13 | the database down for 10 minutes | nothing confirmed; each message handled once afterwards |
| G14 | a reply to a reminder: a done word, a date, other text | done; snoozed; added to the note; each can be undone |
| G15 | a reply to a grouped reminder | asks which; only that item changes |
| G16 | a reply to a list, or «Hoy» typed alone | captured; the list opens and nothing is stored |

- **Always:** reply to everything a known user sends; offer undo; take text from the file.
- **Ask first:** a new command, storing anything from Telegram beyond what section 2 and `items` name.
- **Never:** answer a stranger; message a contact; put a rule in the adapter.

## 9. Decisions

| # | Question | Decision |
|---|---|---|
| T1 | How do you reach the lists from the phone? | **Decided:** buttons under the text box, and the command menu |
| T2 | What does «Hoy» show? | **Decided:** overdue, due today or reminding today; the rest is in «Pendientes» |
| T3 | Can you swipe-reply to a reminder? | **Decided:** yes, it acts on the item |

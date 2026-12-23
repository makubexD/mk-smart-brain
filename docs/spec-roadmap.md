# Spec roadmap (capability map)

Status: **module map approved** by the owner on 2026-12-22. Release order (section 4) decided the same day.
Each module gets its own spec, `docs/spec-<id>.md`, then its own plan.

## 1. Product

A second brain used mainly from a phone. Anything can be dropped in: dates, birthdays, bills, tasks with or without a
deadline, money owed either way. It keeps reminding until the thing is done, accepts proof, finds things from a vague
word, and infers categories that the user can edit.

## 2. Decisions this map builds on

Taken by the owner on 2026-12-22. Where they differ from `research/`, these win.

| Decision | Replaces |
|---|---|
| The product is a general second brain; money is one capability | Debt and obligation framing in the research |
| Easy to change, in every module: each tunable value (hours, counts, delays, switches, default currency) is a named per-user setting with a default, changeable from the bot without code; everything the bot says is in one Spanish text file, never inside the code | Fixed numbers in the module specs, which are now defaults |
| Telegram first, WhatsApp right after; ask Meta about the lending rule meanwhile | `09-roadmap.md` (WhatsApp last), the open decision in `HANDOFF.md` |
| Mixed approach: AI only where needed, private items never sent to AI, everything also works by command, button, API and tool | ADR-03 (open) |
| DeepSeek is the application's main AI provider | ADR-03 (open) |
| The same data is visible from WhatsApp and Telegram | - |
| Sleep, work and free hours are easy to set; holiday and leave modes; national holidays of Peru preloaded | - |
| The user sends messages to contacts with one tap | ADR-14 (already recorded) |
| Everything the bot or app says to its users is in Spanish; code is in English | - |
| Screens are a web app (no native app), built in the last release (Q6) | - |
| Runs on an always-on machine at home, built to move to any cloud or VPS; to be re-evaluated with real use (Q7) | - |
| WhatsApp costs nothing: only free service messages inside the 24-hour window (1,000 a month per business number), no paid templates; when the window is closed, reminders go to Telegram. A separate number is still to be arranged, needed by R2 (Q5) | Paid templates in `09-roadmap.md` phase 9 |
| Privacy is decided before any AI call: a lock mark always works, local rules keep plainly private messages away from AI, and when a message is not understood locally the app asks before using AI (Q4) | - |
| Proof (photo, file or note) is asked for, not forced, when an item has money or is marked as needing proof; one tap skips it. A per-item switch makes it required. Its authenticity is not checked (Q3) | - |
| Ignored reminders back off by default: the item's pace on day one, then daily, and on day 8 it asks keep, reschedule or drop. Each item can instead never give up, or escalate. After 3 snoozes (adjustable, not asked for never-give-up items) it asks keep, choose another date, or drop; drop can be undone. Silent during sleep, except a clock time the user gave (`spec-availability.md` D2); only done or cancel closes (Q2) | - |
| One kind of item, with optional money, person, repeat and proof, addable at any time; money still goes to its own append-only ledger (Q1) | The separate `kind` choice at entry in `05-domain-model.md` |

Still valid from the research: Python, PostgreSQL, per-user row-level security, append-only ledger, database ticker
with an outbox, no unofficial WhatsApp library.

## 3. Modules

Ready: the spec can be written now.

| Module id | Responsibility | Depends on | Spec status |
|---|---|---|---|
| `accounts` | Users, linked chat identities, isolation | - | Written: `spec-accounts.md`; P3 to P5 deferred |
| `items` | The things kept: states, people, categories, groups, links | accounts | Written: `spec-items.md` |
| `ledger` | Money owed, owing, held for someone, advances | items; follow-up for repeating bills | Written: `spec-ledger.md` |
| `availability` | Sleep, work, free hours, holidays, leave | accounts | Written: `spec-availability.md` |
| `follow-up` | When to remind: cadence, triggers, turns, snooze | items, availability | Written: `spec-follow-up.md` |
| `delivery` | Outbox, retries, channel adapters | follow-up | Written: `spec-delivery.md` |
| `telegram` | Commands, buttons, settings | delivery, items, ledger | Written: `spec-telegram.md` |
| `whatsapp` | Official Cloud API, free window only, fallback to Telegram | telegram | Ready |
| `proof` | Photos and files that show something was done | items | Ready |
| `search` | Find from a vague word | items | Ready |
| `capture` | Free text to items: rules first (R1), then AI (R3) | items; search for the AI part | Written (rules): `spec-capture.md` |
| `screens` | Web app (PWA) | items, ledger, search | Ready |
| `operations` | Hosting, backups, export | accounts | Draft: `spec-operations.md`; O3 open, O4 defaults to confirm |

## 4. Build order

| Release | Modules | You can then |
|---|---|---|
| R1 | accounts, items, ledger, availability, follow-up, delivery, telegram, capture (rules) | Enter things in plain Spanish (dates, repeats, money) or with buttons, and be reminded until done; no AI |
| R2 | whatsapp | Get and answer reminders on WhatsApp |
| R3 | search, capture (AI fallback), proof | Have harder messages understood, find by a vague word, attach proof |
| R4 | screens | See and edit everything on a screen |

`operations` starts with R1: backups are needed as soon as real data goes in.

## 5. Acceptance set

The owner's 17 example messages, anonymised. Every one must be handled.

| # | Example | Needs | Module |
|---|---|---|---|
| 1 | Call a clinic in late January for a February specialist appointment | Reminder date before the event date | items, follow-up |
| 2 | Finish company invoices before year end; remind in free time | Free-time timing | availability |
| 3 | Pay a friend a sum in dollars before a date; remind from payday | Start reminding on a date | ledger, follow-up |
| 4 | After being paid, send money to a relative from a named account | Trigger on an event | follow-up |
| 5 | Remind 5 days before a trip to get a suitcase that someone owes | Non-money thing owed | items |
| 6 | Money kept for a relative; answer how much on request | Money held for someone | ledger |
| 7 | Go with a partner to the insurer in early January | Loose date window | items |
| 8 | Buy flowers every 15 days | Recurrence | follow-up |
| 9 | Remind a contact to review colours for a renovation | Project grouping; user taps send | items, delivery |
| 10 | Record an advance paid on the renovation | Advance on a project | ledger |
| 11 | Fix a lamp; remind hourly, never during sleep | Hourly cadence, quiet hours | follow-up, availability |
| 12 | Someone owes money, due by month end | Receivable | ledger |
| 13 | Review work objectives, remind daily | Daily cadence | follow-up |
| 14 | Write to a parent at least every 2-3 days | Interval counted from last done | follow-up |
| 15 | Pet care this week is mine, next week the partner's | Alternating turn | follow-up |
| 16 | Buy pet supplies as soon as possible | Urgent, no date | items, follow-up |
| 17 | Ask a contact for the result of a study | Waiting for an answer | items, delivery |

## 6. Open questions

Q1 to Q7 are answered (section 2). Still open, none blocks a spec:

- When friends are added. R1 is the owner only (2026-12-22); invites come later.
- A separate WhatsApp number, needed by R2.
- A public address for the home machine (tunnel and possibly a domain), needed by R2 for WhatsApp.

## 7. Challenges

1. **WhatsApp cannot start after a silent day.** Free messages need your message or tap in the last 24 hours, so
   Telegram must be set up too. The free allowance is shared by everyone using the number.
2. **Meta bans general AI assistants** on the Business Platform. A second brain you talk to is close to that line, so AI
   must stay incidental there, and Meta decides.
3. **R1 without AI reads only what our rules cover.** Settled by putting rule-based `capture` in R1. Title, start versus
   deadline and urgency are not built or measured yet.
4. **Private and searchable conflict.** Private items can only be searched locally (word and fuzzy match plus a small
   local model, accepted; ADR-09). DeepSeek is not zero-retention.
5. **Public multi-user can wait.** Keep the isolation (already tested); leave public signup out until you and a few
   friends use it daily.

## 8. Ideas for the module specs (second research pass)

Sources and evidence: `research/notebook/12-second-pass.md`. Read from code and docs; none tried in our app.

| Module | The spec should include |
|---|---|
| `capture` | Save the raw text first. Reply with what was understood, one tap to remove a wrong part. Title is what was not parsed; quoted text is never parsed. Keep whether a date is start, deadline or reminder. Link only known contacts. AI fallback quotes the message and leaves unknowns empty; several items are reviewed. No duplicates from a second tap. Forwarded messages and photos are accepted (our inference; check the Telegram docs) |
| `availability`, `follow-up` | Trip mode (agreed 2026-12-22): before a trip, a review proposes what pauses (needs being in Peru) and what carries on; the owner corrects it and the correction is remembered. Deadlines inside the trip are never paused silently |
| `items` | "Also called" words the user can edit. Links visible on both sides, with unlinked name mentions. Undo done or cancel |
| `search` | Search text includes person, category and project. Open items first, done ones apart. Words combined with the local MiniLM model (ADR-09), unloaded when idle. A cut-off so it can say "not found", set again as data grows |
| `follow-up` | Snooze 1 hour, this evening or free time, tomorrow. Hold messages during sleep, never drop them. Repeat from date or from done; one occurrence or the series; missed repeats do not pile up. A morning check, only when something from yesterday is still open: tick what was done, dated to yesterday; can be turned off |
| `delivery` | One message for things due together, with "postpone all". Done, snooze or cancel voids queued messages. A late message says so |
| `proof`, `ledger` | Proof belongs to one completion or ledger entry and can be added later. List payments closed without proof |
| `operations` | Readable export leaves private items out unless asked, with everything attached to them, and says what it left out. Backups stay complete |


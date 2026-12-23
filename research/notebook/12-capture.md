# Second pass: CAPTURE

Nothing run, built or installed. Evidence: **code** (read) or **docs**. Probe results below are read off the code, not executed.
Paths are under `../mk-smart-brain-refs/`. New candidates: `chrono` (59d0b2b, 2026-11-03), `Recognizers-Text` (da7edcf, 2026-01-23, sparse).

## Probes C1-C10 (code; "-" = nothing understood)

| # | tududi, language es | Vikunja / Super Productivity | Recognizers (Python) | LLM capture (Kindred, Khoj, Nod, OpenJarvis, OpenUltron) |
|---|---|---|---|---|
| C1 | - (month without day is filtered) | - | late month means 2nd half, not 25-31 | not settled from code |
| C2 | 2027-01-07 (one date; no start/deadline role) | - | not settled | not settled |
| C3 | 2027-01-05 as due, not start | - | not settled | not settled |
| C4 | **wrong**: one-off 2027-01-06 | - | SetParser handles "cada N días" | not settled |
| C5 | - | - | SetParser handles "todos los días" | not settled |
| C6 | - | - | not settled | Kindred: no hourly frequency (code) |
| C7 | **wrong**: one-off 12-25 | - | no "2 o 3" form found | Kindred: no interval (code) |
| C8 | - (correct: no date) | - | - | not settled |
| C9 | - | - | "fin de mes" spec marked unsupported in Python | not settled |
| C10 | **wrong**: 12-27 (today + 5) | - | not settled | not settled |

- tududi: about 3/10 (C2, C3, C8). Cause of the wrong rows: chrono es accepts a bare "15 días" as "in 15 days"
  (`chrono/src/locales/es/parsers/ESTimeUnitWithinFormatParser.ts:6-19`, day marked certain at `chrono/src/results.ts:104-108`),
  and tududi's repeat rules are only English and German (`tududi/backend/modules/inbox/nlpLocales.js:295`). Inferred from the newer chrono clone.
- Vikunja and Super Productivity: date words and "every" are English; SP also needs `@`. Vikunja would keep each line as a plain title.
- Amount and person: no parser read here takes money; people only via `@`/prefix. Title, amount, person for C1-C10 are ours to build.
- Steps to save (code): tududi Telegram = 1 message, saved raw to an inbox, structured later in the web; Vikunja/SP = type + Enter in the app;
  Kindred = record, analyse, review, commit.
- Our spike (`spikes/dates/rules.py`) returns only date or repeat: **no title**, no start-versus-deadline role, no urgent flag for C8.
  So the measured 9/10 says nothing about those. The capture spec has to cover them and test them.

## New candidates

- **chrono (Spanish locale): skip.** No repeat, no "fin de mes", no "antes de" (grep of `chrono/src/locales/es/`, code), and the false
  positive above. dateparser with our rules stays.
- **Microsoft Recognizers-Text: skip as a library.** It has Spanish repeats (`Patterns/Spanish/Spanish-DateTime.yaml:528-544`), but 782 of 831
  Spanish combined-model spec cases are marked unsupported for Python (`Specs/DateTime/Spanish/DateTimeModel.json`, code). SetParser cases are not.
  Its Spanish spec sentences are useful as extra test inputs (MIT per its repository; licence file not checked here).

## Takes

| Idea | Why | Module | Evidence (code) |
|---|---|---|---|
| T1. Save the original text first, parse after; a failed parse or AI call still leaves the item | Nothing is lost, one step | capture, items | `tududi/backend/modules/telegram/telegramPoller.js:449`; `Kindred/backend/app/voice_capture/service.py:63` |
| T2. Reply with what was understood; each date, repeat or person can be removed in one tap, and the phrase goes back into the title | Wrong guesses are cheap to fix | capture, telegram | `tududi/frontend/components/Inbox/InboxSelectedChips.tsx:218-221`, `QuickCaptureInput.tsx:3015-3024`; `super-productivity/src/app/features/tasks/add-task-bar/add-task-bar-parser.service.ts:585` |
| T3. Parser returns the matched text spans, so the title is the line minus what was used, including lead words ("antes del", "desde el") | Clean titles, and T2 works | capture | `tududi/backend/modules/inbox/nlpParsers.js:305-319,374-388`; Spanish lead words are missing there (`nlpLocales.js:102-107`) |
| T4. Keep the role of a date: start reminding / deadline / reminder day. "desde" = start, "antes de", "a más tardar" = deadline | C2, C3, C10, examples 1 and 3 need it | capture, items, follow-up | `super-productivity/src/app/features/tasks/short-syntax.ts:75-76` (`@` schedule, `!` deadline); `tududi/backend/modules/inbox/inboxProcessingService.js:389-395` (reminder apart from due) |
| T5. Quoted text is never parsed; if nothing but parsed words remains, keep the line as the title | Escape hatch, no settings | capture | `vikunja/frontend/src/modules/quickAddMagic/quickAddMagic.ts:25-33`; `vikunja/frontend/src/composables/useQuickAddTask.ts:93-94` |
| T6. Guard against noise: mask URLs and money before dates; "en la mañana" is not tomorrow; no match inside a word or of 3 letters or less. Add these as tests | Fewer wrong dates | capture | `tududi/backend/modules/inbox/nlpParsers.js:64-75`; `nlpLocales.js:57-99` |
| T7. Link a person only when the name matches a known contact (plus aliases such as "mamá"); otherwise leave it in the title | No junk contacts, no AI | capture, items | `tududi/backend/modules/inbox/inboxProcessingService.js:352-353,383-388`. Matching without `@` is our extension |
| T8. In the already allowed AI fallback: every field must quote an exact piece of the message, ids only from those supplied, unknown stays null with a short warning, never a default time | Stops invented dates and people at no extra call | capture | `Kindred/backend/app/voice_capture/analysis.py:53-79,111` |
| T9. The same AI call may return a list of items, each kept or skipped before saving | "X and also Y" in one message | capture, telegram | `Kindred/backend/app/voice_capture/schemas.py` (`VoiceProposal.actions`); `frontend/src/components/VoiceRecorder/VoiceReviewModal.tsx:750-790` |
| T10. Confirm is idempotent: a second tap or a redelivered update creates nothing new | No duplicates on a bad phone connection | capture, telegram | `Kindred/backend/app/voice_capture/service.py:216,241` |

Notes:
- T2 with T1: save at once and offer correction; do not require a confirm step for rule-parsed items. T9 (AI proposals) does need the review.
- Do not copy tududi's 30-second same-text dedup (`telegramPoller.js:271-297`): it drops a legitimate repeat. Use the message id.
- Kindred's AI path sends contact data to the model; under Q4 private items and contacts stay out. Kindred is Elastic License: ideas only.
- Weighed and skipped: one message with several lines becoming several items (`vikunja/frontend/src/components/tasks/AddTask.vue:141`), as a
  multi-line note would be split by mistake; prefix syntax (`@ # +`), as it is more to learn on a phone.

## All 21 first-pass projects

| Project | Verdict for capture | How checked |
|---|---|---|
| Vikunja | take T5; parser itself skip (English only) | read `modules/quickAddMagic/` (code) |
| Super Productivity | take T2, T4; parser skip (`@`, English repeats; es dates only) | read `short-syntax*.ts`, add-task-bar (code) |
| tududi | take T1, T2, T3, T6, T7 | read `modules/inbox/`, Telegram poller (code) |
| Kindred | take T1, T8, T9, T10 | read `voice_capture/`, review modal (code) |
| Nod | skip: schedules are made by the assistant as cron (`src/server/schedules.ts:368-376`); needs an LLM, no Spanish rules | grep, read validation (code); notebook 02 |
| Khoj | skip: LLM turns a request into cron (`processor/conversation/prompts.py:1033-1095`); `dateparser` only filters search dates | code |
| OpenJarvis | skip: scheduler runs LLM prompts; no capture parser | term grep (code); notebook 01 |
| OpenUltron | skip: LLM tool `set_reminder` with an exact time or minutes (`server/assistant_tools.py:98-99`) | code |
| n8n | skip: does not touch capture (workflow engine; only `dayjs`, `rrule`) | manifest and filename search (code); not read in depth |
| Donetick | skip: no text parser in the backend; its web front end is a separate repository not cloned, so **not settled** | term grep of Go code (code) |
| Monica | skip: does not touch capture (form-based reminders, no date library) | manifest, filename and term search (code); notebook 05 |
| Memos | skip: takes `#tags` out of text (`markdown/markdown.go:172`), no dates or tasks | code; notebook 06 |
| Logseq | skip: English `chrono` `parseDate` for date picking and templates (`src/main/frontend/date.cljs:22-25`) | code |
| AppFlowy | skip: `date_time_parser` for inline date references (`frontend/rust-lib/flowy-date/src/event_handler.rs`), English by library | code; language inferred |
| AppFlowy-Cloud | skip: does not touch capture | manifest and filename search (code) |
| AFFiNE | skip: does not touch capture (date libraries for display) | manifest, filename and term search (code) |
| SiYuan | skip: does not touch capture (`dateparse` reads stored timestamps) | grep of call sites (code) |
| Letta | skip: does not touch capture (LLM agent memory) | manifest search (code); notebook 06 |
| Personal Management System | skip: does not touch capture (forms) | term grep (code); notebook 08 |
| Dotstell | skip: no task or date parsing from text; AI title and tag helpers would be extra AI calls | route list and grep (code) |
| offPIM | skip: does not touch capture (forms) | filename and term grep (code) |

## Open

- LLM capture quality in Spanish cannot be settled from code. It needs a run with the DeepSeek fallback on C1-C10, later.
- No take needs one of the first-pass apps to be started.

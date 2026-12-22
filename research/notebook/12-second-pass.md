# Second pass: raw results

Method and thresholds: `research/12-second-pass-method.md`. All data invented. Run 2026-12-22.

## Spanish dates (run; `spikes/dates/`)

| Arm | C1-C10 | Held-out H1-H10 |
|---|---|---|
| `dateparser` 1.5.1 alone | 3 | 1 |
| `dateparser` with our rules | 9 | 10 |
| Duckling (`rasa/duckling`, locale `es_ES`) | 3 | 4 |

Duckling idles at about 30 MiB (244 MB image).

**Verdict: keep `dateparser` with our own rules.** Duckling solves 6 fewer of C1-C10; it needed 3 more.

- Duckling returned no repeat for any line: at best a duration ("15 días"). It also missed "a fin de mes" and "antes de
  fin de año".
- Our one miss is C1: "fines de enero" became 21-31, expected 25-31.
- Most of the work is our rules, not the library. The rules were written knowing C1-C10 and by the author of the
  held-out lines, so 10 of 10 is optimistic. Real input will find gaps.

## Private search (run; `spikes/search/`)

| Query | PostgreSQL | `multilingual-e5-small` |
|---|---|---|
| maleta | hit | hit |
| dermatólogo | miss | miss |
| gastro | miss | hit |
| ahorros de mi familia | hit | hit |
| lámpara | miss | miss |
| plata que me deben | hit | hit |
| la obra del depa | hit | hit |
| mascota | miss | hit |
| calor en la casa | miss | hit |
| regalo | miss | miss |
| **Total** | **4** | **7** |

The model arm peaked at 949 MiB resident (limit 1024) and answered in about 5 ms per query after loading.

**Verdict by the fixed rule: take the local model.** It finds 3 more, inside the memory and time limits. The margins are
thin:

- 3 more is exactly the threshold, and 949 MiB is 93% of the limit.
- The model arm has no cut-off, so it always returns three of 15 notes. Some hits can be luck, and it cannot say
  "nothing found". The PostgreSQL arm returned nothing for three queries.
- Not tried: a quantized model (less memory), a cut-off, or both arms combined.
- This changes ADR-09 ("vectors only if recall on real data proves insufficient"), so it goes to the owner before the
  roadmap changes.

## Reading code and docs (nothing run)

Per-project lines, probe answers and file:line evidence are in `12-capture.md`, `12-search.md`, `12-nag.md`,
`12-proof-links.md` and `12-closed.md`. Subagents wrote them; a sample of about 15 code citations was opened again and
held. One is weaker than reported: Monica's restore action undoes a move on a board, not a "done", so it only loosely
supports undo. Claims from docs were not rechecked.

## Take / skip

| Take | From | Module |
|---|---|---|
| Save the original text first, parse after | tududi, Kindred | capture |
| Reply with what was understood; one tap removes a wrong date, repeat or person | tududi, Super Productivity, Todoist | capture, telegram |
| Title is the line minus what was parsed; quoted text is never parsed | tududi, Vikunja | capture |
| Keep what a date means: start reminding, deadline or reminder day | Super Productivity, tududi | capture, items, follow-up |
| A person is linked only when the name matches a known contact or alias | tududi | capture, items |
| AI fallback quotes the message, leaves unknowns empty; may return several items to review | Kindred | capture |
| A second tap or a redelivered message creates nothing new | Kindred | capture, telegram |
| Forward any message or photo to the bot as an item or as proof | own inference | capture, proof |
| Word and meaning ranks combined, a floor so it can say "not found", words alone when it is down | Logseq, AFFiNE, basic-memory, Memos | search |
| Search text includes person, category, project; user-editable "also called" words | Monica, SiYuan, Logseq, Obsidian | items, search |
| Open items first; done ones found too, shown apart | Super Productivity, Todoist | search |
| Related items shown on both sides, plus name mentions not yet linked | Vikunja, Obsidian | items |
| One message for things due together, with "postpone all" | tududi, Vikunja, Monica, Due | delivery, telegram |
| One-tap snooze: 1 hour, this evening or free time, tomorrow; editable | Tasks, Super Productivity, Due | follow-up, telegram |
| Undo done, cancel or snooze | Due, Todoist, Monica (weak) | items, telegram |
| Done, snooze or cancel voids queued messages | Monica | delivery |
| A message due during sleep waits until wake-up, never dropped | Monica, Nod, Tasks | follow-up |
| A late message says when it was due and how many were skipped | Nod | delivery |
| Per item: repeat from the date or from done; one occurrence or the series; missed repeats never pile up | Todoist | follow-up |
| Proof belongs to one completion or ledger entry; can be added later | LubeLogger, donetick, tududi | proof |
| List what was closed without proof, payments first | Firefly III | proof, ledger |
| Readable export leaves private items out unless asked, with their history, files and links; backup stays complete | Trilium, Monica, Logseq, Joplin | operations |
| Export says what it left out; holds done items; proof files named by date and item with a CSV index | Joplin, LubeLogger, Dotstell | operations |

| Skip | Reason |
|---|---|
| chrono, Recognizers-Text, Duckling | No gain over `dateparser` with our rules |
| Reranker, query expansion by AI, another search service | More memory, an extra AI call or another service |
| Prefix syntax (`@ # +`), search operators, many link types | More to learn on a phone |
| Voice transcription, full-screen alarm, widgets, deep links | Extra AI call or needs a native app |
| Fixed reminder cap, snooze moving the due date | Against Q2, or loses the real deadline |
| Points and game mechanics | Not asked for |

## Waiting for the owner

Accepted on 2026-12-22: a morning "what did you finish yesterday?" message (from Habitica), sent only when something
from yesterday is still open.

- Challenge to Q2: after several snoozes (3 is our guess) ask keep, reschedule or drop. Q2 asks only when reminders are
  ignored, so endless snoozing never triggers it. Kindred only counts snoozes.
- Note on Q2 "or escalate": no project read escalates an ignored item, so there is no model to copy.

## Release order: accepted by the owner on 2026-12-22

Split `capture` in two. The rules part (dates, repeats and money in plain Spanish, the reply that shows what was
understood, one-tap fix) joins R1. It needs no AI and no `search`: linking a known contact is an exact lookup. The AI
fallback stays in R3 with `search`. `whatsapp` stays R2.

Why: parsing with `dateparser` and our rules needs no extra service, and it answers roadmap challenge 3 (R1 would mean
typing commands). The limit: 9 of 10 covers dates and repeats only. Title, date role and urgency were not built or
measured, so R1 grows by that work.

## Search follow-up (run; `spikes/search/followup.py`, raw results in `followup.json`)

Hits are out of 10; "not found" is out of 5 queries that match nothing. Held out = queries not used to set the cut-off.

| Arm | Held-out hits, combined | Held-out "not found" | Resident MiB | Peak MiB | Load s |
|---|---|---|---|---|---|
| words only | 1 | 5 | - | - | - |
| e5 | 5 | 3 | 826 | 903 | 2.4 |
| e5, low memory | 5 | 3 | 821 | 903 | 2.3 |
| e5 int8 | 5 | 4 | 517 | 527 | (download) |
| e5 int8, low memory | 4 | 5 | 486 | 500 | 1.5 |
| MiniLM int8 | 7 | 3 | 532 | 532 | (download) |
| **MiniLM int8, low memory** | **7** | **4** | **486** | **499** | **1.5** |

**By the fixed rule: MiniLM int8, low memory. Accepted by the owner on 2026-12-22 (ADR-09).**

- Of the 486 MiB, 77 is Python with its libraries and about 400 is the loaded model. Notes add little: 384 numbers each
  (about 1.5 KB), so 10,000 notes are about 15 MB. Processing notes in chunks limits the peak, not the loaded model.
- Loading only when needed frees the memory between searches and costs about 1.5 s on the first one (files already on
  disk). Not built or tested as a service.
- The cut-off costs hits: MiniLM without it finds 9 held-out queries, with it 8, combined with words 7. It was set on
  15 notes; with more notes it needs setting again.
- int8 models gave slightly different scores when notes were processed in batches, so process one text at a time.
- One person wrote the notes and the held-out queries, so the hit counts are optimistic.

# Closed apps: public docs (read 2026-12-22)

`docs` = vendor page read; `code` = Habitica public source; `snippet` = docs seen only as a search summary.
Habitica's wiki (Fandom) and Due's blog index refused the fetcher (403), so no claim rests on a fetched page from them.

## Sources
- T1 https://www.todoist.com/help/todoist/features/schedule-a-date-and-time-for-your-todoist-tasks-q7VobO
- T2 https://www.todoist.com/help/todoist/features/introduction-to-recurring-dates-YUYVJJAV
- T3 https://www.todoist.com/help/account-and-billing/account/change-languages-in-todoist-EJZMow
- T4 https://www.todoist.com/help/todoist/todoist-and-ai/dictate-to-add-tasks-with-ramble-P1Raq7vVF
- T5 https://www.todoist.com/help/todoist/features/introduction-to-reminders-9PezfU
- T6 https://www.todoist.com/help/todoist/features/introduction-to-search-fAfiDSAp , .../introduction-to-filters-V98wIH
- T7 https://www.todoist.com/help/account-and-billing/security/download-or-restore-backups-in-todoist-ywaJeQbN
- T8 https://www.todoist.com/help/account-and-billing/security/import-or-export-a-project-as-a-csv-file-in-todoist-YC8YvN
- T9 https://www.todoist.com/help/todoist/features/view-completed-tasks-in-todoist-J19h2s
- D1 https://apps.apple.com/us/app/due-reminders-timers/id390017969
- D2 https://www.dueapp.com/developer.html ; D3 https://www.dueapp.com/localization/es/
- H1 https://github.com/HabitRPG/habitica/blob/develop/website/server/models/task.js
- H2 https://github.com/HabitRPG/habitica/blob/develop/website/server/controllers/top-level/dataexport.js
- H3 https://github.com/HabitRPG/habitica/tree/develop/website/common/locales (tasks.json, faq.json)
- H4 https://habitica.fandom.com/wiki/Dailies (snippet)
- O1 https://obsidian.md/help/plugins/search ; O2 .../plugins/quick-switcher ; O3 .../aliases ; O4 .../plugins/backlinks
- O5 https://obsidian.md/help/quick-capture ; O6 .../share-sheet ; O7 .../uri ; O8 .../data-storage ; O9 .../attachments

## Findings by area
| App | Area | Finding | Level |
|---|---|---|---|
| Todoist | capture | Spanish is an app language; date recognition follows it, one language at a time. Recognised date is highlighted, tap to undo | docs T3, T1 |
| Todoist | capture | `every` (from date) vs `every!` (from completion); start/end dates; late completion jumps to a future date | docs T2 |
| Todoist | capture | Ramble voice (Spanish included) is AI with preview; 10 sessions a month on free | docs T4 |
| Todoist | search | Tasks, comments, labels; completed tasks by a separate option. Typo or meaning match: docs do not say | docs T6 |
| Todoist | nag | Recurring reminders, snooze interval on mobile, urgent full-screen alarm. No repeat-until-done documented | docs T5 |
| Todoist | proof | Files and comments on tasks. Proof tied to one completion: docs do not say | docs T8 |
| Todoist | export | CSV per project, no completed tasks. Paid daily backups: links to files, no completed tasks. Choosing items: not said | docs T7, T8 |
| Todoist | links | Linking one task to another: not found in the pages read | - |
| Due | capture | Natural date parsing; app in Spanish. Spanish date parsing: docs do not say | docs D1, D3 |
| Due | nag | Auto Snooze 1-60 min per reminder until done or rescheduled; 5 repeats by default, max 10 unless you open or act | docs D1 |
| Due | nag | Fixed +1h/+3h/+1d buttons on the notification; multi-select snooze, postpone, complete | docs D3, D1 |
| Due | export | Restore individual reminders from a backup; no account, iCloud/Dropbox sync. Export format: docs do not say | docs D1 |
| Due | search, proof, links | URL scheme has `/search`; matching rules, proof and links: docs do not say | docs D2 |
| Habitica | capture | Spanish locales (es, es_419). Natural-language dates: docs do not say | code H3 |
| Habitica | nag | Reminders are set times per task. Next day it asks which Dailies you did yesterday before penalising | code H1, H3; snippet H4 |
| Habitica | proof, links, search | Notes, checklist, tags. Proof, links and vague search: not found | code H3 |
| Habitica | export | History CSV covers habits and dailies only, not to-dos | code H2 |
| Obsidian | capture | Lock-screen quick capture (iOS 26+, Android), voice transcription, share sheet into daily or chosen note | docs O5, O6 |
| Obsidian | search | Words, operators, regex; switcher matches letters in order and aliases. Meaning match: not documented | docs O1, O2 |
| Obsidian | links | Wikilinks, aliases, backlinks plus "unlinked mentions" of a name | docs O3, O4 |
| Obsidian | proof, nag | Attachments embed in notes. No completion proof or reminders in the pages read | docs O9 |
| Obsidian | export | Plain Markdown files in a folder; attachments are ordinary files | docs O8, O9 |

## Verdicts
| Idea (from) | Verdict | Reason | Module |
|---|---|---|---|
| Reply shows the understood date and repeat; one tap fixes or removes it (Todoist) | take | Catches parse errors with no AI | capture, telegram |
| Per item: repeat from the date or from done (Todoist) | take | Design only names "from done" for one example | follow-up |
| Change this occurrence only, or the series (Todoist) | take | Postponing must not move the schedule | follow-up, telegram |
| Missed repeats never pile up; next one is in the future (Todoist) | take | One open reminder per item | follow-up |
| Snooze buttons +1h, +3h, +1d, editable (Due) | take | One tap, no typing | telegram |
| One overdue list with select or "postpone all" (Due) | take | Avoids one message per item | telegram |
| Morning question "what did you do yesterday?", dated to yesterday (Habitica) | take | Fixes false overdue and wrong intervals | follow-up, telegram |
| Undo done or cancel, restore one item (Due, Todoist) | take | A mistaken tap is recoverable | items, telegram |
| Aliases for items and people, searched (Obsidian) | take | Improves vague search locally, e.g. "depa" | items, search |
| Show related items both ways, plus unlinked name mentions (Obsidian) | take | Links without the user making them | items, search |
| Forward or share any message or photo to the bot as item or proof (inspired by Obsidian share sheet; Telegram behaviour not checked) | take | Less typing | capture, proof |
| Search done items and notes too, marked as done (Todoist) | take | "Did I pay that?" | search |
| Export holds history, done items and files; one group or all (gap in Todoist, Habitica) | take | More than both | operations |
| Per-item short nag interval (Due) | skip | Already: item's pace, never give up, escalate | follow-up |
| "N days before" and vague month words (Todoist) | skip | Already in C1/C10; its "mid" is one fixed day | capture |
| Start date and end date of a repeat (Todoist) | skip | Start is already needed (example 3); no example needs an end | follow-up |
| Full-screen urgent alarm, lock-screen widgets (Todoist, Obsidian) | skip | Needs a native app | delivery |
| Voice capture, Ramble (Obsidian, Todoist) | skip | Server transcription is an extra AI call; phone dictation already types | capture |
| URL scheme or deep links (Due, Obsidian) | skip | No native app; screens come last | screens |
| Regex and search operators (Obsidian) | skip | Too much for phone use | search |
| Points, damage, challenges (Habitica) | skip | Not asked; adds upkeep; no proof function found | - |
| Holiday pause (Habitica "Pause Damage", code H3) | skip | Holiday and leave modes already decided | availability |
| Markdown file as storage (Obsidian) | skip | PostgreSQL decided; covered by export | operations |

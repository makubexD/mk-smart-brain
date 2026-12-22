# Second pass: nagging (probe G)

Read only; nothing run, built or installed. Paths are under `../mk-smart-brain-refs`. Evidence is `code` unless marked. "First pass ran it" refers to notebooks 03 and 04.
New candidates: `tasks` (tasks/tasks, 90fe1fd, GPL-3.0: ideas only) and `ha-core` (home-assistant/core, 454105a, sparse: `components/alert`).

## Takes (none needs a paid service or an AI call)

| # | Idea | Why it beats the roadmap design | Module | Evidence |
|---|---|---|---|---|
| T1 | One message for everything due at the same time, with a button row per item | Less noise on a phone; spends fewer of the 1,000 free WhatsApp messages. Roadmap says nothing on grouping | delivery, telegram | `tududi/backend/modules/tasks/dueTaskService.js:183`, `:203`; `vikunja/pkg/models/task_overdue_reminder.go:154`, `:298`; `monica/app/Actions/SendNotificationDigest.php:21` |
| T2 | One-tap snooze choices on each reminder: 1 h, this free time / evening, tomorrow morning; "all" on a grouped one | No typing; choices follow the user's own hours (availability) and drop those already past | follow-up, telegram | `tasks/kmp/src/commonMain/kotlin/org/tasks/reminders/SnoozeOptions.kt:39-69`; `super-productivity/src/app/features/reminder/reminder.module.ts:353-363`; `.../dialog-view-task-reminders.component.html:58,127,135,377` |
| T3 | Undo button after Done, Cancel or Snooze | Only done/cancel closes, so one wrong tap silently ends the nagging | follow-up, telegram, items | `monica/app/Actions/RestoreContactKeepInTouch.php:21-38` (restores rhythm, start day, snooze) |
| T4 | Done, snooze and cancel also void queued, unsent messages of that item | Avoids "pay it" arriving after "paid". ADR-07/08 write outbox rows ahead and do not say this | delivery | `monica/app/Actions/AnswerReminderOccurrence.php:75-85`; counter-case: donetick stale rows (first pass ran it, notebook 03) |
| T5 | A message that falls in sleep is held and released at wake-up (grouped, T1), never dropped | Roadmap says "silent during sleep" only; dropping would lose a daily nag set inside sleep | follow-up | `monica/app/Helpers/QuietHours.php:24-37`; `nod/src/server/preferences.ts:66`; `tasks/.../AlarmService.kt:96-97` |
| T6 | After several snoozes of one item (say 3, to be tuned) ask keep / reschedule / drop | Q2 asks only when reminders are ignored; endless snoozing never triggers it. Kindred only reports the count | follow-up | `Kindred/backend/app/api/routes/reminders.py:331-375`; `crud.py:692-729` |
| T7 | A late message says when it was due and how many were skipped | After a home-machine outage the user knows it is late. ADR-07 records this but does not show it | delivery | `nod/src/server/schedules.ts:431-460` |

## Design already covers it, or skip

| Idea | Verdict and reason | Evidence |
|---|---|---|
| Interval list, last one repeats forever (5, 10, 30 min) | skip: `follow_up_policy.phases` covers it | `ha-core/homeassistant/components/alert/entity.py:141-149` |
| "Seen" state that mutes while the problem stays open; "it's done" message | skip: snooze covers it; done is the user's own tap | `alert/entity.py:125-139,212-216` |
| Fixed cap then silence (5 offsets; daily x6) | skip: Q2 day-8 question is better | `donetick/internal/chore/model/model.go:18`; `tasks/data/src/commonMain/kotlin/org/tasks/data/entity/Alarm.kt:75-82` |
| Insistent ringing until handled | skip: a chat message cannot ring on | `tasks/app/src/main/java/org/tasks/notifications/NotificationManager.kt:337` |
| Random-time reminders (period x 0.85-1.15) for undated items | skip: unpredictable, against Q2 pacing | `tasks/.../AlarmCalculator.kt:59-75` |
| Manual nudge of another member | skip: one-tap send and turns cover it | `donetick/internal/chore/handler.go:4540` |
| Disable a failing channel and say why | skip: ADR-08 already reports failure on another channel | `monica/app/Models/NotificationChannel.php:55-62` |
| Snooze moves the due date | skip, anti-pattern: keep `paused_until` apart from `due_at` | donetick, vikunja, tududi rows below |
| Item switched off after 5 failed sends; marked done before sending | skip, anti-pattern: delivery failure must never stop follow-up (put in the spec's tests) | `Kindred/backend/app/worker.py:176-177`; `OpenUltron/src/ultron/server/assistant_tools.py:327-336` |

## Probe G per project (21 first pass)

| Project | Cadence; per item; stops; restart; snooze; quiet; escalation | Verdict |
|---|---|---|
| super-productivity | Client re-checks every 10 s and shows while `remindAt` is past (`reminder.worker.ts:9-40`); time per task; stops on done, dismiss, move; closed dialog returns after 5 min, in memory (`reminder.service.ts:25`); stored, Android re-arms at boot (`BootReceiver.kt:24`); snooze 10/30/60 min, tomorrow; no quiet hours or escalation found | take T2 |
| tududi | Overdue: job every 15 min (`taskScheduler.js:34-35`), about daily unread, about 2 days once read, fixed; dismiss only lasts the 2-day lookup (`dueTaskService.js:56-128`); set reminder sent once (`taskReminderService.js:12-17`); habit once a day (`habitReminderService.js:25-35`); rows in database; defer cannot pass due date (`validation.js:156`); no quiet hours or escalation found | take T1 |
| vikunja | Overdue daily at one time per user (`task_overdue_reminder.go:176-236`); set reminders once; stops on done; missed minute is lost (first pass ran it); no snooze, quiet hours, escalation | take T1 |
| donetick | Up to 5 offsets per chore, past ones skipped (`planner.go:366-370`); per item; stops on done; outbox survives; reschedule leaves stale rows (first pass ran it); nagging flag has no effect (`model.go:195`) | skip: capped; its bug supports T4 |
| monica | One notice per occurrence, answered remembered/forgotten; keep-in-touch interval per contact with snooze, listed in a periodic digest (`SendKeepInTouchDigest.php:25-28`); database; quiet hours per account, held not dropped; no escalation | take T1, T3, T4, T5 |
| Kindred | once/daily/weekly/monthly/yearly per reminder, next = send time + fixed delta (`worker.py:192-204`); contact cadence daily after 09:00 until contact is logged (`worker.py:259-266`, `crud.py:368`); database; snooze with history and reason; dismiss = 365-day snooze (`reminders.py:172`); no quiet hours or escalation found | take T6 |
| nod | cron or one-off schedules run a model; offers snooze 15 min to 7 days (`proactivity.ts:73-77`), database; missed runs coalesced and reported; quiet hours per user, deferred (`tasks.ts:688`); no until-done | take T5, T7 |
| OpenJarvis | cron/interval/once prompts, SQLite, polled (`scheduler.py:191-203`); pause/resume (`:158-178`); no until-done, snooze, quiet hours | skip: agent jobs, not item reminders |
| OpenUltron | one-shot, marked done before send (`assistant_tools.py:321-336`); SQLite | skip: one-shot (anti-pattern above) |
| n8n | workflow engine; no per-item reminder; send-and-wait has only a wait limit (`utils/sendAndWait/configureWaitTillDate.util.ts:13-20`) | skip: not a reminder model |
| khoj | automations run a model on a schedule; stored in database; runs over 60 s late dropped, rest coalesced (`main.py:159-160`) | skip: no until-done or snooze |
| dotstell | browser notice when the page opens, at most once a day per tab, due within a day or overdue (`src/hooks/useTaskReminders.ts:6-60`) | skip: needs the app open |
| personal-management-system | hand-entered dates, each sent once (Discord), missed ones sent on the next cron run; marked processed with no send result check (`SendRemindersCommand.php:80-90`) | skip: finite one-shots |
| siyuan | one time per block, sent to the vendor's cloud (`kernel/model/cloud_service.go:183-195`) | skip: paid cloud, one-shot |
| AppFlowy | date reminders in the app, 30 s check, read/unread (`reminder_bloc.dart:457-463`) | skip: one-shot, app open |
| AppFlowy-Cloud | word search for reminder/snooze: only docs files | skip: does not touch reminders |
| logseq | scheduled/deadline and repeat (first pass); no notification scheduling found by search in `src/main` or mobile manifests | skip: delivers no reminders |
| AFFiNE | word search: only sticker and emoji data | skip: does not touch reminders |
| memos | word search: only emoji data | skip: does not touch reminders |
| letta | word search: nothing; main branch has no source (archive branch not read; first pass, `docs`: no scheduler) | skip: does not touch reminders |
| offPIM | word search: nothing | skip: does not touch reminders |

## New candidates

| Project | Probe G | Verdict |
|---|---|---|
| tasks (Android) | Per task: any number of alarms with own repeat count and interval; "when overdue" preset = daily x6 (`Alarm.kt:75-82`); stops on completion or count; missed slots collapse from the last dismissal (`AlarmCalculator.kt:40-52`); database, boot permission (`AndroidManifest.xml:51,535`); snooze replaces other alarms, time-of-day presets; quiet hours defer; insistent ring option; no escalation | take T2, T5 |
| Home Assistant `alert` | Per alert: interval list, `skip_first`; stops when the watched state clears; acknowledge mutes; state in memory, so after restart the list starts over and the acknowledge is lost (`entity.py:64-93`); no snooze, quiet hours; no escalation | skip: phases cover it |

## Limits

- Code cannot settle whether timers behave this way on a real phone (Android battery limits, closed browser tabs); no app needs starting for any take above.
- "No quiet hours or escalation found" means searched, not proven absent.
- No project read here escalates an ignored item; the roadmap's optional escalation has no model to copy.
- "After several snoozes" (T6) is a proposed number, not taken from any project.

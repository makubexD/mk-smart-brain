# Second pass: PROOF, LINKS AND EXPORT

Nothing was run, built or installed. Evidence: `code` (source read) or `docs`. Paths are relative to
`../mk-smart-brain-refs`. Modules are those of `docs/spec-roadmap.md`.

## Probe answers

- **P (close with photo or note; stays on that completion?)** Best found: a note column on the completion row
  (donetick history, tududi `RecurringCompletion`), and LubeLogger's files on the record that pushes the reminder
  forward. Vikunja and tududi attach *files* to the task, so a repeating task mixes all its proofs.
- **L (link two, export, leave chosen out)** No first-pass project does link + full export + per-item exclusion
  together. Joplin and Trilium (new) come closest. Answers are from code only.

## Takes

| # | Idea | Why (vs the roadmap) | Module | Evidence (code) |
|---|---|---|---|---|
| T1 | Proof belongs to one completion (and ledger entry), never only to the item | Repeating items keep March's receipt apart from April's. The roadmap says "kept", not where | proof, items | `lubelog/Models/Shared/GenericRecord.cs:12`; `lubelog/Controllers/Vehicle/ServiceController.cs:57-61`; counter-case `vikunja/pkg/models/export.go:457` |
| T2 | Add or correct the proof or note later, from history | Close with one tap now, send the photo tonight. Roadmap has only skip-at-close | proof, telegram | `donetick/internal/chore/handler.go:2914,2993` (note); `tududi/frontend/components/Habits/HabitDayPanel.tsx:30,183` |
| T3 | "What did I close without proof?" (payments first) | Makes a skipped proof recoverable. One SQL query | proof, ledger | `firefly-iii/config/search.php:144` |
| T4 | Leaving an item out also leaves out its history, notes, ledger rows, files and links to it | Otherwise private text or a file leaks through a child row | operations | `logseq/deps/publishing/src/logseq/publishing/db.cljs:98-112`; `Trilium/packages/trilium-core/src/services/export/zip.ts:563` |
| T5 | Readable export leaves private items out unless asked; chosen items can be unticked. The backup stays complete | Safe to hand to someone; reuses the lock mark | operations | `Trilium/.../export/zip.ts:126-141`; `monica/app/Actions/ExportContactVCard.php:30`; `joplin/packages/app-desktop/InteropServiceHelper.ts:299` |
| T6 | Export says what it omitted: N private left out, N proof files missing | Silent loss of proof is the failure to avoid | operations | `joplin/packages/lib/services/interop/InteropService.ts:528,564`; counter-case `tududi/backend/services/userDataTransfer.js:86` (missing file becomes null) |
| T7 | Readable export: proof files named date + item, with a CSV index | Proof can be found without the app, on a phone | operations | `lubelog/Helper/FileHelper.cs:309-355`; `dotstell/src/lib/export/build.ts:234-250` |
| T8 | A link made once shows on both items | Link once, find from either side | items | `vikunja/pkg/models/task_relation.go:92,114` |

## Skips of ideas

| Idea | Reason | Evidence |
|---|---|---|
| Eleven relation kinds | Too much to choose on a phone; one "related" link is enough | `vikunja/pkg/models/task_relation.go:92` |
| `[[wikilink]]` typing to link | Needs exact titles; buttons are easier | `tududi/frontend/components/Note/MarkdownEditor.tsx:188` |
| Anonymised export (mask every title) | For bug reports, not for the user | `super-productivity/src/app/imex/file-imex/privacy-export.ts:62` |
| Password-locked modules or notes | Login already gates access; a second password costs daily use | `personal-management-system/src/Action/Modules/System/SearchAction.php:96,125` |
| Encrypted notes kept as ciphertext in export | No per-item encryption in the design | `joplin/.../InteropService.ts:411-446` |
| Required proof or approval step | Q3 already has a per-item switch | - |

## PROOF: the 21 first-pass projects

| Project | Verdict (module proof) | How checked (code unless said) |
|---|---|---|
| donetick | take T2 | Completion note on history row (`chore/model/model.go:141-147`). Note images are stored under the chore id, not the history id (`storage/handler.go:279-287`): do not copy that |
| vikunja | skip: task-level only | `pkg/models/task_attachment.go:53-56` has TaskID only |
| tududi | take T2; files skip | Completion has `note` (`models/recurringCompletion.js`); files are per task |
| super-productivity | skip | Attachments are paths or links on the task (`task-attachment.model.ts:10-15`); none found in repeat config |
| Monica | skip | Files belong to contact fields and groups (`app/Actions/WriteAccountExport.php:295`); no completion record with files found by path and name search |
| Kindred | skip | Upload code is `core/uploads.py` and avatar dialog; no attachment field found on reminders or debts (model grep) |
| personal-management-system | skip | Polymorphic file-to-record link (`src/Entity/Modules/Storage/StorageFile2Module.php:27-35`), not to a completion |
| memos | skip | Attachments on a memo; no completion concept (notebook 06) |
| dotstell | skip | Only images pasted into notes (`src/lib/export/build.ts:170-182`) |
| offPIM | skip: does not touch it | No file input or attachment call in `src/` (grep) |
| nod | skip | Attachments are chat message inputs (`src/server/app.ts:1149-1179`) |
| n8n | skip | Binary data of workflow runs; nothing tied to closing an item (path grep, shallow) |
| khoj | skip: does not touch it | No attachment or proof model (grep of `database/models`) |
| letta | skip: does not touch it | main has no source (file list); archive not in the shallow clone; notebook 06 (docs for this pass) |
| OpenJarvis | skip | Uploads are ingested as knowledge (`server/upload_router.py:155`) |
| OpenUltron | skip | Same router (`src/ultron/server/upload_router.py:155`) |
| logseq | skip | Assets are blocks; no completion record with proof seen (grep, shallow) |
| siyuan | skip | Assets in documents; no completion record (notebook 07) |
| AFFiNE | skip | Attachment block in a document only (`blocksuite/affine/blocks/attachment/`) |
| AppFlowy | skip | File block and media upload, not completion (path listing) |
| AppFlowy-Cloud | skip | No completion or attachment route found (path and grep, shallow) |

## LINKS AND EXPORT: the 21 first-pass projects

| Project | Verdict (items / operations) | How checked (code unless said) |
|---|---|---|
| vikunja | take T8 | Zip with tasks, comments, files, related ids (`pkg/models/export.go:62,237-240`); no item selection in `ExportUserData` |
| tududi | take T6 (counter-case) | Full JSON with base64 files, completions and relations (`userDataTransfer.js:90-105,184,418,490`); no selection |
| donetick | skip | No export or backup route in `internal/` (grep); private flag is for circle visibility (`project/model/model.go:49`) |
| super-productivity | skip | Full backup plus masked copy (`privacy-export.ts:62`); no per-item exclusion |
| Monica | take T5 | Sensitive fields left out of vCard unless the caller may read them (`ExportContactVCard.php:30`; app UI passes true, `ContactVCardController.php:28`). No such filter seen in `WriteAccountExport.php` |
| Kindred | skip | JSON export holds contacts only, "will be expanded" (`routes/import_export.py:197-201`): links are lost |
| memos | skip | Zip with outgoing relations (`api/user_service_memo_export.go:208`); takes every memo of the user, private too (`:78`), admin only |
| dotstell | take T7 | Markdown vault + CSV + JSON; trash excluded (`app/api/export/route.ts:52`); `related:` written on the source note only (`build.ts:144`) |
| logseq | take T4 | Publishing drops private pages and their blocks (`publishing/db.cljs:98-112`) |
| siyuan | skip | Full export copies the whole data folder (`kernel/model/export.go:798,830`); publish-ignore is for web publishing (`publish_access.go:293`) |
| AFFiNE | skip | Single-page snapshot export (`use-export-page.ts:190-193`); no exclusion seen |
| AppFlowy | skip | Pick views to export (`settings_file_exporter_cubit.dart:11`); selection is covered by T5 |
| AppFlowy-Cloud | skip | Publish and duplicate only seen (`src/biz/workspace/publish_dup.rs`), shallow |
| personal-management-system | skip | Cron backup of database and files (`src/Command/Crons/CronMakeBackupCommand.php`); locks affect search, not backup |
| offPIM | skip | Dumps every document (`components/settings/LocalDatabase.vue:129`) |
| nod | skip | Memory only, as markdown (`src/server/personal.ts:426`) |
| n8n | skip | Workflow and credential export; `--decrypted` flag (`commands/export/credentials.ts:41`) |
| khoj | skip | Chat history export only (`routers/api_chat.py:120`) |
| letta | skip: does not touch it | No source on main; agent-file export only per notebook 06 (docs) |
| OpenJarvis | skip: does not touch it | Exports are traces and telemetry (`evals/core/export.py:152`) |
| OpenUltron | skip: does not touch it | Same (`src/ultron/evals/core/export.py:152`) |

## New candidates (shallow clones added)

| Project | Area | Result |
|---|---|---|
| `lubelog` (hargata/lubelog, b515838) | proof | Take T1, T7. A record with files can push its reminder forward; attachment export zip with dated names and a CSV for link attachments |
| `firefly-iii` (0c0fd18) | proof, money | Take T3. No attachment handling found in `app/Support/Export/ExportDataGenerator.php` (grep): its export lacks the proof files |
| `Trilium` (11f3e3f) | export | Take T4, T5. `#excludeFromExport` per note, `excludeProtected` option, relations pointing outside the export removed (`zip.ts:126-141,563-575`) |
| `joplin` (71ab522) | export | Take T5, T6. Asks whether to skip locked notes, warns what was left out. Counter-case: a link to a note that was left out stays as a dead id (`InteropService_Exporter_Md.ts:82`) |

## Limits

- Code cannot settle how these flows feel on a phone (T2 above all); no app needs starting for any take.
- "No X found" rows rest on path and name searches in shallow clones, not on a full read.
- donetick's web frontend is not in the clone, so how note images show is unknown.

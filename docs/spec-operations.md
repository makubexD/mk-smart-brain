# Spec: operations

Module `operations` of `docs/spec-roadmap.md`, release R1. Status: **written**. Section 9 records the decisions taken on 2026-12-22.
Builds on `accounts`, ADR-01, ADR-02 and ADR-13.

## 1. Scope

Running the app on an always-on machine at home: processes and configuration, backups and restore, knowing when it has
stopped. The export of the user's data is specified in section 6 and built later (O3).

Not here: server commands about accounts (`accounts` section 4), retrying a failed message (`delivery`), a public
address or tunnel (R2, `whatsapp`), proof files and their backup (R3, `proof`).

This module adds no table.

## 2. Running

Docker Compose, one application image, so the same files run on a VPS (roadmap Q7).

| Process | Does | Database roles |
|---|---|---|
| `db` | PostgreSQL 17, on a named volume, not reachable from the network | - |
| `bot` | updates, commands, operations | `app` |
| `ticker` | the schedule | `ticker` |
| `sender` | the outbox | `ticker`, then `app` (`delivery` section 2) |
| `jobs` | backups and health | `backup` |

- All start on boot and restart after a crash. Container logs have a size limit.
- Configuration and secrets come from a directory outside the repository, readable by its owner only. The repository is
  public: it holds an example file with empty values, and a `.gitignore` for local configuration and dumps.
- A process with a missing or unreadable value stops at start and names it, never printing a value.
- An update is one command: back up, run migrations as `owner`, restart. A failed backup or migration stops it.
- The machine is set not to suspend, to keep its clock synchronised, and to power on again after a power cut.

## 3. Backups

`jobs` runs `pg_dump` (custom format) of the whole database as `backup`, locked items included, encrypts it with `age`
and copies it off the machine with `rclone`.

- Before encrypting, `pg_restore --list` must read the dump, or the run fails.
- **Nothing unencrypted leaves the machine** or stays on disk after the run.
- The machine holds only the `age` **public** key, so it can write backups and cannot read them. The private key is
  kept in the owner's password manager and on paper; copies go to Google Drive, with `rclone` limited to the files it
  created (`drive.file` scope) (O2). The account is chosen in the chat. Without it the backups cannot be read by anyone.
- A run counts only when the remote copy has the size and hash of the local one.
- Old copies are removed only after a newer one has been verified. A failed run removes nothing.
- A local encrypted copy is kept too, for quick restores. With one disk, it is not a backup on its own.
- `backup` can read every table and sequence. A test fails when a new one lacks the grant.

Not in the dump: database roles and passwords, bot token, `rclone` configuration. Roles come from a script in the
repository; the rest is created again.

**Files and runs** (phase 9b):

- `backup_folder` is an `rclone` destination, as `drive:cerebro`. Files are named `brain-20261225T080000Z.dump.age`, the
  instant in UTC. A copy is uploaded as `<name>.part` and renamed once size and MD5 match; leftovers go at the next good
  run.
- In `BRAIN_STATE_DIR`: `copies/` holds the local encrypted copies, kept by the same retention rules; the plain dump is
  only in `work/` (0700), emptied before and after each run and when `jobs` starts.
- A failed run removes the local copy it made, so an outage does not fill the disk, and is tried again after
  `backup_retry_minutes`.
- One run at a time: while one runs, a second is refused. `python -m brain backup` makes one on demand.
- An account is linked when `rclone.conf` exists in `BRAIN_STATE_DIR`: written by the screen below, or made by hand with
  `rclone config`. With no account linked no backup is made, `copia` fails and no chat message is sent.
- «Cada 6 horas» runs at the chosen time and every 6 hours from it; «Semanal» on Monday and «Mensual» on day 1, at the
  chosen time.
- Retention counts UTC days. A backup made while the clock was far ahead may remove copies that then look old; the
  newest always stays.
- `/ajustes` does not list `backup_frequency` or `backup_time`: they are changed on the screen below.

### Choosing how to back up

As in WhatsApp, the owner chooses in the chat: `/ajustes`, then «Copia de seguridad». Backups hold every user's data,
so only the owner sees it.

```
Copia de seguridad
Última: hoy 03:00 · 2,4 MB
Cuenta: tu@gmail.com
Frecuencia: diaria, 03:00

[Copiar ahora]
[Frecuencia] [Hora]
[Cambiar cuenta]
[Volver]
```

- **Frequency:** «Cada 6 horas», «Diaria», «Semanal», «Mensual», «Nunca». «Nunca» asks to confirm, pauses the `copia`
  check and keeps the copies already made. «Copiar ahora» still works.
- **Time:** the first run of the day, in the owner's zone. A run missed because the machine was off happens at the next
  start.
- **Account:** the bot shows a Google address and a code; the owner types the code there and picks the account (OAuth
  device flow, `drive.file` scope). The token is kept in the state volume, not in the database or the dump.
- After an account change a backup is made at once. Old copies stay in the old account, untouched.

```
Abre google.com/device y escribe:  ABCD-EFGH
```

This needs the owner's own Google OAuth client («TVs and Limited Input devices»), published «In production»: while
in testing, Google ends the sign-in after 7 days. Whether Google asks to verify a personal app is checked at setup
(docs read 2026-12-22). A restore on a new machine uses the same client, or the files are not visible; there
`rclone config` is still run by hand.

**How the screen works** (phase 9c):

- «Hora» is 24 buttons, whole hours only. A new hour that already passed today, with no copy since, starts one at once.
- **«Copiar ahora»:** `bot` writes `backup_request.json` (an id), since only `jobs` can read the whole database. `jobs`
  looks every `request_check_seconds`. While it waits for a result, `bot` polls every `waiting_poll_seconds`, for up to
  `backup_wait_minutes`; after that it polls as usual and the result still arrives.
- The result is told at once, at any hour, because it was asked for. A requested copy that fails is told only once; the
  schedule's retries go on. A second tap before the result makes one copy. If `jobs` is not running no answer arrives:
  `vivo` and `copia` are what tell it.
- **«Cambiar cuenta»:** `bot` runs the sign-in and keeps the pending code in memory only, so after a restart the owner
  taps again. The scopes are `openid email` and `drive.file`; without the Drive permission nothing is linked. An account
  change made while a copy runs is written when that copy ends.
- The email is kept in `account.json` in `BRAIN_STATE_DIR` (0600), the one state file that holds an address.
- `bot` writes only the `rclone` remote `backup_remote`, and `backup_folder` must start with it. An `rclone.conf` with
  any other remote, or one that cannot be read as remotes, is left alone. Linking by hand again means deleting
  `account.json`.
- The local and the old remote copies stay after an account change.

## 4. Restore

One command, `python -m brain restore <copy> --identity <key file> (--recovery | --drill)`, on an empty PostgreSQL 17:
one with no database of the configured name, or nothing is written. The private key is a file given for that run only.

1. Create the roles of `accounts` section 3, without passwords.
2. Decrypt, then `pg_restore --create` **as a superuser**. `owner` is subject to forced row security and would fail or
   load nothing. Owners and grants are kept, so the narrow functions still belong to `resolver`.
3. Set the passwords from configuration.
4. Check: the role rules of `accounts` A5, forced row security on every table, and row counts.

The server must have no superuser and no login role besides the one restoring and the app's: this is checked before
loading and again after. A copy is encrypted but not signed, so whoever has the public key and can write to the folder
can forge one, and its code runs as superuser before any check sees it. After a suspected break-in, restore only a copy
made before it, onto a new server (accepted risk; signing the copies is an open decision).

What happened after the backup is lost: items done since then are open again, and some messages may be sent twice.
The command only restores and checks: it starts no process. It must say what it is: `--recovery` or `--drill`. After a
real recovery (`--recovery`) it leaves a mark that makes `bot` tell the owner, once started. A failed check leaves none.

```
Recuperé tus datos con la copia del mar 22 dic, 18:00.
Lo que escribiste o marcaste después se perdió.
```

The owner runs one drill with their own key before real data goes in, and after any change of key or destination. A
drill (`--drill`) uses a separate Compose project with no bot token and leaves no mark: a second bot on the same token would take
the live one's updates, and a second ticker and sender would send old reminders.

## 5. Knowing it stopped

Telegram cannot report that Telegram failed, and a machine that is off reports nothing. So something outside the
machine has to notice: healthchecks.io (O1), which mails the owner when pings stop or one says it failed.
A ping is a request to a secret address with no body: no user data leaves.

| Check | Fails when |
|---|---|
| `vivo` | no ping arrives; or the database is down; or `bot`, `ticker` or `sender` has not completed a cycle in `stale_minutes` (for `bot`, a successful poll) |
| `telegram` | the token is rejected, the bot is blocked, or `jobs` has seen a message overdue, pass after pass, for more than `stuck_minutes` |
| `copia` | a scheduled backup is more than `backup_grace_hours` late, or no account is linked |

The lateness is counted from the first pass that found the backup due, so leaving «Nunca» does not alert. With «Nunca»
`copia` keeps getting good pings, since a missing ping would alert. With no owner or no database it is not pinged.

**Chat notices.** The three messages below are sent by `bot` itself, not through the outbox. Each is sent once; `bot`
keeps what it still has to send in its state file. Recovery and backup notices wait for the next allowed instant
(`availability`).

**State files.** `ticker`, `sender`, `bot` and `jobs` share a directory, named by the environment variable
`BRAIN_STATE_DIR`; none starts without it, or when group or others can write to it, or when it is inside a git
repository. Each of the first three writes there one file with its last good cycle and
its current problem (a code). A file that cannot be written is logged and the process goes on, so `vivo` fails on its
own. A `ticker` pass in which a user's step or an item failed records no cycle: reminders have stopped for someone.

**Pings.** `jobs` reads the files every `health_every_minutes`. A good check is a `GET` to its address, a failing one a
`GET` to the address with `/fail` after it. The service mails once when a check goes down and once when it recovers.

- For `stale_minutes` after `jobs` starts, a failing `vivo` is not sent: the others may not have completed a cycle. If it
  stays broken, the missing pings are noticed.
- A cycle more than `stale_minutes` ahead of now (the clock went back) fails `vivo`.
- **Stuck** measures how long delivery has been failing, not how old the message is. Overdue means pending, for an
  active and awake user with a Telegram identity that is not blocked, and either due or with a failed last try
  (`delivery` section 2). A pass that cannot read the database forgets what it had seen.
- A pause longer than `health_every_minutes` plus `stale_minutes` between passes (a suspended machine, a moved clock)
  also forgets what had been seen.
- `jobs` logs why a check fails: the process, the problem code, `blocked` or the ids of the stuck rows.
- While the database is down, `vivo` fails and `telegram` is not pinged unless a process reports a problem, so the
  service may mail for both once it has waited too long.

A failing backup is also told in the chat:

```
⚠️ No hay copia de seguridad desde ayer a las 18:00.
```

It is sent once per run of failures, when the owner may be reminded (not asleep or working), and dropped if a backup
works first. With no backup ever made it says «⚠️ Todavía no hay ninguna copia de seguridad.».

**Updates lost while off.** Telegram keeps them for 24 hours. When polling works again after more than
`lost_after_hours` without it, the owner gets, once, as soon as they are not asleep (work hours included), with the dates
as the bot writes them in the owner's zone (the year added when it is not this one):

```
Estuve sin conexión del sáb 19 dic al lun 21 dic.
Si escribiste algo en ese tiempo, puede que no lo tenga: envíalo otra vez.
```

This needs no outside service. A first start, with no earlier poll, says nothing. Late reminders already carry their
own notice (`delivery` section 3). A second gap before the notice went makes one notice, from the start of the first to
the end of the second. A send that may work later is tried again at the next poll, or after the wait Telegram asks for; any other refusal drops the notice.

## 6. Export (later, not R1)

None of this section, or B9 to B11, is part of R1. It is kept so that private items are handled right when it is built.

The user's own data, read as `app` under row security, in one snapshot. It is for reading and for leaving; it is not
the backup and cannot be restored.

A zip with `pendientes.md`, `hechos.md`, `dinero.md`, `personas.md` and `datos.json`. The JSON has every record of the
user: items with dates, people, categories, projects, links and completions, ledger entries, follow-ups and their
attempts, outbox rows, the week and days off, and settings. Chat identities and pending bot questions are left out.

**Locked items are left out unless asked**, with everything attached to them: dates, people links, completions, money,
follow-up, outbox rows, and a trip made from them. Also:

- A link or «waits for» pointing at a left-out item is removed, so no dead id or title remains.
- A person, project or category that only locked items use is left out.
- Balances, totals and unlinked mentions are computed only from what is included.
- What the user typed in an included item stays as typed, even if it mentions a locked one.
- The export says what it left out, with counts, in its first file and in the reply.

```
/exportar

📦 cerebro-2026-12-22.zip
No incluí 3 cosas privadas, ni sus fechas y montos.
```

How it is asked for is decided when it is built (O3).

## 7. Settings and contracts

The owner changes these from the bot (stored in `user_setting`):

| Name | Default |
|---|---|
| `backup_frequency` | `daily` (O4) |
| `backup_time` | 03:00 |

The rest are server configuration, changed without code.

| Name | Default |
|---|---|
| `keep_all_days`, `keep_daily_days` | 7, 90 (O4) |
| `backup_folder`, `backup_public_key` | none; `jobs` will not start without them |
| `google_client_id`, `google_client_secret` | none; without them no account can be linked (`bot.toml`) |
| `backup_remote` | `drive`: the `rclone` remote «Cambiar cuenta» writes; letters, digits, `_` and `-` (`bot.toml`) |
| `request_check_seconds` | 5: how soon `jobs` sees a copy asked for (`jobs.toml`) |
| `waiting_poll_seconds` | 5: the long poll while a sign-in or a requested copy is expected (`bot.toml`) |
| `backup_wait_minutes` | 30: how long that short poll lasts for a copy (`bot.toml`) |
| `backup_grace_hours` | 24: how late a scheduled backup may be |
| `backup_retry_minutes` | 30: how soon a failed backup is tried again |
| `backup_timeout_seconds` | 1800: the longest a backup tool may run |
| `restore_timeout_seconds` | 3600: the longest a restore tool may run (`config.toml`) |
| `health_every_minutes` | 1 |
| `stale_minutes` | 5 |
| `stuck_minutes` | 30 |
| `lost_after_hours` | 24 |
| `ping_vivo`, `ping_telegram`, `ping_copia` | none; an empty one is not pinged. `https`, no query, no trailing slash |
| `ping_timeout_seconds`, `connect_timeout_seconds` | 10 |
| `statement_timeout_seconds` | 30 |

| Module | Contract |
|---|---|
| `telegram` | Texts in `text/es.toml`; the «Copia de seguridad» screen; reports a bad token; records each successful poll |
| `delivery` | Reports «cannot send» and «blocked» as problem codes |
| `follow-up` | `ticker` records each completed cycle |
| `items`, `ledger`, `follow-up`, `availability`, `delivery` | Later, with the export: each reads its own records, and omits those of a given set of items |
| `proof` (R3) | Files join the backup, and the export once built |

Logs and state files carry ids and codes only, except `account.json`, which holds the account's email.

## 8. Acceptance and boundaries

Automated, against a real PostgreSQL, a fake remote, a fake ping service, a fake Bot API, a fixed clock, a key made
for the test, invented data.

| # | Given | Then |
|---|---|---|
| B1 | a backup of two users with locked items, restored into an empty PostgreSQL | same row counts; `accounts` A1, A2 and A5 pass |
| B2 | the produced files | none is readable without the private key; no plain dump remains |
| B3 | an upload that fails or arrives short | not counted; no old copy removed |
| B4 | a new table with no grant to `backup` | a test fails |
| B5 | copies of many ages | those the retention rules name are kept; the newest verified one always |
| B6 | each row of the checks in section 5 | that check fails, then recovers |
| B7 | the ping requests | no body, no user data |
| B8 | 30 hours without polling; then 2 hours | the notice once, after sleep; none |
| B9 | (later) an export with a locked item that has money, links, a follow-up, a person of its own and a title naming an included item | no trace of its title, note or ids; counts stated |
| B10 | (later) the same export asked with locked items | all there |
| B11 | (later) two users | an export holds only the asker's records |
| B12 | a missing secret | the process stops and names it; no value in the logs |
| B13 | a backup that fails during sleep | the chat notice is held until waking and sent once |
| B14 | the restore command | no process started, nothing sent |
| B15 | a dump that `pg_restore` cannot list | not uploaded; no old copy removed |
| B16 | each frequency; a run missed while off; «Nunca» | runs when due; once at start; no run and no `copia` alert |
| B17 | a user who is not the owner | no backup screen, and its buttons do nothing |
| B18 | the account is changed | a backup goes to the new one; the old copies remain; no token in the dump |

The automated restore uses a test key. It does not prove the owner's key works: the manual restore of section 4 does.

- **Always:** encrypt before copying; verify before removing; say what an export left out.
- **Ask first:** a new outside service, anything more in a ping, a new destination for backups.
- **Never:** send an unencrypted dump off the machine; keep the private key on it; put a secret in the repository.

## 9. Decisions

| # | Question | Options | Proposed |
|---|---|---|---|
| O1 | How do you learn that the app stopped? | A healthchecks.io ping, mail to you. B a second Telegram bot for alerts: silent when the machine is off. C only the notice when it comes back | **Decided:** A |
| O2 | Where do backups go, and where is the private key? | A Google Drive; key in your password manager and on paper. B another disk or machine at home: lost with the house. C both | **Decided:** A |
| O3 | How do you ask for an export? | A only on the server. B also `/exportar` in the chat. C not in R1: the lists and the backups are enough for now | **Decided:** C |
| O4 | How often, and how long kept? | The owner picks the frequency in the chat. Default: daily; all copies for 7 days, then one a day up to 90 | **Decided** |

O1 limits (read 2026-12-22): the free plan has 20 checks and 100 log entries per check. The pricing page meters only
SMS, WhatsApp and calls, and does not say that mail is included; it is confirmed at sign-up.

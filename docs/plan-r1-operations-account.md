# Plan: R1 phase 9c, the backup screen

Phase 9c of `docs/plan-r1.md`. Spec: `docs/spec-operations.md` section 3, «Choosing how to back up».
Branch: `feat/r1-operations-account`.

The owner sees «Copia de seguridad» under `/ajustes`: when the last copy was made, how often and at what hour, «Copiar
ahora», and «Cambiar cuenta», which signs in to Google from the chat and writes the `rclone.conf` that 9b reads.

Acceptance: operations B17, B18.

Not in this phase: Docker Compose, the update command and the roadmap's «Phase 9» notes (9d); signing the copies; a
restore that signs in by itself (on a new machine `rclone config` is still run by hand).

## Rules for every step

- Claude only: nothing goes to `mk-exec`. Commit trailer: `Route: inline:worker unavailable`.
- Test first. Data, keys, tokens and addresses are invented; no secret or personal data in any file (the repository is
  public).
- Logs, error messages and state files carry ids, codes, instants and sizes only: never a token, a device code, an
  email, a client secret, a folder, a remote name or a response's body. `account.json` is the one exception (below).
- No test reaches Google or Telegram: Google is an `httpx.MockTransport`, the Bot API is `tests/fake_bot_api.py`, the
  remote is a local directory.
- Buttons carry the value they set, so a double tap has one effect.
- A step runs its own tests only, as `bash scripts/pg.sh uv run pytest -q <paths>`. The whole suite runs at the finish.
- No tunable number or bot text in code: numbers in the process's TOML file with a default, texts in `text/es.toml`.

## The screens

As the owner sees them. The bot's words are Spanish.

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

- Other «Última» lines: «Última: todavía ninguna», and a second line «⚠️ El último intento falló.» while it failed.
- Other «Cuenta» lines: «Cuenta: sin cuenta», «Cuenta: enlazada a mano» for an `rclone.conf` you made yourself, and
  «Cuenta: enlazada» when Google did not give the address.
- With «Nunca»: «Frecuencia: nunca».

```
¿Cada cuánto?                    ¿Desde qué hora?
[Cada 6 horas] [Diaria]          [00] [01] [02] [03]
[Semanal] [Mensual]              [04] [05] [06] [07]
[Nunca]                          … to 23
[Volver]                         [Volver]

¿No hacer más copias automáticas? Las que ya hay se quedan.
[Sí, no hacer copias]  [Volver]
```

| When | The bot says |
|---|---|
| «Copiar ahora» tapped | «Pido la copia. Te aviso cuando esté.» |
| The copy ends | «Copia hecha: 2,4 MB.» or «⚠️ No pude hacer la copia.» |
| «Copiar ahora» with no account | «Primero enlaza una cuenta con «Cambiar cuenta».» |
| «Cambiar cuenta» | «Abre {url} y escribe: {code}» |
| Signed in | «Cuenta enlazada: {email}. Pido una copia.», or «Cuenta enlazada. Pido una copia.» without the address |
| Signed in without the Drive permission | «No se enlazó la cuenta: falta el permiso de Drive.» |
| Your hand-made `rclone.conf` uses another remote name | «No puedo cambiar la cuenta: revisa `backup_remote` en el servidor.» |
| The request cannot be written | «⚠️ No pude hacer la copia.» |
| Refused at Google, or the code ran out | «No se enlazó la cuenta. Toca «Cambiar cuenta» para probar otra vez.» |
| Google cannot be reached, or no client is configured | «No puedo conectar con Google.» / «Falta el cliente de Google en el servidor.» |

## Decisions made in this plan

What the spec leaves open. **Owner: change any of them here before `/next`.**

| Choice | Value |
|---|---|
| «Hora» | 24 buttons, whole hours only; nothing is typed |
| Who makes a copy asked from the chat | `jobs`: the bot writes `backup_request.json` (an id), since only `jobs` can read the whole database |
| How soon `jobs` sees the request | within `request_check_seconds` (5) |
| How soon you hear the result or the sign-in | the bot polls every `waiting_poll_seconds` (5) while it waits for one |
| A copy that takes very long | after `backup_wait_minutes` (30) the bot polls normally; the result still arrives |
| «Copiar ahora» tapped again before the result | one copy, one result |
| If `jobs` is not running | no answer arrives; `vivo` and `copia` are what tell you |
| A requested copy that fails | told at once, even in work hours (you asked), and not told again; the schedule's retries go on |
| Changing frequency or hour | a copy may start at once, when the new hour already passed today with no copy since |
| The Google sign-in | run by `bot`; the pending code is kept in memory only, so after a restart you tap again |
| Where the email is kept | `account.json` in `BRAIN_STATE_DIR`, 0600. This changes the spec's «state files carry ids and codes only» |
| The `rclone` remote the bot writes | `backup_remote` in `bot.toml`, default `drive`; `backup_folder` in `jobs.toml` must start with it. An `rclone.conf` with any other remote, or one that cannot be read as remotes, is left alone |
| Scopes asked of Google | `openid email` and `drive.file` |
| An account change while a copy runs | written when that copy ends |
| The local copies after an account change | they stay; the old remote copies stay too |

## Step 1: the screen's words and layout `[inline: worker unavailable]`

Files: `src/brain/backup_text.py` (new), `src/brain/callbacks.py`, `src/brain/text/es.toml`, `src/brain/texts.py` (its `MODULES` names `brain.backup_text`),
`src/brain/account_link.py` (new, only the `Account` type), `tests/test_backup_text.py` (new).

Pure: every value is read already.

- `callbacks.BACKUP = "bk"` with actions `BACKUP_SHOW`, `BACKUP_FREQUENCIES`, `BACKUP_SET_FREQUENCY` (value),
  `BACKUP_HOURS`, `BACKUP_SET_HOUR` (0 to 23), `BACKUP_NOW`, `BACKUP_ACCOUNT`.
- `screen(ok_at, size, failed, account, frequency, at, now, zone) -> tuple[str, Keyboard]`, where `account` is None
  (not linked), or an `Account` saying linked by hand, or signed in with the address or without one; `frequencies()`, `hours()`, `confirm_never()`; `size_text(bytes)`.
- «Nunca» carries `never` and shows the confirmation; its «Sí» carries `never` and `1`.
- «Última» says «hoy 03:00», «ayer 03:00» or «mar 22 dic 03:00» in `zone`.

Cases: today, yesterday, older, last year, never made, failed with and without an earlier copy; the four account lines;
each frequency's word; `size_text` at 0, 999 bytes, 1 KB, 1,5 MB, 2,4 MB and 3 GB; every button is at most 64 bytes;
the 24 hours, 4 a row.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_backup_text.py tests/test_texts.py tests/test_callbacks.py`.

## Step 2: the screen in the chat, for the owner only `[inline: worker unavailable]`

Files: `src/brain/backup_taps.py` (new), `src/brain/account_link.py`, `src/brain/settings_taps.py`,
`src/brain/bot.py`, `src/brain/__main__.py`, `tests/test_backup_screen.py` (new).

- `account_link.account(state_dir) -> Account | None`: None when not linked; no `account.json` is «by hand»; else its
  `email`, which may be null.
- `backup_taps.tap(conn, user_id, at, record, parts, message) -> Outgoing`, where `record` is the bot's own
  `run_state.Recorder`: `bot.json` has one writer in memory, and a second one would be overwritten at the next cycle. The first thing it does is compare
  `user_id` with `accounts.owner_id(conn)`; anyone else gets the «gone» toast and nothing is read or written.
- It reads `backup.json`, `account.json`, `backup.linked` and the two settings; frequency and hour are stored with
  `settings.registry.set_value_in`, then the screen is shown again. A damaged state file reads as «todavía ninguna».
- `/ajustes` gets one more row, «Copia de seguridad», only for the owner.
- `ChatHandlers` takes that recorder as an argument defaulting to None (the tap is then «gone»), and sends
  `callbacks.BACKUP` taps to `backup_taps`. `__main__` makes the recorder once, for `Bot` and `ChatHandlers`.
- «Copiar ahora» and «Cambiar cuenta» answer «gone» until steps 4 and 7.

Cases (B17): the owner sees the row and the screen; the second seeded user sees no row, and each of the seven actions
answers «gone» and writes nothing; each frequency is stored; «Nunca» stores nothing until «Sí»; hour 0 and 23 are
stored; a double tap has one effect; 24, -1, `daily2` and a missing part answer «gone».

Test: `bash scripts/pg.sh uv run pytest -q tests/test_backup_screen.py tests/test_settings_screen.py tests/test_week_settings.py tests/test_bot_updates.py`.

## Step 3: `jobs` makes a requested copy `[inline: worker unavailable]`

Files: `src/brain/backup.py`, `src/brain/backup_runs.py`, `src/brain/jobs.py`, `src/brain/run_state.py`, `jobs.example.toml`,
`tests/test_backup_requests.py` (new), `tests/test_config.py`.

- `backup.request(state_dir, clock) -> str` writes a new id in `backup_request.json` and raises `OSError` when it
  cannot (a `run_state.write` that raises, which `Recorder` also uses).
  `backup.requested(state_dir)` is that id while `backup.json`'s `backup_request_done` is another, else None.
- `backup.run` takes `request: str | None`. It writes `backup_request_tried = request` with `backup_tried_at`, and
  `backup_request_done = request` and `backup_request_ok` in the same `record.update` as `backup_ok_at` (before old
  copies are removed) or `backup_failed_at`, so no reader sees one without the other.
- A request that was tried and is not done (a killed run) waits `backup_retry_minutes` from `backup_tried_at`;
  one tried later than now (the clock went back) runs at once, as `is_due` does.
  `Runs` also remembers in memory the id whose run has ended, so a `backup.json` that cannot be written does not repeat
  the dump.
- `Runs` starts a run when one is due **or** requested, frequency «Nunca» included; `still_due` asks both again inside
  the lock. A requested success clears `backup_due_since` as any success does.
- `jobs` waits in slices of `request_check_seconds` (5, in `jobs.toml`) and makes its next pass early for a waiting
  request, at most once per id; after that only ordinary passes look at it.

Cases: a request runs outside its slot, inside the retry wait and with «Nunca», once; two requests before a pass make
one copy; a request with a new id during a run makes one more after it; a failed one is marked done, not ok, and is not repeated; a
killed one is repeated; not linked: nothing runs and `jobs` does not spin; `AlreadyRunning` keeps the request; a clock
gone back changes nothing, a tried request included; a damaged request file is ignored; the wait ends early on a request and lasts
`health_every_minutes` without one. Counting passes and pings: with the database down, with no active owner, while the
command holds the lock, with `backup.json` unwritable and after a killed run, one request gives one early pass.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_backup_requests.py tests/test_backup_runs.py tests/test_backup.py tests/test_jobs.py tests/test_config.py tests/test_run_state.py tests/test_run_state_processes.py`.

## Step 4: «Copiar ahora» and its result `[inline: worker unavailable]`

Files: `src/brain/backup_taps.py`, `src/brain/backup_notices.py`, `src/brain/text/es.toml`,
`src/brain/bot.py`, `bot.example.toml`, `tests/test_backup_now.py` (new), `tests/test_bot_config.py`.

- The tap calls `backup.request`, keeps the id and the instant in `bot.json` (`backup_asked`, `backup_asked_at`) through
  the bot's recorder and says «Pido la copia…». A tap reuses the asked id only while
  `backup.requested` is still that id and `backup_asked_at` is younger than `backup_wait_minutes`; else it writes a new
  one, so a lost request or a `backup.json` that cannot be written never blocks the button. `backup_asked` and
  `backup_asked_at` are always set in one update, by one helper that step 7 uses too. With no account it
  says to link one and requests nothing; an `OSError` says «No pude hacer la copia».
- After a poll, once `backup_request_done` is the asked id: send the result, with no waiting for an allowed hour, and
  clear `backup_asked`. On a failure also set `told_backup_failure` to `backup_failed_at`, before the failing-backup
  notice is looked at. While the asked id is done and not
  ok and its result is still unsent, the failing-backup notice is skipped. `bot` reads `backup.json` once per poll and hands that snapshot to
  both. A send that fails is kept or dropped as `lost_updates.tell_owner` does.
- The long poll is `waiting_poll_seconds` (5, in `bot.toml`) while `backup_asked` is set and younger than
  `backup_wait_minutes` (30, in `bot.toml`), else `long_poll_seconds`.

Cases: a tap twice makes one request and one result; a tap makes a new request when the file is lost, the asked id is not
the requested one, or it is 30 minutes old; a result refused with 429 then sent at the next poll is one message; `backup_asked` survives the next `cycle()`; an unwritable request
says it failed; the file changing between the result and the failing-backup check sends one message; success with its size; failure told once, in work
hours too, and no second message after; a restart keeps `backup_asked`; another request's end sends nothing; a 401 keeps
it for later; the poll is short only while waiting, and not after 30 minutes.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_backup_now.py tests/test_texts.py tests/test_backup_notices.py tests/test_bot_config.py tests/test_bot_updates.py`.

## Step 5: the Google device flow `[inline: worker unavailable]`

Files: `src/brain/google_signin.py` (new), `tests/fake_google.py` (new), `tests/test_google_signin.py` (new).

No files and no chat: an `httpx.Client` in, values out.

- Every call takes `timeout` (`send_timeout_seconds`). The response fields are `device_code`,
  `user_code`, `verification_url` (not `verification_uri`), `expires_in` and `interval`; the fake is built from Google's
  documented examples.
- `start(client, client_id, now, timeout) -> Pending(device_code, user_code, url, interval, expires_at)`: `POST
  https://oauth2.googleapis.com/device/code`, scope `openid email https://www.googleapis.com/auth/drive.file`.
- `poll(client, client_id, client_secret, pending, now, timeout) -> Waiting | Slower | Token(access, refresh, token_type,
  expires_at) | Refused(code)`: `POST https://oauth2.googleapis.com/token`, `grant_type`
  `urn:ietf:params:oauth:grant-type:device_code`. `authorization_pending` (428) waits, `slow_down` (403) adds 5 seconds
  to the interval, `access_denied`, `invalid_client`, `invalid_grant` and any other error refuse. A token whose `scope`
  lacks `drive.file` is `Refused("scope")`: the consent page lets Drive be left unticked.
- `email(client, access_token, timeout) -> str | None`: `GET https://openidconnect.googleapis.com/v1/userinfo`.
- In `start` and `poll`, a transport error or a body that is not what was expected raises `Unreachable`; `email` returns
  None for every failure, so a granted token is never lost. Nothing of a body is logged or in `repr`.

Cases: each answer above; a 500 and a 200 with no refresh token; an `interval` missing (5); the userinfo call failing
gives None; a token without the Drive scope; no secret in any `repr`, message or log line.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_google_signin.py`.

## Step 6: writing the account `[inline: worker unavailable]`

Files: `src/brain/account_link.py`, `tests/test_account_link.py` (new).

- `write(state_dir, remote, client_id, client_secret, token, email, clock) -> str | None`: under `backup.lock`, None
  with nothing written when it is held, else the id of the copy it requested. Both new files are first written beside the old ones; then, in this order:
  delete `account.json`, `backup.request`, rename the new `rclone.conf`, rename the new `account.json`; `jobs` cannot
  start before the lock is free. An `OSError` before `rclone.conf` is replaced is raised and leaves the old one; one
  after it is logged by type and the id is still returned, since the account is linked.
- `other_remote(state_dir, remote) -> bool`: an `rclone.conf` with any section other than `remote`, or one that is not empty
  and has no readable section (an encrypted one). `write` then raises
  `OtherRemote` and touches nothing.
- Writes `rclone.conf` (`type = drive`, `scope = drive.file`, the client, `token` as JSON with
  `access_token`, `token_type`, `refresh_token`, `expiry` in RFC 3339) and `account.json`, each 0600 and replaced
  atomically. Only the one section is written.
- A value holding a line break is refused, so nothing can add a key to the file.

Cases (B18): `rclone config dump --config <file>` reads the remote back with the token unchanged (no network); both
files closed to group and others, under a wide umask too; a held lock writes nothing; a half-written file never
replaces the old one; a second write replaces the account. With `rclone.conf` made by hand as an `alias` remote to
directory A and then B behind one `backup_folder`: after the change the next copy arrives in B and A's copies stay.
Each write failing in turn; a second
remote, a `crypt` one over `drive`, and an encrypted file are left unchanged. A stop after each step of the order never leaves the old email beside the new account.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_account_link.py`.

## Step 7: «Cambiar cuenta» `[inline: worker unavailable]`

Files: `src/brain/signin_chat.py` (new), `src/brain/backup_taps.py`, `src/brain/bot.py`, `src/brain/__main__.py`,
`src/brain/text/es.toml`, `bot.example.toml`, `tests/test_signin_chat.py` (new), `tests/test_bot_config.py`.

- `bot.toml` gains `google_client_id`, `google_client_secret` (both optional texts, `repr=False`) and `backup_remote`
  (default `drive`; letters, digits, `_` and `-` only, else `bot` stops and names it).
- `signin_chat.SignIn` holds at most one pending sign-in in memory. The tap (owner only, step 2's check) starts one,
  replacing any other, and says «Abre {url} y escribe: {code}». With
  `other_remote` it starts none, logs a named reason and says to check `backup_remote`.
- After each poll of Telegram, when the interval has passed, it asks Google once. A token: read the email, `write`; if
  the lock is held, keep the token in memory and try again at the next poll. Once written: set `backup_asked` and
  `backup_asked_at` to the id `write` gave and say «Cuenta enlazada…». Refused, or past `expires_at` while still waiting
  for Google: say it was not linked, or that the Drive permission is missing. A token already granted is kept, whatever
  `expires_at` says, until it is written or a new tap replaces it.
- `write` raising `OSError` or `OtherRemote` drops the token, logs the error type, says it was not linked (or the
  `backup_remote` text) and is not tried again.
- The bot polls Telegram every `waiting_poll_seconds` while a sign-in is pending. No error here stops the bot.

Cases (B17, B18): the whole path against the fake Google ends with the file, the request and one message; refused and
expired say so once; `slow_down` waits longer; no client configured; Google unreachable at the start says so, and during
the wait is tried again until the code expires; a held lock delays the write and asks Google no more, past
`expires_at` too; the poll is short after a sign-in; a write that fails is said once and leaves no request behind a
retry; a second tap drops
the first code; no address; no Drive scope leaves the old `rclone.conf` untouched; another remote name starts nothing; the second user's tap starts nothing; no code, token or email in any log line or in `bot.json`. After the whole path, the dump is turned into SQL
(`pg_restore -f -`, since `-Fc` compresses) and holds no access token, refresh token, device code, client secret or
email, while the same search does find an invented item title.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_signin_chat.py tests/test_texts.py tests/test_backup_screen.py tests/test_bot_config.py tests/test_bot_updates.py`.

## Step 8: the specs, the README and the roadmap `[inline: worker unavailable]`

Files: `docs/spec-operations.md`, `docs/plan-r1.md`, `README.md`.

Write into the spec what this phase decided (the decisions table; `request_check_seconds`, `waiting_poll_seconds` and
`backup_remote` and `backup_wait_minutes` in section 7; the email in `account.json`). The README says how to make the Google OAuth client («TVs
and Limited Input devices», published «In production», the Drive API on), where its two values go, and that
`backup_folder` starts with `backup_remote` (set it first if you linked by hand), and that linking by hand again
means deleting `account.json`. Mark 9c done in the roadmap, with what you still have to check on a real
phone with your own Google client: the sign-in, the first copy, and a token refreshed a day later. No code.

Test: none; read the diff.

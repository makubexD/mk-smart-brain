# Spec: accounts

Module `accounts` of `docs/spec-roadmap.md`, release R1. Status: **written**. Section 9 lists what is deferred or
still open.

## 1. Scope

Who a user is, which chat identities are theirs, and how one user's records stay invisible to another. Every later
module inherits section 3.

R1 has one user, the owner (decided 2026-12-22). Data is still separated per user, so friends can be added later.

Not here: friend invites (later), public signup (roadmap challenge 5), web login (`screens`), contacts and their consent (`items`, ADR-14),
export (`operations`), sleep, work and holidays (`availability`).

## 2. Data

| Table | Field | Rule |
|---|---|---|
| `app_user` | `id` | uuid |
| | `display_name` | set at creation, editable |
| | `timezone` | IANA name, default `America/Lima` |
| | `status` | `active` or `disabled` |
| | `is_owner` | set by `create-owner`; at most one user; `app` cannot change it. Owner-only screens check it |
| | `created_at` | |
| `user_identity` | `user_id` | the owner of the identity |
| | `channel` | `telegram` or `whatsapp` (both from the start) |
| | `external_id` | text. Telegram: the sender's `from.id`, not the chat id |
| | `linked_at` | |
| | `blocked_at` | set when a send fails because the user blocked the bot; cleared by their next message |
| `user_setting` | `key`, `value` | one row per changed value, unique per user and key; no row means the default in code. Each module's spec names its keys. `app` reads and writes them |
| `link_code` (R2) | `code_hash` | the code itself is never stored |
| | `user_id` | the account the new channel is added to |
| | `expires_at`, `used_at` | single use |

- `user_identity` is unique on `(channel, external_id)` across all users: one chat account never belongs to two users.
- One identity per channel per user.
- `app_user` is used because `user` is a reserved word in PostgreSQL. Its `id` is the `user_id` of every other table.
- WhatsApp's `external_id` is checked against Meta's docs in the `whatsapp` spec; do not assume a phone number.

## 3. Isolation contract

From ADR-13, tested in `spikes/tenancy/`.

1. Every table carries `user_id` (`app_user` uses its `id`). References between a user's records are composite keys
   that include it.
2. Row-level security is enabled and forced on every table:
   `user_id = NULLIF(current_setting('app.user_id', true), '')::uuid`, for `USING` and `WITH CHECK`. No value, no rows.
3. `app.user_id` is set for one transaction only (`set_config(..., true)`), in one function, from a resolved identity.
   A session-wide setting on a pooled connection would leak the previous user.
4. Roles, none a superuser:

| Role | Can |
|---|---|
| `owner` | own the schema and run migrations; subject to RLS |
| `app` | the application's reads and writes; subject to RLS |
| `ticker` | read due work and `user_setting` across users, write follow-up and delivery tables only; `BYPASSRLS` |
| `resolver` | no login; `BYPASSRLS`; owns the functions in point 5 and has only the grants they need |
| `backup` | read everything, write nothing; `BYPASSRLS` |

5. Before a user is known, and for changes `app` must not make directly, narrow `SECURITY DEFINER` functions with a
   fixed `search_path` are the only way:

| Function | Returns |
|---|---|
| `resolve_identity(channel, external_id)` | `user_id` of an active user, or nothing |
| `redeem_link(code, channel, external_id)` | `user_id`, or nothing |
| `create_link_code()` | a new code for the current user |
| `unlink_identity(channel)` | removes the current user's identity, unless it is the last one |
| `owner_id()` | `user_id` of the active owner, or nothing |

   They belong to `resolver`, not `owner`: with RLS forced, a function owned by `owner` sees no rows.
   Only `app` may execute them.
6. Views use `security_invoker`. Trigger functions have a fixed `search_path`.
7. RLS lets a user write their own row, so grants limit what `app` can change: on `app_user` only
   `UPDATE (display_name, timezone)`; on `user_identity` and `link_code` no insert, update or delete. Setting
   `blocked_at` is the one exception: `UPDATE (blocked_at)` on `user_identity`.
8. A migration that changes data lifts forced RLS (`NO FORCE`) inside its own transaction and restores it,
   or it would silently update no rows.

Still open from Phase 0, for their modules to close: the spike's follow-up tables have no `user_id`, `ticker` writes
are untested (`follow-up`, `delivery`), and `app` can edit `currency` and `kind` of an item (`ledger`). An item's
state is closed: `spec-items.md` section 4.

## 4. Flows

Bot text is Spanish. Only private chats are answered; groups are ignored.

**Setting up.** `setup-database` creates the roles and grants. It refuses DSNs that name different servers or databases
(`dbname`, `service`, `host`, `hostaddr` and `port` as written), and any role membership it did not plan, in either direction.

**The user.** A command on the server, `create-owner --telegram-id <id> --name <name>`. It refuses if a user exists.
There is no signup in the bot.

**Stranger.** No answer, no account, nothing stored.

When invitations are added, someone opening an invite link that no longer works gets «Este bot es privado.»

**Link WhatsApp (R2).** In Telegram, `/vincular` gives a `wa.me` link with a code prefilled, valid 10 minutes. The
user sends it from WhatsApp, which also opens the free 24-hour window.

> WhatsApp vinculado. Verás las mismas cosas en los dos.

An unknown WhatsApp number without a valid code gets no answer. If the number already belongs to another
user, linking fails. Accounts are never merged.

**Unlink.** `/desvincular` removes one channel and asks for confirmation. The last channel cannot be removed.

**Lost chat account.** A server command, `relink --user <id> --telegram-id <id>`, run by the owner.

**Disable.** A server command. A disabled user's messages get no answer and they receive no reminders. Their
data stays. `enable --user <id>` undoes it.

## 5. How the bots and the API reach data (P3)

The roadmap's R1 has no outside client. The Telegram and WhatsApp adapters run inside the backend: they resolve the
sender, then call the same operations the REST API will expose. API keys arrive with the API, the last phase of R1
(ADR-10: hashed, scoped to one user, rotatable).

This reads ADR-10's "bots use only the API" as "the same operations", not HTTP calls inside one program.

The trust is: Telegram says who sent an update, and we receive updates by long polling with our own token. WhatsApp
webhooks must have their signature checked before the sender is believed.

## 6. Privacy and safety

- Logs carry `user_id`, never `external_id`, names, codes or message text.
- Redeeming a link code is rate limited per sender.
- Telegram and database credentials come from the environment or files, never from the repo.

## 7. Acceptance

Each is an automated test against a real PostgreSQL. The first five extend `spikes/tenancy/test_tenancy.py`.

| # | Given | Then |
|---|---|---|
| A1 | two users with data | each reads only their own rows in every table and view |
| A2 | no `app.user_id` | every table returns zero rows, also as `owner` |
| A3 | a finished transaction, same connection | zero rows again |
| A4 | user B | cannot update, insert as, or reassign anything of user A |
| A5 | the roles | none is superuser; only `ticker`, `resolver`, `backup` bypass RLS; `resolver` cannot log in |
| A6 | a new table | a test fails if it lacks `user_id` or forced RLS |
| A7 | an identity already linked | linking it to another user fails |
| A8 | a used or expired link code (R2) | no identity |
| A9 | two redemptions of one code at once (R2) | exactly one succeeds |
| A10 | an unknown sender | no reply, nothing stored |
| A11 | a disabled user | not resolved |
| A12 | a user already exists | `create-owner` is refused |
| A13 | a user with one channel | unlinking it is refused |
| A14 | the same Telegram update twice | one effect |
| A15 | `ticker` | reads identities, time zones and settings; cannot write them |
| A16 | `app`, as any user | setting `status` fails |
| A17 | `app`, as any user | a direct insert or delete on `user_identity` or `link_code` fails |

## 8. Boundaries

- **Always:** set the user through the one function; add the RLS test with each new table.
- **Ask first:** a new role, a new pre-login function, any new grant to `ticker`.
- **Never:** create an account from a chat message; merge accounts; log message text.

## 9. Deferred and open

| # | Question | Proposed |
|---|---|---|
| P3 | API keys in R1? | **Decided** 2026-12-22: yes, with a REST API as the last phase of R1 (`plan-r1.md`) |
| P4 | Deleting an account, when the ledger forbids deletes | R1: disable only. Before a second user: an owner-run purge of everything of one user |
| P5 | Can the admin see a friend's data? | Later, with invites: not through the app; whoever runs the server can, and friends are told so |

Decided 2026-12-22: the time zone is one setting per user. A traveller writes where they are («estoy en Madrid»), the bot
asks to confirm, and reminder hours follow that zone until changed back. Calming reminders during a trip belongs to
`availability` and `follow-up` (roadmap section 8).

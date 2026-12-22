# Spec: accounts

Module `accounts` of `docs/spec-roadmap.md`, release R1. Status: **draft**. Points marked (P1) to (P6) are proposals
the owner has not decided (section 9).

## 1. Scope

Who a user is, which chat identities are theirs, and how one user's records stay invisible to another. Every later
module inherits section 3.

Not here: public signup (roadmap challenge 5), web login (`screens`), contacts and their consent (`items`, ADR-14),
export (`operations`), sleep, work and holidays (`availability`).

## 2. Data

| Table | Field | Rule |
|---|---|---|
| `app_user` | `id` | uuid |
| | `display_name` | from the chat profile at signup, editable |
| | `timezone` | IANA name, default `America/Lima` |
| | `status` | `active` or `disabled` |
| | `is_admin` | may invite. True only for the owner |
| | `created_at` | |
| `user_identity` | `user_id` | the owner of the identity |
| | `channel` | `telegram` or `whatsapp` (both from the start) |
| | `external_id` | text. Telegram: the sender's `from.id`, not the chat id |
| | `linked_at` | |
| | `blocked_at` | set when a send fails because the user blocked the bot; cleared by their next message |
| `link_code` | `code_hash` | the code itself is never stored |
| | `kind` | `invite` (new account) or `link` (add a channel) |
| | `user_id` | the user who created it; for `link`, also the account it adds to |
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
| `ticker` | read due work across users, write follow-up and delivery tables only; `BYPASSRLS` |
| `resolver` | no login; `BYPASSRLS`; owns the functions in point 5 and has only the grants they need |
| `backup` | read everything, write nothing; `BYPASSRLS` |

5. Before a user is known, and for changes `app` must not make directly, narrow `SECURITY DEFINER` functions with a
   fixed `search_path` are the only way:

| Function | Returns |
|---|---|
| `resolve_identity(channel, external_id)` | `user_id` of an active user, or nothing |
| `redeem_invite(code, channel, external_id, name)` | new `user_id`, or nothing |
| `redeem_link(code, channel, external_id)` | `user_id`, or nothing |
| `create_code(kind)` | a new code for the current user; `invite` only if `is_admin` |
| `unlink_identity(channel)` | removes the current user's identity, unless it is the last one |

   They belong to `resolver`, not `owner`: with RLS forced, a function owned by `owner` sees no rows.
   Only `app` may execute them.
6. Views use `security_invoker`. Trigger functions have a fixed `search_path`.
7. RLS lets a user write their own row, so grants limit what `app` can change: on `app_user` only
   `UPDATE (display_name, timezone)`; on `user_identity` and `link_code` no insert, update or delete. Setting
   `blocked_at` is the one exception: `UPDATE (blocked_at)` on `user_identity`.
8. A migration that changes data lifts forced RLS (`NO FORCE`) inside its own transaction and restores it,
   or it would silently update no rows.

Still open from Phase 0, for their modules to close: the spike's follow-up tables have no `user_id`, `ticker` writes
are untested (`follow-up`, `delivery`), and `app` can edit `status`, `currency` and `kind` of an item (`items`,
`ledger`).

## 4. Flows

Bot text is Spanish. Only private chats are answered; groups are ignored.

**First user.** A command on the server, `create-owner --telegram-id <id> --name <name>`. It refuses if an admin
exists.

**Invite (P1).** The admin sends `/invitar`:

> Enlace para una persona. Vence en 48 horas y sirve una sola vez:
> https://t.me/<bot>?start=<code>

The guest opens it and presses Start:

> Hola, Ana. Ya tienes tu cuenta. Otros usuarios no ven tus cosas; quien administra el servidor sí podría.
> Escribe lo que no quieras olvidar, por ejemplo: «pagar la luz el viernes».

The code is at least 128 random bits in base64url. Telegram allows `A-Z a-z 0-9 _ -`, up to 64 characters.

**Stranger, or a used or expired code (P2).** No account, and nothing they wrote is stored:

> Este bot es privado. Necesitas una invitación.

At most one such reply per sender per day.

**Already registered, opens an invite.** Nothing changes, the code stays unused:

> Ya tienes una cuenta.

**Link WhatsApp (R2).** In Telegram, `/vincular` gives a `wa.me` link with a code prefilled, valid 10 minutes. The
user sends it from WhatsApp, which also opens the free 24-hour window.

> WhatsApp vinculado. Verás las mismas cosas en los dos.

An unknown WhatsApp number without a valid code gets the stranger reply. If the number already belongs to another
user, linking fails. Accounts are never merged.

**Unlink.** `/desvincular` removes one channel and asks for confirmation. The last channel cannot be removed.

**Lost chat account.** A server command, `relink --user <id> --telegram-id <id>`, run by the owner.

**Disable.** A server command. A disabled user's messages get the stranger reply and they receive no reminders. Their
data stays.

## 5. How the bots and the API reach data (P3)

The roadmap's R1 has no outside client. The Telegram and WhatsApp adapters run inside the backend: they resolve the
sender, then call the same operations the REST API will expose. No API keys in R1. They arrive with the first outside
client (ADR-10: hashed, scoped to one user, rotatable).

This reads ADR-10's "bots use only the API" as "the same operations", not HTTP calls inside one program.

The trust is: Telegram says who sent an update, and we receive updates by long polling with our own token. WhatsApp
webhooks must have their signature checked before the sender is believed.

## 6. Privacy and safety

- Logs carry `user_id`, never `external_id`, names, codes or message text.
- Redeeming is rate limited per sender.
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
| A8 | a used or expired code | no account, no identity |
| A9 | two redemptions of one code at once | exactly one succeeds |
| A10 | an unknown sender | nothing stored beyond the rate limit, one reply per day |
| A11 | a disabled user | not resolved |
| A12 | a non-admin | `/invitar` is refused |
| A13 | a user with one channel | unlinking it is refused |
| A14 | the same Telegram update twice | one effect |
| A15 | `ticker` | reads identities and time zones; cannot write them |
| A16 | `app`, as any user | setting `is_admin` or `status` fails |
| A17 | `app`, as any user | a direct insert or delete on `user_identity` or `link_code` fails |

The rate limit for A10 keeps sender ids in memory only.

## 8. Boundaries

- **Always:** set the user through the one function; add the RLS test with each new table.
- **Ask first:** a new role, a new pre-login function, any new grant to `ticker`.
- **Never:** create an account from an unknown sender; merge accounts; log message text.

## 9. Open decisions

| # | Question | Proposed |
|---|---|---|
| P1 | How do friends get in? | Invite link from the admin, single use, 48 hours |
| P2 | What does a stranger see? | One short refusal a day, nothing stored |
| P3 | API keys in R1? | No, until an outside client exists |
| P4 | Deleting an account, when the ledger forbids deletes | R1: disable only. Before the first friend: an owner-run purge of everything of one user |
| P5 | Can the admin see a friend's data? | Not through the app. Whoever runs the server and database can, and friends are told so |
| P6 | Time zone of a traveller | One setting per user, changed by hand |

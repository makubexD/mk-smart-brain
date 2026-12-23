# Plan: R1 phase 2, items

Phase 2 of `docs/plan-r1.md`. Spec: `docs/spec-items.md`. Branch: `feat/r1-items`, from `main`.

Covers items B1-B5, B6 (one-off), B8-B16 and B18, and writes the starting categories for a new user. B7, B17 and B6
for repeating items are phase 5. No command or button yet (phase 8): this phase is the database and the Python
operations.

## Rules for every step

- Claude only: nothing goes to `mk-exec`. Commit trailer: `Route: inline:worker unavailable`.
- Test first. Data is invented; no secrets or personal data in any file (the repository is public).
- Logs carry `user_id` and ids, never titles, notes, names or message text. Error messages carry none of these either.
- No `now()`, `current_date` or `current_timestamp` in SQL; Python passes the instant in.
- A step is accepted only when the whole suite also passes: `bash scripts/pg.sh uv run pytest -q`.
- Every operation is a pair, as `Registry.get` and `value` are: `name(conn, user_id, ...)` opens `as_user` and calls
  `name_in(conn, user_id, ...)`, which calls `require_user` and does the work, so operations can be combined.
- Something the user cannot see or does not exist raises `NotFound`; a value that cannot be accepted raises
  `ValueError` (`brain/errors.py`). An `_in` function that turns a database error into one of these runs all its writes in one savepoint
  (`with conn.transaction()`), catches the error outside that block and raises `from None`: a failed operation writes
  nothing and the caller's transaction stays usable.
- A two-connection case holds the first transaction open and commits only once `pg_locks` shows the second one waiting
  (`NOT granted`), as `test_two_concurrent_unlinks_leave_one_channel` does, without its `locktype = 'advisory'` filter.

## Decisions made in this plan

The spec does not settle these. Change any of them here before `/next`.

| Choice | Value |
|---|---|
| `complete_item` with a new key on an item that is not open | changes nothing, returns nothing |
| `occurrence_on` | `complete_item` takes and stores it now; phase 2 always passes null |
| Order of the open list | earliest first, past ones included, none last, then `created_at`, then `id`. An item's date is its `due`, else `on`, else `start`; a range counts from `first_day`, `at` as its day in the user's zone. Done and dropped: `closed_at` descending, then `id` |
| Several categories match a message (phase 7) | the word that comes first in the message wins; categories have no order |
| At most one `counterparty` on a money item | phase 3, when money exists |
| Matching a word to a name | in Python; ignores case and accents, but keeps «ñ» |
| Archived people and projects | left out of lists and matching unless asked; can still be attached by id |
| Starting categories | the file in step 6 |

## Step 1: Operations that can be combined `[inline: worker unavailable]`

Files: `src/brain/settings.py`, `src/brain/accounts.py`, `tests/test_settings.py`, `tests/test_resolver.py`.

Create branch `feat/r1-items` from `main` first, unless it already exists. Split `Registry.set_value` and `reset`, and
`accounts.set_timezone` and `set_display_name`, into the public function and `set_value_in`, `reset_in`,
`set_timezone_in`, `set_display_name_in`. No change in behaviour.

Cases: two of the `_in` functions inside one `as_user` both apply; an exception after them undoes both; each `_in`
function outside `as_user`, or inside another user's, raises and writes nothing.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_settings.py tests/test_resolver.py`

## Step 2: Keys between per-user tables `[inline: worker unavailable]`

Files: `tests/test_isolation.py`.

`check_composite_keys(conn)`, beside `check_row_security`: every foreign key in `public` that does not point at
`app_user` must pair a `NOT NULL` `user_id` with `user_id`, and a key to `app_user` must be exactly `user_id` to `id`.
Foreign key checks bypass row security. Add it to `test_the_schema_passes` and its faults to
`test_the_check_reports_each_fault`.

Cases: the current schema passes; reported: a key on the other table's `id` alone, swapped columns (`user_id` to `id`),
a nullable `user_id` in such a key, a second column referencing `app_user`. In a test of its own, a key on
`(user_id, id)` is not reported.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_isolation.py`

## Step 3: Item tables and grants `[inline: worker unavailable]`

Files: `src/brain/migrations/0003_items.sql`, `tests/seed.py`, `tests/test_isolation.py`, `tests/test_items_schema.py`,
`tests/test_setup.py`.

`test_setup.py` expects exactly 2 applied migrations: compare with the number of `*.sql` files in
`brain.db.migrate.MIGRATIONS` instead.

The eight tables of `spec-items.md` section 2: `category`, `project`, `person`, `item`, `item_date`, `item_person`,
`item_link`, `completion`. Each has `id uuid` and `user_id` (referencing `app_user`), forced row security with the
policy of `0001_accounts.sql`, and `UNIQUE (user_id, id)` where another table references it. Every reference between
them is a composite key with `user_id`, and `user_id` is `NOT NULL`. Every unique key of a child table starts with
`user_id`, or a key error would tell one user about another's rows. Index `completion (user_id, item_id)` and
`item_link (user_id, item_b)`. «Not blank» is `~ '\S'` (`btrim` misses tabs and newlines). `also_called` is `NOT NULL`
with no null element.

| Table | Constraints |
|---|---|
| `category`, `project`, `person` | name not blank; `also_called text[]`, default empty |
| `category`, `project` | unique index on `(user_id, lower(name))` |
| `item` | title not blank; `state` default `open`; `closed_at` set exactly when not open; `proof` default `none`; `source_text` not null, default empty; `source_key` null unless made from a message, unique `(user_id, source_key)`; `category_id` with `ON DELETE SET NULL (category_id)`, so `user_id` stays |
| `item_date` | unique `(user_id, item_id, role)`; `at` and no day, or no `at` and both days with `first_day <= last_day` (test each day `IS NOT NULL`: a `CHECK` passes on null) |
| `item_person` | unique `(user_id, item_id, person_id, role)`; role one of the four |
| `item_link` | `item_a < item_b`, unique `(user_id, item_a, item_b)` |
| `completion` | `done_on` not null; `occurrence_on`; `request_key` not null, unique `(user_id, request_key)`; `note`; `recorded_at`; `undone_at` |

| Table | `app` may |
|---|---|
| `category` | select, insert, update `(name, also_called)`, delete |
| `project` | select, insert, update `(name, also_called, archived_at)` |
| `person` | select, insert, update `(name, also_called, phone, telegram_username, note, archived_at)` |
| `item` | select; insert every column but `state` and `closed_at`; update the content columns and `updated_at` |
| `item_date`, `item_person`, `item_link` | select, insert, delete |
| `completion` | select, update `(note)` |

Content columns: `title`, `note`, `category_id`, `project_id`, `is_private`, `urgent`, `proof`, `also_called`.

`seed.py` gains one function per table. `item_link` needs a second item, so the control in
`test_a_user_cannot_touch_another_users_rows` becomes `rowcount >= 1`.

Cases: B1 (user B's person, category or project id raises `ForeignKeyViolation`, as `app`); B2 (`app` updating `state`,
`closed_at`, `source_text` or `source_key`, deleting an item, or inserting, deleting or changing `completion` other
than `note` raises `InsufficientPrivilege`); B14 at table level (deleting a category leaves its items, uncategorised);
refused dates: all empty, only `first_day`, only `last_day`, `at` with a day, a backwards range; the link,
duplicate-name, duplicate-source-key, blank and null-word constraints each refuse a bad row; two items with no source
key are accepted.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_items_schema.py tests/test_isolation.py tests/test_setup.py`

## Step 4: State functions `[inline: worker unavailable]`

Files: `src/brain/migrations/0004_item_states.sql`, `tests/test_item_states_schema.py`.

Three `SECURITY DEFINER` functions, owned by `owner`, `search_path = pg_catalog, public, pg_temp`, `EXECUTE` revoked
from `PUBLIC` and granted to `app`. Each first locks the item (`FOR UPDATE`); an item it cannot see changes nothing.
Qualify parameters with the function name, as `0002_resolver.sql` does. `closed_at` and `updated_at` are set from `at`.

| Function | Does |
|---|---|
| `complete_item(item_id, completion_id, request_key, done_on, at, occurrence_on)` | first looks up the key among the user's completions: on this item, returns its id; on another, raises (`unique_violation`), whatever the item's state. Then, if the item is open: writes the completion, sets `done`, returns its id. Otherwise returns null |
| `drop_item(item_id, at)` | open to `dropped`; returns whether it changed |
| `reopen_item(item_id, completion_id, at)` | with a completion of this item not yet undone: sets `undone_at`, and a `done` item opens. With null: a `dropped` item opens. Returns whether it changed |

Cases: B3 (as user B, with A's real live completion id and A's really dropped item, and with no user set, nothing
changes); B4; B5; B6 one-off (the same key twice, also from two connections at once: one completion, the same id); a key
of another item raises with the target open and closed; a second key on a done item writes nothing; a dropped item
cannot be completed; drop then reopen; reopen with a completion of another item, or twice, changes nothing.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_item_states_schema.py tests/test_isolation.py`

## Step 5: Categories, projects and people `[inline: worker unavailable]`

Files: `src/brain/errors.py`, `src/brain/lists.py`, `tests/test_lists.py`.

Add, rename, set the words of, list; remove a category; archive and restore a project or a person; edit a person's
phone, Telegram username and note. Ids are made in Python. `match(conn, user_id, kind, word)` returns the ids whose
name or `also_called` word equals `word`, ignoring case and accents except «ñ»; the caller links only when there is
exactly one. The comparison is a pure `normalise(text)` over one load of names and words, which steps 10 and phase 7
reuse. Names and words are cleaned by
one helper, also used by items: strip and NFC, blanks refused, no duplicate words. A name held by an
archived project says so and carries its id.

Cases: a blank name and a second category or project with the same name in another case raise `ValueError`; two people
may share a name; B16 (two people matching one word both come back); «Maria» matches «María»; «ano» does not match
«año», also written as `n` plus U+0303; a blank word is refused; archived entries are left out unless asked; another
user's id raises `NotFound`; after a caught duplicate name, another `_in` call in the same transaction commits.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_lists.py`

## Step 6: Starting categories `[inline: worker unavailable]`

Files: `src/brain/data/categories.es.toml`, `src/brain/lists.py`, `src/brain/admin.py`, `tests/test_admin.py`,
`tests/test_lists.py`.

`lists.seed_categories(conn, user_id, at)` reads the file and adds its categories; `admin.NEW_USER_SEEDS` calls it. The
file ships in the package and is read every time. Its starting content:

| Category | Words |
|---|---|
| salud | cita, médico, doctor, clínica, seguro, análisis, gastro, pastillas |
| casa | departamento, foco, remodelación, limpiar, reparar |
| trabajo | oficina, reunión, informe, objetivos |
| dinero | pagar, deuda, debo, factura, recibo, banco |
| familia | mamá, papá, hermano, hermana |
| mascota | gato, perro, arena, veterinario |
| compras | comprar |
| trámites | trámite, documento, DNI, pasaporte |

Cases: `create-owner` leaves the user with exactly the file's categories and words, among them «salud» with «gastro»;
the file has no repeated name; the
existing tests of a failing seed still leave no user.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_admin.py tests/test_lists.py`

## Step 7: Create an item `[inline: worker unavailable]`

Files: `src/brain/items.py`, `tests/test_items_create.py`.

`Day(first, last)` and `At(instant)` are the two shapes of a date; a naive instant is refused.
`source_key(channel, message_id, position)`. `create(conn, user_id, at, title, ...)` takes the content fields,
`source_text`, `source_key`, `dates` by role and `people` as `(person_id, role)`, and returns `Created(item_id, new)`;
`new` is false on a repeat, so later phases add nothing to it. A blank
title takes `source_text`; both blank is refused. With a `source_key` already used (`ON CONFLICT DO NOTHING`) it
returns that item with `new` false and writes nothing.

Cases: every field is stored; B8 (the same source message twice, also from two connections at once: one item, `new` true
then false, and the dates and people are not doubled); B9; B12 at storage (no date is accepted); another user's person,
category or project raises `NotFound` and leaves no item; a bad role or a backwards range raises `ValueError` and leaves no item; the same
failures of `create_in`, caught inside one `as_user` that then commits, leave no item.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_items_create.py`

## Step 8: Edit and link `[inline: worker unavailable]`

Files: `src/brain/items.py`, `tests/test_items_edit.py`.

`edit(conn, user_id, item_id, at, **fields)` accepts the content fields only. `set_date(..., role, value)` (null removes
it), `add_person`, `remove_person`, `link`, `unlink`. Each starts with one helper that sets `updated_at` on the item and
raises `NotFound` if no row changed, before any other table is touched: it serialises two edits of one item, and is
where phase 5 hooks in. A link touches both items, in id order. `link` orders the pair; linking twice changes nothing;
an item with itself is refused.

Cases: B13; B15 (`source_text` unchanged after every edit; `edit` refuses `state`, `source_text` and unknown names); a
done item can be edited; replacing a date keeps one per role, also from two connections at once; another user's item
raises `NotFound`, also with a role, person or link that already exists there; after a backwards range given to
`set_date_in` is caught and the transaction commits, the old date and `updated_at` are unchanged.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_items_edit.py`

## Step 9: Done, drop, undo and notes `[inline: worker unavailable]`

Files: `src/brain/states.py`, `tests/test_states.py`.

`done(conn, user_id, item_id, request_key, at, done_on=None)` calls `complete_item` with a new id and returns
`Done(completion_id, new)`, `new` true when that id came back, or nothing for an item that is not open; a key used on
another item raises `ValueError`; `done_on` defaults to the day of
`at` in the user's zone and may not be later than it. `drop`, `undo_done(item_id, completion_id)`, `undo_drop` and
`set_note(completion_id, text)` (blank clears it).

Cases: B4, B5, B6 one-off through these functions (`new` true, then false); `done_on` near midnight is the user's day,
not UTC's; a past day is kept and a future day refused; B18 (the note can be added and corrected later); another user's
item or completion raises `NotFound`.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_states.py`

## Step 10: View and list `[inline: worker unavailable]`

Files: `src/brain/views.py`, `tests/test_views.py`.

`get(conn, user_id, item_id)` returns the item with its dates, people, category, project, links, completions and
unlinked mentions: other open, unlinked items whose title or note contains this item's title or an `also_called` word as
whole words, matched as in step 5; a title or word with no letter or digit is skipped. The completions include the
undone ones. `listing(conn, user_id, at, state='open', category_id=None, project_id=None, person_id=None, between=None,
limit=None, offset=0)` lists items in the order of the decisions table, reading the dates and people of the page in one
query each; `between` is a pair of days and keeps items with a date touching it. `is_overdue(item, zone, at)`: open and
its `due` passed (`last_day` before today in that zone, or the instant passed).

Cases: B10 (the zone changes, the days do not); B11 (in Lima, 23:30 on the last day is not overdue, 00:00 the next day
is); B12 (never overdue); B13 from both sides; B14; a done or dropped
item is listed only when asked and is never overdue; each filter, alone and together; an instant near midnight falls on
the user's day in `between`; two pages neither repeat nor skip an item, also with two closed at
the same instant; the order holds across an overdue item, several roles, a range and an instant; a mention appears, and disappears once linked or
closed; a title of only «?» matches nothing; another user sees nothing.

Test: `bash scripts/pg.sh uv run pytest -q tests/test_views.py`

## Notes for later phases

- Phase 3: `complete_item` and `reopen_item` are replaced in place (same signature). A request key starting `ledger:`
  must be refused from anywhere but `ledger`, since API clients choose keys in phase 10.
- Phase 5: step 8's helper is where «any edit is a response» and the `next_fire_at` recompute go. Write the `follow_up`
  row and move dates only when `Created.new` or `Done.new` is true. `complete_item` already takes `occurrence_on`.
- Phase 7: add parts only when `Created.new` is true (P20). Reuse step 5's `normalise` and its one load of names and
  words.

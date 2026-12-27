import logging
import tomllib
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from brain import accounts, admin, api_keys, lists, schedule
from brain.__main__ import main
from brain.clock import FixedClock
from brain.db.session import connect
from conftest import PASSWORDS

NAME, TELEGRAM, OTHER_TELEGRAM = "Zoila", "555000111", "555000222"
CREATE = ["create-owner", "--telegram-id", TELEGRAM, "--name", NAME]
FIXED = FixedClock(datetime(2026, 1, 1, tzinfo=UTC))


@pytest.fixture
def database(fresh_database, tmp_path, monkeypatch):
    """A migrated database and a configuration that points the commands at it."""
    directory = tmp_path / "config"
    directory.mkdir(mode=0o700)
    path = directory / "config.toml"
    dsn = make_conninfo(fresh_database, user="owner", password=PASSWORDS["owner"])
    app_dsn = make_conninfo(fresh_database, user="app", password=PASSWORDS["app"])
    path.write_text(f"owner_dsn = '''{dsn}'''\napp_dsn = '''{app_dsn}'''\n", encoding="utf-8")
    path.chmod(0o600)
    monkeypatch.setenv("BRAIN_CONFIG_DIR", str(directory))
    return fresh_database


def rows(database, query, params=None):
    with psycopg.connect(database) as conn:
        return conn.execute(query, params).fetchall()


def users(database):
    return rows(database, "SELECT id, display_name, is_owner, status FROM app_user ORDER BY created_at")


def identities(database):
    return rows(database, "SELECT user_id, channel, external_id, blocked_at FROM user_identity ORDER BY external_id")


def forced(database):
    return rows(database, "SELECT relforcerowsecurity FROM pg_class WHERE oid = 'app_user'::regclass")[0][0]


def owner_id(database):
    return users(database)[0][0]


def test_create_owner_makes_one_user_with_its_identity(database):
    assert main(CREATE) == 0

    user_id = owner_id(database)
    assert users(database) == [(user_id, NAME, True, "active")]
    assert identities(database) == [(user_id, "telegram", TELEGRAM, None)]
    assert forced(database)


def test_create_owner_gives_the_starting_categories(database):
    assert main(CREATE) == 0

    stored = dict(rows(database, "SELECT name, also_called FROM category"))
    written = tomllib.loads(lists.CATEGORIES.read_text("utf-8"))["category"]
    assert stored == {category["name"]: category["words"] for category in written}
    assert "gastro" in stored["salud"]
    assert rows(database, "SELECT DISTINCT user_id FROM category") == [(owner_id(database),)]


def test_create_owner_gives_the_starting_week(database):
    assert main(CREATE) == 0

    stored = rows(database, "SELECT kind, weekdays, starts, ends FROM week_block")
    preset = [(block.kind, list(block.weekdays), block.starts, block.ends) for block in schedule.PRESET]
    assert sorted(stored) == sorted(preset)
    assert rows(database, "SELECT DISTINCT user_id FROM week_block") == [(owner_id(database),)]


def test_a_second_create_owner_is_refused_and_changes_nothing(database, capsys):
    main(CREATE)
    before = users(database), identities(database)

    assert main(["create-owner", "--telegram-id", OTHER_TELEGRAM, "--name", "Other"]) == 1
    assert "already exists" in capsys.readouterr().err
    assert (users(database), identities(database)) == before
    assert forced(database)


def test_two_concurrent_calls_make_one_user(database):
    def create(telegram_id):
        try:
            admin.create_owner(telegram_id, NAME, clock=FIXED)
        except admin.AdminError:
            return False
        return True

    with ThreadPoolExecutor(max_workers=2) as pool:
        made = sorted(pool.map(create, [TELEGRAM, OTHER_TELEGRAM]))

    assert made == [False, True]
    assert len(users(database)) == 1
    assert forced(database)


def test_a_failing_seed_function_leaves_no_user(database, monkeypatch):
    def fail(conn, user_id, at):
        raise RuntimeError

    monkeypatch.setattr(admin, "NEW_USER_SEEDS", [fail])

    with pytest.raises(RuntimeError):
        admin.create_owner(TELEGRAM, NAME, clock=FIXED)

    assert users(database) == identities(database) == []
    assert forced(database)


def test_a_seed_function_runs_as_the_new_user(database, monkeypatch):
    seen = []

    def look(conn, user_id, at):
        seen.append((conn.execute("SELECT id FROM app_user").fetchall(), user_id, at))

    monkeypatch.setattr(admin, "NEW_USER_SEEDS", [look])
    admin.create_owner(TELEGRAM, NAME, clock=FIXED)

    user_id = owner_id(database)
    assert seen == [([(user_id,)], user_id, FIXED.now())]


@pytest.mark.parametrize(
    "telegram_id, name", [("@zoila", NAME), ("", NAME), ("000555", NAME), ("1" * 20, NAME), (TELEGRAM, "  ")]
)
def test_a_bad_telegram_id_or_name_is_refused(database, telegram_id, name):
    assert main(["create-owner", "--telegram-id", telegram_id, "--name", name]) == 1
    assert users(database) == []


def test_relink_replaces_the_telegram_identity(database):
    main(CREATE)
    user_id = owner_id(database)
    with psycopg.connect(database) as conn:
        conn.execute("UPDATE user_identity SET blocked_at = '2026-01-02Z'")

    assert main(["relink", "--user", str(user_id), "--telegram-id", OTHER_TELEGRAM]) == 0
    assert identities(database) == [(user_id, "telegram", OTHER_TELEGRAM, None)]


def test_relink_to_an_id_linked_elsewhere_fails(database, capsys):
    main(CREATE)
    user_id, other = owner_id(database), uuid.uuid4()
    with psycopg.connect(database) as conn:
        conn.execute("INSERT INTO app_user (id, display_name, created_at) VALUES (%s, 'B', '2026-01-02Z')", [other])
        conn.execute(
            "INSERT INTO user_identity (user_id, channel, external_id, linked_at)"
            " VALUES (%s, 'telegram', %s, '2026-01-02Z')",
            [other, OTHER_TELEGRAM],
        )
    before = identities(database)

    assert main(["relink", "--user", str(user_id), "--telegram-id", OTHER_TELEGRAM]) == 1
    error = capsys.readouterr().err
    assert "another user" in error and OTHER_TELEGRAM not in error
    assert identities(database) == before


def test_a_disabled_user_is_not_resolved(database):
    main(CREATE)

    assert main(["disable", "--user", str(owner_id(database))]) == 0

    with connect(make_conninfo(database, user="app", password=PASSWORDS["app"])) as conn:
        assert accounts.resolve_identity(conn, "telegram", TELEGRAM) is None


@pytest.mark.parametrize("disabled_first", [True, False])
def test_enable_resolves_the_user_again(database, capsys, disabled_first):
    main(CREATE)
    user = str(owner_id(database))
    if disabled_first:
        main(["disable", "--user", user])

    assert main(["enable", "--user", user]) == 0

    assert f"enabled user {user}" in capsys.readouterr().out
    with connect(make_conninfo(database, user="app", password=PASSWORDS["app"])) as conn:
        assert accounts.resolve_identity(conn, "telegram", TELEGRAM) is not None


@pytest.mark.parametrize("user", [str(uuid.UUID(int=9)), "not-an-id"])
@pytest.mark.parametrize("command", [["disable"], ["enable"], ["relink", "--telegram-id", OTHER_TELEGRAM]])
def test_an_unknown_user_fails(database, capsys, command, user):
    main(CREATE)
    before = users(database), identities(database)

    assert main([*command, "--user", user]) == 1
    assert "no such user" in capsys.readouterr().err
    assert (users(database), identities(database)) == before


def test_output_and_logs_carry_no_chat_id_or_name(database, capsys, caplog):
    caplog.set_level(logging.DEBUG)

    main(CREATE)
    main(CREATE)
    user = str(owner_id(database))
    main(["relink", "--user", user, "--telegram-id", OTHER_TELEGRAM])
    main(["disable", "--user", user])

    output = capsys.readouterr()
    text = output.out + output.err + caplog.text
    assert not any(value in text for value in (NAME, TELEGRAM, OTHER_TELEGRAM))


def test_an_unquoted_name_is_refused_without_echoing_it(database, capsys):
    with pytest.raises(SystemExit):
        main([*CREATE, "Apellido"])

    assert "Apellido" not in capsys.readouterr().err
    assert users(database) == []


def test_an_unexpected_error_shows_only_its_type(database, capsys):
    assert main(["create-owner", "--telegram-id", TELEGRAM, "--name", NAME + "\udcff"]) == 1

    error = capsys.readouterr().err
    assert "unexpected UnicodeEncodeError" in error and NAME not in error
    assert users(database) == []


def output_of(capsys, arguments, status=0):
    assert main(arguments) == status
    captured = capsys.readouterr()
    return captured.out if status == 0 else captured.err


def made_key(capsys, *arguments):
    [key] = [line for line in output_of(capsys, ["create-api-key", *arguments]).splitlines() if "brain_" in line]
    return key


def resolved(database, key):
    with connect(make_conninfo(database, user="app", password=PASSWORDS["app"])) as conn:
        return api_keys.resolve(conn, key)


@pytest.mark.parametrize("private", [False, True])
def test_create_api_key_prints_a_key_of_the_owner(database, capsys, caplog, private):
    caplog.set_level(logging.DEBUG)
    main(CREATE)
    capsys.readouterr()

    out = output_of(capsys, ["create-api-key", "--name", "casa", *(["--private"] if private else [])])

    key = next(line for line in out.splitlines() if api_keys.well_formed(line))
    holder = resolved(database, key)
    assert (holder.user_id, holder.see_private) == (owner_id(database), private)
    assert "not be shown again" in out
    assert key not in caplog.text


def test_list_api_keys_shows_each_live_key_and_never_the_key(database, capsys):
    main(CREATE)
    assert output_of(capsys, ["list-api-keys"]).endswith("no keys\n")
    casa = made_key(capsys, "--name", "casa", "--private")
    visa = made_key(capsys, "--name", "visa")
    with psycopg.connect(database) as conn:
        conn.execute("UPDATE api_key SET created_at = '2026-01-02 15:00Z', last_used_at = NULL")
        conn.execute("UPDATE api_key SET last_used_at = '2026-01-03 13:15Z' WHERE name = 'casa'")

    out = output_of(capsys, ["list-api-keys"])

    # In the owner's time zone, America/Lima.
    assert out.splitlines() == [
        "casa · private · created 2026-01-02 10:00 · last used 2026-01-03 08:15",
        "visa · no private · created 2026-01-02 10:00 · never used",
    ]
    assert casa not in out and visa not in out


def test_revoke_api_key_stops_the_key(database, capsys):
    main(CREATE)
    key = made_key(capsys, "--name", "casa")

    out = output_of(capsys, ["revoke-api-key", "--name", "casa"])

    assert key not in out
    assert resolved(database, key) is None
    assert output_of(capsys, ["list-api-keys"]) == "no keys\n"


def test_a_taken_or_bad_name_is_refused_without_echoing_it(database, capsys):
    main(CREATE)
    main(["create-api-key", "--name", "secreta"])
    capsys.readouterr()

    for name in ("secreta", "x" * 41):
        error = output_of(capsys, ["create-api-key", "--name", name], status=1)
        assert name not in error and "brain_" not in error
    assert len(rows(database, "SELECT id FROM api_key")) == 1


@pytest.mark.parametrize("name", ["otra", " "])
def test_revoking_an_unknown_name_fails(database, capsys, name):
    main(CREATE)
    main(["create-api-key", "--name", "casa"])
    capsys.readouterr()

    error = output_of(capsys, ["revoke-api-key", "--name", name], status=1)

    assert "otra" not in error
    assert rows(database, "SELECT revoked_at FROM api_key") == [(None,)]


@pytest.mark.parametrize(
    "arguments", [["create-api-key", "--name", "casa"], ["list-api-keys"], ["revoke-api-key", "--name", "casa"]]
)
def test_the_key_commands_need_an_owner(database, capsys, arguments):
    assert "no owner" in output_of(capsys, arguments, status=1)
    assert rows(database, "SELECT id FROM api_key") == []

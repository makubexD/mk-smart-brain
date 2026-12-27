import logging

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from brain.__main__ import main
from brain.db.migrate import MIGRATIONS
from brain.db.roles import create_roles
from conftest import PASSWORDS

NEW = {role: f"new-{role}-secret" for role in PASSWORDS}


def write_config(directory, database, **changed):
    values = {"superuser_dsn": database}
    values |= {f"{role}_dsn": make_conninfo(database, user=role, password=NEW[role]) for role in NEW}
    values |= changed
    directory.mkdir(mode=0o700, exist_ok=True)
    path = directory / "config.toml"
    path.write_text("".join(f"{key} = '''{value}'''\n" for key, value in values.items()), encoding="utf-8")
    path.chmod(0o600)


@pytest.fixture
def database(bare_database, tmp_path, monkeypatch):
    """A bare database and a configuration that gives the roles other passwords."""
    directory = tmp_path / "config"
    write_config(directory, bare_database)
    monkeypatch.setenv("BRAIN_CONFIG_DIR", str(directory))
    yield bare_database
    # Roles belong to the whole server: give the other tests theirs back.
    with psycopg.connect(bare_database) as conn:
        create_roles(conn, PASSWORDS)


def no_secrets(text):
    return not any(secret in text for secret in [*NEW.values(), "password=", "host=", "postgresql://"])


def test_the_two_commands_set_up_a_database(database, capsys, caplog):
    caplog.set_level(logging.DEBUG)

    for _ in range(2):
        assert main(["setup-database"]) == 0
        assert main(["migrate"]) == 0

    for role, password in NEW.items():
        with psycopg.connect(make_conninfo(database, user=role, password=password)) as conn:
            assert conn.execute("SELECT current_user").fetchone()[0] == role
    with psycopg.connect(database) as conn:
        owner = conn.execute("SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname = 'public'").fetchone()[
            0
        ]
        assert owner == "owner"
        applied = conn.execute("SELECT count(*) FROM schema_migration").fetchone()[0]
        assert applied == len(list(MIGRATIONS.glob("*.sql")))
    app = make_conninfo(database, user="app", password=NEW["app"])
    with psycopg.connect(app) as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute("CREATE TEMPORARY TABLE t ()")

    output = capsys.readouterr()
    assert no_secrets(output.out + output.err + caplog.text)


@pytest.mark.parametrize(
    "changed, named",
    [
        ({"app_dsn": ""}, "app_dsn"),
        ({"app_dsn": "host=x user=app"}, "app_dsn"),
        ({"app_dsn": "host=x user=ticker password=new-app-secret"}, "app_dsn"),
        ({"app_dsn": "postgresql://app:new-app-secret%zz@x/db"}, "app_dsn"),
        ({"app_dsn": "postgresql://app:new-app-secret%FF@x/db"}, "app_dsn"),
    ],
    ids=["empty", "no password", "other user", "unparsable", "bad bytes"],
)
def test_a_bad_dsn_is_named_and_not_shown(database, tmp_path, capsys, changed, named):
    write_config(tmp_path / "config", database, **changed)

    refused_setup(capsys, named)


def refused_setup(capsys, *said):
    assert main(["setup-database"]) == 1

    output = capsys.readouterr()
    assert all(words in output.err for words in said)
    assert no_secrets(output.out + output.err)


def app_dsn(database, **changed):
    """The app's DSN as `write_config` makes it, with parts replaced; None takes one out."""
    parts = conninfo_to_dict(database, user="app", password=NEW["app"]) | changed
    return make_conninfo(**{key: value for key, value in parts.items() if value is not None})


@pytest.mark.parametrize(
    "changed",
    [
        {"dbname": "elsewhere"},
        {"service": "elsewhere"},
        {"host": "elsewhere"},
        {"hostaddr": "192.0.2.1"},
        {"port": "1"},
        {"port": None},
    ],
    ids=["database", "service", "host", "hostaddr", "port", "port in one only"],
)
def test_a_dsn_of_another_server_or_database_is_refused(database, tmp_path, capsys, changed):
    assert "port" in conninfo_to_dict(database)
    write_config(tmp_path / "config", database, app_dsn=app_dsn(database, **changed))

    refused_setup(capsys, "app_dsn", "different servers or databases")


def test_an_unreachable_server_is_named(database, tmp_path, capsys):
    unreachable = make_conninfo(database, port="1")
    write_config(tmp_path / "config", unreachable)

    refused_setup(capsys, "superuser_dsn", "could not connect")

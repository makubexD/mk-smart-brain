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
        owner = conn.execute(
            "SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname = 'public'"
        ).fetchone()[0]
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
        ({"app_dsn": "host=x user=app password=new-app-secret dbname=elsewhere"}, "app_dsn"),
        ({"superuser_dsn": "host=127.0.0.1 port=1 password=new-app-secret"}, "superuser_dsn"),
    ],
    ids=["empty", "no password", "other user", "unparsable", "bad bytes", "other database", "unreachable"],
)
def test_a_bad_dsn_is_named_and_not_shown(database, tmp_path, capsys, changed, named):
    name = conninfo_to_dict(database)["dbname"]
    if "port=1" in changed.get("superuser_dsn", ""):
        changed = {"superuser_dsn": f"{changed['superuser_dsn']} dbname={name}"}
    write_config(tmp_path / "config", database, **changed)

    assert main(["setup-database"]) == 1

    output = capsys.readouterr()
    assert named in output.err
    assert no_secrets(output.out + output.err)

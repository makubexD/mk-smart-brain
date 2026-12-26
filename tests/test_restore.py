"""`python -m brain restore` (B1, B14). The second server has no role of the app, and is removed afterwards."""

import json
import logging
import os
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

import test_isolation
from brain import __main__ as cli
from brain import backup_files, backup_schedule, pg_tools, restore
from brain.db.checks import check_roles, relations
from brain.db.roles import ROLES
from conftest import PASSWORDS
from test_backup_files import TIMEOUT, Key, fake_tool, key  # noqa: F401  fixtures

MADE = datetime(2026, 12, 22, 23, 0, tzinfo=UTC)
PG_SH = Path(__file__).parent.parent / "scripts" / "pg.sh"


@pytest.fixture(scope="module")
def second_server():
    """The DSN of another disposable server, up until `scripts/pg.sh` reads the end of its input."""
    command = ["bash", str(PG_SH), "sh", "-c", 'echo "$TEST_DSN"; cat > /dev/null']
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        dsn = process.stdout.readline().strip()
        assert dsn, "the second server did not start"
        yield dsn
    finally:
        process.stdin.close()
        process.wait(60)


@pytest.fixture
def server(second_server: str):
    """Left as it came: no database of a test and no role of the app."""
    yield second_server
    with psycopg.connect(second_server, autocommit=True) as conn:
        query = "SELECT datname FROM pg_database WHERE datname LIKE 'brain%'"
        for (name,) in conn.execute(query).fetchall():
            conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
        for role in ROLES:
            conn.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role)))


@dataclass
class World:
    source: str
    server: str
    key: Key
    state: Path
    temporary: Path
    config: Path

    @property
    def database(self) -> str:
        return conninfo_to_dict(self.source)["dbname"]

    @property
    def restored(self) -> str:
        return make_conninfo(self.server, dbname=self.database)

    def configure(self, database: str | None = None) -> None:
        dsn = make_conninfo(self.server, dbname=database or self.database)
        lines = {"superuser_dsn": dsn}
        for role, password in PASSWORDS.items():
            lines[f"{role}_dsn"] = make_conninfo(dsn, user=role, password=password)
        path = self.config / "config.toml"
        path.write_text("".join(f"{name} = {json.dumps(value)}\n" for name, value in lines.items()))
        path.chmod(0o600)

    def backup(self) -> Path:
        dsn = make_conninfo(self.source, user="backup", password=PASSWORDS["backup"])
        name = backup_schedule.name_for(MADE)
        return backup_files.make(dsn, self.key.public, self.state, name, TIMEOUT)

    def restore(self, copy: Path, *options: str, identity: Path | None = None) -> int:
        return cli.main(["restore", str(copy), "--identity", str(identity or self.key.identity), *options])

    def exists(self) -> bool:
        with psycopg.connect(self.server) as conn:
            return bool(conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", [self.database]).fetchone())

    def left_nothing(self) -> bool:
        """No plain file and no mark."""
        mark = self.state / "restored.json"
        return not list(self.temporary.iterdir()) and not mark.is_file()


@pytest.fixture
def world(seeded_database, server, key, tmp_path, monkeypatch) -> World:  # noqa: F811
    directories = {name: tmp_path / name for name in ("state", "temporary", "config")}
    for directory in directories.values():
        directory.mkdir(mode=0o700)
    monkeypatch.setenv("BRAIN_STATE_DIR", str(directories["state"]))
    monkeypatch.setenv("BRAIN_CONFIG_DIR", str(directories["config"]))
    monkeypatch.setattr(tempfile, "tempdir", str(directories["temporary"]))
    with psycopg.connect(seeded_database) as conn:
        conn.execute("UPDATE item SET is_private = true")
    world = World(seeded_database, server, key, **directories)
    world.configure()
    return world


def counts(dsn: str) -> dict[str, int]:
    with psycopg.connect(dsn) as conn:
        query = sql.SQL("SELECT count(*) FROM {}")
        return {
            name: conn.execute(query.format(sql.Identifier(name))).fetchone()[0] for name, _ in relations(conn, "rp")
        }


def test_b1_a_recovery_brings_back_every_row_and_rule(
    world: World, capsys: pytest.CaptureFixture, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    caplog.set_level(logging.DEBUG)
    copy = world.backup()
    ran, real = [], pg_tools.run

    def recording(arguments, env, timeout):
        ran.append(arguments[0])
        return real(arguments, env, timeout)

    monkeypatch.setattr(pg_tools, "run", recording)

    assert world.restore(copy, "--recovery") == 0

    before = counts(world.source)
    assert counts(world.restored) == before and all(before.values())
    out = capsys.readouterr()
    assert [f"{name}: {number}" for name, number in before.items()] == out.out.splitlines()[:-1]
    assert set(ran) == {"age", "pg_restore"}
    test_isolation.test_each_user_sees_only_their_own_rows(world.restored)
    for role in ("app", "owner"):
        test_isolation.test_without_a_user_there_are_no_rows(world.restored, role)
    with psycopg.connect(world.restored) as conn:
        assert check_roles(conn) == []
    mark = json.loads((world.state / "restored.json").read_text())
    assert mark == {"backup_at": MADE.isoformat()}
    assert not list(world.temporary.iterdir())
    said = out.out + out.err + caplog.text
    for secret in (*PASSWORDS.values(), str(world.key.identity)):
        assert secret not in said


def test_a_drill_leaves_no_mark_and_needs_no_state_directory(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    copy = world.backup()
    monkeypatch.delenv("BRAIN_STATE_DIR")

    assert world.restore(copy, "--drill") == 0

    assert world.exists() and world.left_nothing()


def refused(world: World, capsys: pytest.CaptureFixture, *arguments, **options) -> str:
    assert world.restore(*arguments, **options) == 1
    said = capsys.readouterr()
    assert world.left_nothing()
    for secret in (*PASSWORDS.values(), str(world.key.identity)):
        assert secret not in said.out + said.err
    return said.err


def test_a_wrong_key(world: World, capsys: pytest.CaptureFixture, tmp_path: Path) -> None:
    other = tmp_path / "other.txt"
    subprocess.run(["age-keygen", "-o", str(other)], check=True, capture_output=True)

    assert "age failed" in refused(world, capsys, world.backup(), "--recovery", identity=other)
    assert not world.exists()


def test_a_damaged_copy(world: World, capsys: pytest.CaptureFixture) -> None:
    copy = world.backup()
    copy.write_bytes(copy.read_bytes()[:-100])

    assert "age failed" in refused(world, capsys, copy, "--recovery")
    assert not world.exists()


def test_a_failed_check(world: World, capsys: pytest.CaptureFixture) -> None:
    with psycopg.connect(world.source) as conn:
        conn.execute("CREATE TABLE loose (user_id uuid); GRANT SELECT ON loose TO backup")

    said = refused(world, capsys, world.backup(), "--recovery")

    assert "loose: row security is not forced" in said and "drop the database" in said


def test_a_database_that_exists_stops_it_before_anything(world: World, capsys: pytest.CaptureFixture) -> None:
    with psycopg.connect(world.server, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(world.database)))

    assert "already exists" in refused(world, capsys, world.backup(), "--recovery")

    with psycopg.connect(world.server) as conn:
        assert not conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'app'").fetchone()


def test_another_database_name(world: World, capsys: pytest.CaptureFixture) -> None:
    world.configure(database="brain_other")

    assert "another name" in refused(world, capsys, world.backup(), "--recovery")


def test_a_mark_that_cannot_be_written(world: World, capsys: pytest.CaptureFixture) -> None:
    (world.state / "restored.json").mkdir()

    assert "mark could not be written" in refused(world, capsys, world.backup(), "--recovery")


def test_a_file_not_named_as_a_backup(world: World, capsys: pytest.CaptureFixture, tmp_path: Path) -> None:
    other = tmp_path / "copy.age"
    other.write_text("x")

    assert "not named as a backup" in refused(world, capsys, other, "--recovery")


@pytest.mark.parametrize("options", [[], ["--recovery", "--drill"]], ids=["neither", "both"])
def test_it_must_say_what_it_is(options: list[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        cli.main(["restore", "brain.age", "--identity", "key.txt", *options])
    assert stopped.value.code == 2


@pytest.mark.parametrize("stop", [signal.SIGHUP, signal.SIGTERM], ids=["hang-up", "stop"])
def test_a_stopped_restore_leaves_no_plain_file(
    stop: signal.Signals, world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    copy = world.backup()
    # Writes the plain file, then stays, as a long decryption does.
    fake_tool(tmp_path, monkeypatch, "age", 'echo plain > "$out"\nexec sleep 60\n')
    command = [sys.executable, "-m", "brain", "restore", str(copy), "--identity", str(world.key.identity), "--drill"]
    env = {**os.environ, "TMPDIR": str(world.temporary)}
    process = subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 30
        while not list(world.temporary.glob("*/brain.dump")):
            assert process.poll() is None and time.monotonic() < deadline
            time.sleep(0.05)
        process.send_signal(stop)
        _out, said = process.communicate(timeout=30)
    finally:
        process.kill()

    assert process.returncode == 130 and "interrupted" in said and "Traceback" not in said
    assert not list(world.temporary.iterdir())


def test_a_key_inside_a_repository_is_refused(world: World, capsys: pytest.CaptureFixture, tmp_path: Path) -> None:
    checkout = tmp_path / "checkout"
    (checkout / ".git").mkdir(parents=True)
    inside = checkout / "key.txt"
    inside.write_text(world.key.identity.read_text())

    assert "inside a git repository" in refused(world, capsys, world.backup(), "--drill", identity=inside)
    assert not world.exists()


@pytest.mark.parametrize("role", ["SUPERUSER NOLOGIN", "LOGIN"], ids=["superuser", "login"])
def test_a_server_with_another_role_is_refused_first(
    role: str, world: World, capsys: pytest.CaptureFixture
) -> None:
    copy = world.backup()
    with psycopg.connect(world.server, autocommit=True) as conn:
        conn.execute(f"CREATE ROLE intruder {role}")
    try:
        said = refused(world, capsys, copy, "--drill")
    finally:
        with psycopg.connect(world.server, autocommit=True) as conn:
            conn.execute("DROP ROLE intruder")

    assert "intruder" in said and "nothing was written" in said and not world.exists()


def test_a_role_that_the_copy_adds_fails_the_check(
    world: World, capsys: pytest.CaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What the code of a forged copy could do while it is loaded."""
    copy = world.backup()
    real = pg_tools.run

    def forged(arguments, env, timeout):
        done = real(arguments, env, timeout)
        if "--create" in arguments:
            with psycopg.connect(world.server, autocommit=True) as conn:
                conn.execute("CREATE ROLE intruder SUPERUSER")
        return done

    monkeypatch.setattr(pg_tools, "run", forged)
    try:
        said = refused(world, capsys, copy, "--recovery")
    finally:
        with psycopg.connect(world.server, autocommit=True) as conn:
            conn.execute("DROP ROLE IF EXISTS intruder")

    assert "intruder" in said and "drop the database" in said


def test_a_wrong_role_of_the_app_fails_the_check(
    world: World, capsys: pytest.CaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(restore, "check_roles", lambda conn: ["app: is a superuser"])

    assert "app: is a superuser" in refused(world, capsys, world.backup(), "--recovery")

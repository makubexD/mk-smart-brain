"""Dump, check and encrypt. The key is made in the test's own directory."""

import stat
import subprocess
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

import pytest
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from brain import backup_files, pg_tools
from brain.config import ConfigError
from conftest import PASSWORDS

NAME = "brain-20261225T080000Z.dump.age"
TIMEOUT = timedelta(seconds=60)


@dataclass
class Key:
    identity: Path
    public: str


@pytest.fixture
def key(tmp_path: Path) -> Key:
    identity = tmp_path / "identity.txt"
    subprocess.run(["age-keygen", "-o", str(identity)], check=True, capture_output=True)
    public = subprocess.run(["age-keygen", "-y", str(identity)], check=True, capture_output=True, text=True).stdout
    return Key(identity, public.strip())


@pytest.fixture
def dsn(seeded_database: str) -> str:
    return make_conninfo(seeded_database, user="backup", password=PASSWORDS["backup"])


@pytest.fixture
def state(tmp_path: Path) -> Path:
    directory = tmp_path / "state"
    directory.mkdir(mode=0o700)
    return directory


def files_under(directory: Path) -> list[str]:
    return sorted(str(path.relative_to(directory)) for path in directory.rglob("*") if path.is_file())


def fake_tool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, script: str) -> None:
    """Put a shell script in front of `tool` on PATH. `$out` is what follows `-f` or `-o`."""
    directory = tmp_path / "bin"
    directory.mkdir(exist_ok=True)
    path = directory / tool
    path.write_text(
        '#!/bin/sh\nfor a in "$@"; do [ "$p" = -f ] || [ "$p" = -o ] && out="$a"; p="$a"; done\n' + script
    )
    path.chmod(0o700)
    monkeypatch.setenv("PATH", str(directory), prepend=":")


def test_the_copy_decrypts_and_lists_and_nothing_else_stays(dsn: str, key: Key, state: Path, tmp_path: Path) -> None:
    copy = backup_files.make(dsn, key.public, state, NAME, TIMEOUT)

    assert copy == state / "copies" / NAME
    assert files_under(state) == [f"copies/{NAME}"]
    assert stat.S_IMODE((state / "copies").stat().st_mode) == 0o700
    assert stat.S_IMODE(copy.stat().st_mode) == 0o600
    plain = tmp_path / "plain.dump"
    subprocess.run(["age", "-d", "-i", str(key.identity), "-o", str(plain), str(copy)], check=True)
    listed = subprocess.run(["pg_restore", "--list", str(plain)], check=True, capture_output=True, text=True).stdout
    assert "TABLE DATA public item " in listed
    restored = subprocess.run(["pg_restore", "-f", "-", str(plain)], check=True, capture_output=True).stdout
    title = b"Pagar"  # the title of the seeded items
    assert title in restored and title not in copy.read_bytes()


def test_a_plain_file_left_by_a_killed_run_is_gone(dsn: str, key: Key, state: Path) -> None:
    (state / "work").mkdir(mode=0o700)
    (state / "work" / "old.dump").write_text("plain")

    backup_files.make(dsn, key.public, state, NAME, TIMEOUT)

    assert files_under(state) == [f"copies/{NAME}"]


def fails(dsn: str, public_key: str, state: Path, tool: str, status: int | str | None, timeout: timedelta) -> None:
    with pytest.raises(pg_tools.ToolError) as raised:
        backup_files.make(dsn, public_key, state, NAME, timeout)
    assert raised.value.tool == tool
    if status is not None:
        assert raised.value.status == status
    assert files_under(state) == []
    assert not (state / "work").exists()


def test_a_bad_public_key(dsn: str, state: Path) -> None:
    fails(dsn, "age1nope", state, "age", None, TIMEOUT)


def test_a_wrong_password(dsn: str, key: Key, state: Path) -> None:
    wrong = make_conninfo(dsn, password="wrong")
    fails(wrong, key.public, state, "pg_dump", None, TIMEOUT)


@pytest.mark.parametrize(
    ("tool", "script", "failed", "status", "timeout"),
    [
        ("pg_dump", 'echo garbage > "$out"\n', "pg_restore", None, TIMEOUT),
        ("pg_dump", 'echo plain > "$out"\nexec sleep 30\n', "pg_dump", "timeout", timedelta(seconds=0.5)),
        ("age", 'echo half > "$out"\nkill -9 $$\n', "age", -9, TIMEOUT),
    ],
    ids=["a dump that cannot be listed", "a timeout", "age stopped halfway"],
)
def test_a_failed_run_leaves_nothing(
    dsn: str, key: Key, state: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    tool: str, script: str, failed: str, status: int | str | None, timeout: timedelta,
) -> None:  # fmt: skip
    fake_tool(tmp_path, monkeypatch, tool, script)
    fails(dsn, key.public, state, failed, status, timeout)


def test_a_missing_program() -> None:
    with pytest.raises(pg_tools.ToolError) as raised:
        pg_tools.run(["no-such-program-here"], {}, TIMEOUT)
    assert (raised.value.tool, raised.value.status) == ("no-such-program-here", "missing")


def test_the_password_is_in_no_argument(dsn: str, key: Key, state: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []
    real = pg_tools.run

    def recording(arguments, env, timeout):
        seen.extend(arguments)
        return real(arguments, env, timeout)

    monkeypatch.setattr(pg_tools, "run", recording)

    backup_files.make(dsn, key.public, state, NAME, TIMEOUT)

    password = conninfo_to_dict(dsn)["password"]
    assert seen and not any(password in argument for argument in seen)


def test_the_environment_of_a_tool() -> None:
    env = pg_tools.environment(
        "host=db port=6000 user=u password=p dbname=d sslmode=require connect_timeout=5", database="other"
    )

    wanted = ("PGHOST", "PGPORT", "PGUSER", "PGPASSWORD", "PGDATABASE", "PGSSLMODE", "PGCONNECT_TIMEOUT")
    assert [env[name] for name in wanted] == ["db", "6000", "u", "p", "other", "require", "5"]


def test_every_connection_option_reaches_the_tools() -> None:
    env = pg_tools.environment("host=h sslmode=verify-full sslrootcert=/ca.pem channel_binding=require")

    assert (env["PGSSLROOTCERT"], env["PGCHANNELBINDING"], env["PGSSLMODE"]) == ("/ca.pem", "require", "verify-full")


def test_an_option_the_tools_cannot_take_is_named() -> None:
    with pytest.raises(ConfigError, match="keepalives"):
        pg_tools.environment("host=h keepalives=1")

"""`init-config`: the first configuration, with generated passwords, never over an existing file."""

import stat
import tomllib
from pathlib import Path

import pytest
from psycopg.conninfo import conninfo_to_dict

from brain import __main__ as cli
from brain import admin

REPOSITORY = Path(__file__).parents[1]
FILES = {
    "config/admin/config.toml",
    "config/bot/bot.toml",
    "config/ticker/ticker.toml",
    "config/sender/sender.toml",
    "config/jobs/jobs.toml",
    "config/api/api.toml",
}
PASSWORD_FILE = "config/db/superuser_password"


def init(home: Path) -> int:
    return cli.main(["init-config", str(home), "--examples", str(REPOSITORY)])


def files(home: Path) -> set[str]:
    return {path.relative_to(home).as_posix() for path in home.rglob("*") if path.is_file()}


def dsns(home: Path) -> list[tuple[str, dict]]:
    """Each written DSN as its key and its parts."""
    values = [tomllib.loads((home / name).read_text()) for name in sorted(FILES)]
    return [(key, conninfo_to_dict(value[key])) for value in values for key in value if key.endswith("_dsn")]


@pytest.fixture
def home(tmp_path: Path) -> Path:
    assert init(tmp_path / "brain") == 0
    return tmp_path / "brain"


def test_the_tree_is_private(home: Path) -> None:
    assert files(home) == {*FILES, PASSWORD_FILE}
    directories = {path.relative_to(home).as_posix() for path in [home, *home.rglob("*")] if path.is_dir()}
    processes = {f"config/{name}" for name in ("db", "admin", "bot", "ticker", "sender", "jobs", "api")}
    assert directories == {".", "config", "state", "download", *processes}
    for path in [home, *home.rglob("*")]:
        assert stat.S_IMODE(path.stat().st_mode) == (0o700 if path.is_dir() else 0o600), path


def test_each_role_has_one_password_of_its_own(home: Path) -> None:
    passwords: dict[str, set[str]] = {}
    for key, parts in dsns(home):
        role = "postgres" if key == "superuser_dsn" else key.removesuffix("_dsn")
        assert (parts["host"], parts["dbname"], parts["user"]) == ("db", "brain", role)
        passwords.setdefault(role, set()).add(parts["password"])

    assert set(passwords) == {"postgres", "owner", "app", "ticker", "backup"}
    assert all(len(found) == 1 and len(next(iter(found))) >= 32 for found in passwords.values())
    assert len(set.union(*passwords.values())) == 5
    assert (home / PASSWORD_FILE).read_text() == next(iter(passwords["postgres"]))


def test_the_other_keys_stay_empty(home: Path) -> None:
    for name in FILES:
        values = tomllib.loads((home / name).read_text())
        assert all(value == "" for key, value in values.items() if not key.endswith("_dsn"))


def test_the_administrators_file_is_accepted(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BRAIN_CONFIG_DIR", str(home / "config" / "admin"))

    _, passwords = admin.database_config()

    assert set(passwords) == {"owner", "app", "ticker", "backup"}


@pytest.mark.parametrize("target", ["config/jobs/jobs.toml", PASSWORD_FILE])
def test_a_file_already_there_stops_it(tmp_path: Path, capsys: pytest.CaptureFixture, target: str) -> None:
    home = tmp_path / "brain"
    (home / target).parent.mkdir(parents=True)
    (home / target).write_text("mine")

    assert init(home) == 1

    assert target in capsys.readouterr().err
    assert files(home) == {target}
    assert (home / target).read_text() == "mine"


def test_a_home_inside_a_repository_stops_it(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    (tmp_path / ".git").mkdir()

    assert init(tmp_path / "brain") == 1

    assert "git repository" in capsys.readouterr().err
    assert not (tmp_path / "brain").exists()


def test_the_output_names_what_needs_values_and_holds_no_password(
    tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    assert init(tmp_path / "brain") == 0

    said = "".join(capsys.readouterr())
    needing = [name for name in sorted(FILES) if name in said]
    assert needing == ["config/bot/bot.toml", "config/jobs/jobs.toml", "config/sender/sender.toml"]
    for _, parts in dsns(tmp_path / "brain"):
        assert parts["password"] not in said

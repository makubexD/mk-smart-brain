import logging
import tomllib
from pathlib import Path

import pytest

from brain.config import ConfigError, load

SECRET = "s3cret-value"
GOOD = f'owner_dsn = "{SECRET}"\napp_dsn = "{SECRET}-app"\n'
REQUIRED = ["owner_dsn", "app_dsn"]


@pytest.fixture
def directory(tmp_path, monkeypatch):
    directory = tmp_path / "config"
    directory.mkdir(mode=0o700)
    write(directory, GOOD)
    monkeypatch.setenv("BRAIN_CONFIG_DIR", str(directory))
    return directory


def write(directory, content, mode=0o600):
    path = directory / "config.toml"
    path.write_text(content, encoding="utf-8")
    path.chmod(mode)


def refused(cause, caplog):
    caplog.set_level(logging.DEBUG)
    with pytest.raises(ConfigError, match=cause) as error:
        load(REQUIRED)
    assert SECRET not in str(error.value) + caplog.text
    assert error.value.__cause__ is None


def test_a_complete_file_loads(directory, caplog):
    caplog.set_level(logging.DEBUG)

    assert load(REQUIRED) == {"owner_dsn": SECRET, "app_dsn": f"{SECRET}-app"}
    assert SECRET not in caplog.text


@pytest.mark.parametrize(
    "content",
    [f'owner_dsn = "{SECRET}"\n', f'owner_dsn = "{SECRET}"\napp_dsn = ""\n', f'owner_dsn = "{SECRET}"\napp_dsn = "  "\n', f'owner_dsn = "{SECRET}"\napp_dsn = 5\n'],
    ids=["missing", "empty", "blank", "not a text"],
)
def test_a_missing_or_empty_key_is_named(directory, caplog, content):
    write(directory, content)

    refused("app_dsn", caplog)


def test_only_the_asked_keys_are_returned(directory):
    assert load(["app_dsn"]) == {"app_dsn": f"{SECRET}-app"}


def test_a_link_into_a_repository_stops(directory, caplog):
    repository = directory.parent / "repository"
    (repository / ".git").mkdir(parents=True)
    (directory / "config.toml").rename(repository / "config.toml")
    (directory / "config.toml").symlink_to(repository / "config.toml")

    refused("git repository", caplog)


def test_an_unset_directory_is_named(directory, caplog, monkeypatch):
    monkeypatch.delenv("BRAIN_CONFIG_DIR")

    refused("BRAIN_CONFIG_DIR", caplog)


def test_a_missing_file_stops(directory, caplog):
    (directory / "config.toml").unlink()

    refused("cannot read", caplog)


def test_an_unreadable_file_stops(directory, caplog):
    write(directory, GOOD, mode=0o000)

    refused("cannot read", caplog)


def test_an_unparsable_file_stops(directory, caplog):
    write(directory, f'owner_dsn = "{SECRET}\n')

    refused("not valid TOML", caplog)


@pytest.mark.parametrize("mode", [0o640, 0o604, 0o620, 0o602])
def test_a_file_others_can_read_stops(directory, caplog, mode):
    write(directory, GOOD, mode=mode)

    refused("config.toml is open to group or others", caplog)


@pytest.mark.parametrize("mode", [0o740, 0o704, 0o730, 0o703])
def test_a_directory_others_can_read_stops(directory, caplog, mode):
    directory.chmod(mode)

    refused("directory is open to group or others", caplog)


@pytest.mark.parametrize("where", ["config", "."])
def test_a_directory_inside_a_repository_stops(directory, caplog, where):
    (directory.parent / where / ".git").mkdir()

    refused("git repository", caplog)


def test_the_example_file_holds_only_empty_values():
    example = tomllib.loads((Path(__file__).parent.parent / "config.example.toml").read_text(encoding="utf-8"))

    assert example == dict.fromkeys(["superuser_dsn", "owner_dsn", "app_dsn", "ticker_dsn", "backup_dsn"], "")


@pytest.mark.parametrize(
    ("content", "cause"),
    [(None, "cannot read ticker.toml"), (f'ticker_dns = "{SECRET}"\n', "ticker_dsn .* ticker.toml")],
    ids=["missing file", "wrong key"],
)
def test_another_file_is_named_in_what_is_wrong(directory, content, cause):
    if content:
        path = directory / "ticker.toml"
        path.write_text(content, encoding="utf-8")
        path.chmod(0o600)

    with pytest.raises(ConfigError, match=cause) as error:
        load(["ticker_dsn"], "ticker.toml")
    assert SECRET not in str(error.value)


def test_the_ticker_example_file_holds_only_its_own_empty_value():
    example = tomllib.loads((Path(__file__).parent.parent / "ticker.example.toml").read_text(encoding="utf-8"))

    assert example == {"ticker_dsn": ""}

"""`api.toml`: what it must hold and what it may."""

import tomllib
from pathlib import Path

import pytest

from brain.api import settings
from brain.config import ConfigError

SECRET = "s3cret-value"
DSN = f'app_dsn = "{SECRET}"\n'


@pytest.fixture
def write(tmp_path, monkeypatch):
    directory = tmp_path / "config"
    directory.mkdir(mode=0o700)
    monkeypatch.setenv("BRAIN_CONFIG_DIR", str(directory))

    def write(content):
        path = directory / "api.toml"
        path.write_text(content, encoding="utf-8")
        path.chmod(0o600)

    return write


def test_the_defaults(write):
    write(DSN)

    loaded = settings.load_config()

    assert loaded == settings.ApiSettings(
        app_dsn=SECRET,
        list_limit=50,
        list_limit_max=200,
        body_limit_bytes=65536,
        max_connections=20,
        connect_timeout_seconds=10,
        statement_timeout_seconds=30,
        lock_timeout_seconds=10,
        request_keep_days=30,
        docs=False,
    )
    assert SECRET not in repr(loaded)


def test_written_values_are_read(write):
    write(DSN + "list_limit = 200\nlock_timeout_seconds = 2.5\ndocs = true\n")

    loaded = settings.load_config()

    assert (loaded.list_limit, loaded.lock_timeout_seconds, loaded.docs) == (200, 2.5, True)


@pytest.mark.parametrize("content", ["", 'app_dsn = ""\n'])
def test_a_missing_dsn_is_named(write, content):
    write(content)

    with pytest.raises(ConfigError, match="app_dsn is missing"):
        settings.load_config()


@pytest.mark.parametrize(
    "key",
    [
        "list_limit",
        "list_limit_max",
        "body_limit_bytes",
        "connect_timeout_seconds",
        "max_connections",
        "request_keep_days",
    ],
)
def test_a_fraction_of_a_count_is_refused(write, key):
    write(f"{DSN}{key} = 10.5\n")

    with pytest.raises(ConfigError, match=f"{key} is not a whole number"):
        settings.load_config()


@pytest.mark.parametrize("value", ["0", "-1", "86401", '"10"', "true"])
@pytest.mark.parametrize(
    "key", ["list_limit", "statement_timeout_seconds", "lock_timeout_seconds", "request_keep_days"]
)
def test_a_number_out_of_range_is_refused(write, key, value):
    write(f"{DSN}{key} = {value}\n")

    with pytest.raises(ConfigError, match=f"{key} is not a number from"):
        settings.load_config()


def test_a_limit_above_the_maximum_is_refused(write):
    write(DSN + "list_limit = 100\nlist_limit_max = 99\n")

    with pytest.raises(ConfigError, match="list_limit is above list_limit_max"):
        settings.load_config()


@pytest.mark.parametrize("value", ["1", '"true"'])
def test_docs_that_is_not_a_boolean_is_refused(write, value):
    write(f"{DSN}docs = {value}\n")

    with pytest.raises(ConfigError, match="docs is not true or false"):
        settings.load_config()


def test_the_example_file_holds_only_its_own_empty_value():
    example = tomllib.loads((Path(__file__).parent.parent / "api.example.toml").read_text(encoding="utf-8"))

    assert example == {"app_dsn": ""}

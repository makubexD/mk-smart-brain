import logging
import tomllib
from datetime import timedelta
from pathlib import Path

import pytest

from brain import backup, jobs, sender
from brain.config import ConfigError, load, load_optional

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
    [
        f'owner_dsn = "{SECRET}"\n',
        f'owner_dsn = "{SECRET}"\napp_dsn = ""\n',
        f'owner_dsn = "{SECRET}"\napp_dsn = "  "\n',
        f'owner_dsn = "{SECRET}"\napp_dsn = 5\n',
    ],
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


SENDER = f'ticker_dsn = "{SECRET}"\napp_dsn = "{SECRET}-app"\nbot_token = "{SECRET}-token"\n'


def write_sender(directory, content):
    path = directory / "sender.toml"
    path.write_text(content, encoding="utf-8")
    path.chmod(0o600)


def test_the_sender_reads_its_numbers_or_their_defaults(directory):
    write_sender(directory, SENDER + "poll_seconds = 2.5\nretry_cap_seconds = 90\n")

    loaded = sender.load_config()

    assert (loaded.ticker_dsn, loaded.app_dsn) == (SECRET, f"{SECRET}-app")
    assert loaded.poll == timedelta(seconds=2.5)
    assert (loaded.retry.first, loaded.retry.cap) == (timedelta(minutes=1), timedelta(seconds=90))
    assert (loaded.send_gap, loaded.send_timeout) == (timedelta(seconds=1), timedelta(seconds=10))


@pytest.mark.parametrize("value", ["0", "-1", '"10"', "true", "inf", "nan", "1e-9", "86401", "1e300"])
@pytest.mark.parametrize(
    "key",
    ["poll_seconds", "retry_first_seconds", "retry_cap_seconds", "send_gap_seconds", "send_timeout_seconds"],
)
def test_a_number_of_the_sender_out_of_range_is_named(directory, key, value):
    write_sender(directory, f"{SENDER}{key} = {value}\n")

    with pytest.raises(ConfigError, match=f"{key} is not a number from") as error:
        sender.load_config()
    assert SECRET not in str(error.value)


@pytest.mark.parametrize("value", [0.001, 86400])
def test_a_number_of_the_sender_at_an_end_of_the_range_is_taken(directory, value):
    write_sender(directory, f"{SENDER}poll_seconds = {value}\n")

    assert sender.load_config().poll == timedelta(seconds=value)


@pytest.mark.parametrize("key", ["ticker_dsn", "app_dsn"])
def test_a_missing_dsn_of_the_sender_is_named(directory, key):
    write_sender(directory, "".join(line for line in SENDER.splitlines(True) if not line.startswith(key)))

    with pytest.raises(ConfigError, match=f"{key} is missing"):
        sender.load_config()


def test_the_sender_example_file_holds_only_its_own_empty_values():
    example = tomllib.loads((Path(__file__).parent.parent / "sender.example.toml").read_text(encoding="utf-8"))

    assert example == {"ticker_dsn": "", "app_dsn": "", "bot_token": ""}


def test_an_optional_key_not_written_is_empty(directory):
    write(directory, 'one = "a"\n')

    assert load_optional(["one", "two"], "config.toml") == {"one": "a", "two": ""}


def test_an_optional_key_that_is_not_a_text_is_named(directory):
    write(directory, "one = 5\n")

    with pytest.raises(ConfigError, match="one is not a text in config.toml"):
        load_optional(["one"], "config.toml")


def write_jobs(directory, content):
    path = directory / "jobs.toml"
    path.write_text(content, encoding="utf-8")
    path.chmod(0o600)


JOBS = f'backup_dsn = "{SECRET}"\nbackup_folder = "drive:{SECRET}"\nbackup_public_key = "{SECRET}"\n'
PING = f"https://hc-ping.example/{SECRET}"


def test_jobs_reads_its_addresses_and_numbers_or_their_defaults(directory):
    write_jobs(directory, f'{JOBS}ping_vivo = "{PING}"\nstuck_minutes = 45\n')

    loaded = jobs.load_config()

    assert (loaded.backup_dsn, loaded.ping_vivo, loaded.ping_telegram) == (SECRET, PING, "")
    assert (loaded.health_every, loaded.stale, loaded.stuck) == (
        timedelta(minutes=1),
        timedelta(minutes=5),
        timedelta(minutes=45),
    )
    assert (loaded.ping_timeout, loaded.connect_timeout, loaded.statement_timeout) == (
        timedelta(seconds=10),
        timedelta(seconds=10),
        timedelta(seconds=30),
    )
    assert loaded.request_check == timedelta(seconds=5)
    assert SECRET not in repr(loaded)


def test_b12_a_missing_backup_dsn_is_named(directory):
    write_jobs(directory, "")

    with pytest.raises(ConfigError, match="backup_dsn is missing"):
        jobs.load_config()


@pytest.mark.parametrize(
    "address",
    [
        f"http://hc-ping.example/{SECRET}",
        f"https://hc-ping.example/{SECRET}/",
        f"https://hc-ping.example/{SECRET}?a=1",
        f"https://hc-ping.example/{SECRET}?",
        f"https://hc-ping.example/{SECRET}#a",
        f"https:///{SECRET}",
        f"https://[{SECRET}",
        SECRET,
    ],
)
def test_a_wrong_ping_address_is_named_and_not_shown(directory, address):
    write_jobs(directory, f'{JOBS}ping_telegram = "{address}"\n')

    with pytest.raises(ConfigError, match="ping_telegram") as error:
        jobs.load_config()
    assert SECRET not in str(error.value)


def test_jobs_checks_no_more_than_once_a_minute(directory):
    write_jobs(directory, f"{JOBS}health_every_minutes = 0.5\n")

    with pytest.raises(ConfigError, match="health_every_minutes"):
        jobs.load_config()


def test_the_jobs_example_file_holds_only_its_own_empty_values():
    example = tomllib.loads((Path(__file__).parent.parent / "jobs.example.toml").read_text(encoding="utf-8"))

    empty = ("backup_dsn", "backup_folder", "backup_public_key", "ping_vivo", "ping_telegram", "ping_copia", "ping_api")
    assert example == dict.fromkeys(empty, "")


def test_every_backup_key_of_jobs_reaches_its_own_place(directory):
    addresses = {
        name: f"https://hc-ping.example/{name}" for name in ("ping_vivo", "ping_telegram", "ping_copia", "ping_api")
    }
    numbers = {
        "keep_all_days": 3,
        "keep_daily_days": 40,
        "backup_grace_hours": 5,
        "backup_retry_minutes": 6,
        "backup_timeout_seconds": 70,
        "request_check_seconds": 8,
    }
    texts = {"backup_dsn": "d", "backup_folder": "drive:f", "backup_public_key": "k", **addresses}
    lines = [f'{name} = "{value}"' for name, value in texts.items()]
    write_jobs(directory, "\n".join([*lines, *(f"{name} = {value}" for name, value in numbers.items())]))

    loaded = jobs.load_config()

    pings = (loaded.ping_vivo, loaded.ping_telegram, loaded.ping_copia, loaded.ping_api)
    assert pings == tuple(addresses.values())
    assert loaded.backup == backup.Config("d", "drive:f", "k", 3, 40, timedelta(seconds=70))
    assert (loaded.backup_grace, loaded.backup_retry) == (timedelta(hours=5), timedelta(minutes=6))
    assert loaded.request_check == timedelta(seconds=8)


@pytest.mark.parametrize("folder", [SECRET, f"/{SECRET}", f":local:{SECRET}", f"./a:{SECRET}", "drive:"])
def test_a_backup_folder_that_names_no_remote_is_refused_and_not_shown(directory, folder):
    write_jobs(directory, JOBS.replace(f"drive:{SECRET}", folder))

    with pytest.raises(ConfigError, match="backup_folder") as error:
        jobs.load_config()
    assert SECRET not in str(error.value)

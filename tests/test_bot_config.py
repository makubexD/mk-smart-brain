"""`bot.toml` and the `bot` command."""

import json
from datetime import timedelta
from pathlib import Path

import httpx
import pytest

import brain.__main__ as cli
from brain import bot
from brain.clock import FixedClock
from brain.config import ConfigError
from fake_bot_api import FakeBotApi
from test_bot_updates import message, methods, sender_id, sent_texts, tap  # noqa: F401  fixtures
from test_delivery_due import EVENING, admin, conn, user  # noqa: F401  fixtures
from test_sender import config_directory, dsn  # noqa: F401  fixture

TOKEN = "123:invented-token"


def write_settings(directory: Path, **values: object) -> None:
    path = directory / "bot.toml"
    # A text is quoted, a number is not.
    lines = [f"{key} = {json.dumps(value)}\n" for key, value in values.items()]
    path.write_text("".join(lines), encoding="utf-8")
    path.chmod(0o600)


def start(monkeypatch, fake):
    client = fake.client()
    monkeypatch.setattr(cli.httpx, "Client", lambda: client)
    monkeypatch.setattr(cli, "SystemClock", lambda: FixedClock(EVENING))
    monkeypatch.setattr(cli.logging, "basicConfig", lambda **kwargs: None)


def test_the_numbers_have_their_defaults(config_directory):
    write_settings(config_directory, app_dsn="a", bot_token=TOKEN)

    settings = bot.load_config()

    assert (settings.long_poll_seconds, settings.update_tries, settings.send_timeout_seconds) == (30, 3, 10)
    assert (settings.waiting_poll_seconds, settings.backup_wait) == (5, timedelta(minutes=30))
    assert (settings.app_dsn, settings.bot_token) == ("a", TOKEN)
    assert TOKEN not in repr(settings)


def test_the_google_client_is_optional_and_not_shown(config_directory):
    write_settings(config_directory, app_dsn="a", bot_token=TOKEN)
    settings = bot.load_config()
    assert (settings.google_client_id, settings.google_client_secret, settings.backup_remote) == ("", "", "drive")

    write_settings(
        config_directory,
        app_dsn="a",
        bot_token=TOKEN,
        google_client_id="secret-id",
        google_client_secret="secret-value",
        backup_remote="my_drive-2",
    )
    settings = bot.load_config()
    assert (settings.google_client_id, settings.backup_remote) == ("secret-id", "my_drive-2")
    assert "secret" not in repr(settings)


@pytest.mark.parametrize("name", ["drive:", "a/b", "a b", "[x]", "a\n", "ñ", "-drive"])
def test_a_remote_name_that_rclone_would_read_otherwise_stops_the_bot(config_directory, name):
    write_settings(config_directory, app_dsn="a", bot_token=TOKEN, backup_remote=name)

    with pytest.raises(ConfigError, match="backup_remote"):
        bot.load_config()


def test_the_token_comes_from_the_variable_before_the_file(config_directory, monkeypatch):
    write_settings(config_directory, app_dsn="a", bot_token="of the file")
    monkeypatch.setenv("BRAIN_BOT_TOKEN", TOKEN)

    assert bot.load_config().bot_token == TOKEN


@pytest.mark.parametrize(
    ("missing", "values"),
    [("bot_token", {"app_dsn": "secret-app"}), ("app_dsn", {"bot_token": "secret-token"})],
)
def test_a_missing_setting_is_named_without_any_value(config_directory, missing, values):
    write_settings(config_directory, **values)

    with pytest.raises(ConfigError, match=missing) as caught:
        bot.load_config()

    assert "secret" not in str(caught.value)


def test_only_its_own_keys_of_the_file_are_read(config_directory):
    write_settings(config_directory, app_dsn="a", bot_token=TOKEN, superuser_dsn="secret-superuser")

    settings = bot.load_config()

    assert not hasattr(settings, "superuser_dsn")
    assert "secret" not in repr(settings)


def test_tries_must_be_a_whole_number(config_directory):
    write_settings(config_directory, app_dsn="a", bot_token=TOKEN, update_tries=2.5)

    with pytest.raises(ConfigError, match="update_tries"):
        bot.load_config()


def test_once_handles_what_there_is_confirms_it_and_exits(config_directory, database, sender_id, monkeypatch, capsys):
    write_settings(config_directory, app_dsn=dsn(database, "app"), bot_token=TOKEN)
    fake = FakeBotApi()
    fake.updates = [message(7, sender_id), tap(8, sender_id)]
    start(monkeypatch, fake)

    assert cli.main(["bot", "--once"]) == 0

    assert capsys.readouterr().out == "handled: 2\n"
    assert methods(fake) == ["sendMessage", "answerCallbackQuery"]
    assert sent_texts(fake) == ["Guardado: Secreto"]
    assert fake.calls[-1] == ("getUpdates", {"offset": 9, "timeout": 0})


def test_the_command_lists_through_the_real_wiring(config_directory, database, sender_id, monkeypatch):
    write_settings(config_directory, app_dsn=dsn(database, "app"), bot_token=TOKEN)
    fake = FakeBotApi()
    fake.updates = [message(7, sender_id, text="/hoy")]
    start(monkeypatch, fake)

    assert cli.main(["bot", "--once"]) == 0

    assert sent_texts(fake) == ["Hoy\n\nNada para hoy"]


class StopsOnTheSecondPoll(FakeBotApi):
    def __call__(self, request: httpx.Request) -> httpx.Response:
        methods_so_far = [method for method, _ in self.calls]
        polled_once = methods_so_far.count("getUpdates") == 1 and "interrupted" not in methods_so_far
        if polled_once and request.url.path.endswith("getUpdates"):
            self.calls.append(("interrupted", {}))
            raise KeyboardInterrupt
        return super().__call__(request)


def test_a_clean_stop_confirms_the_last_update(config_directory, database, sender_id, monkeypatch, capsys):
    write_settings(config_directory, app_dsn=dsn(database, "app"), bot_token=TOKEN)
    fake = StopsOnTheSecondPoll()
    fake.updates = [message(7, sender_id)]
    start(monkeypatch, fake)
    monkeypatch.setattr(cli.signal, "signal", lambda *args: None)

    assert cli.main(["bot"]) == 0

    assert capsys.readouterr().out == "handled: 1\n"
    assert fake.calls[-1] == ("getUpdates", {"offset": 8, "timeout": 0})


def test_a_dsn_that_cannot_be_read_is_not_shown(config_directory, monkeypatch, capsys):
    write_settings(config_directory, app_dsn="secret-dsn", bot_token=TOKEN)
    start(monkeypatch, FakeBotApi())

    assert cli.main(["bot", "--once"]) == 1

    assert capsys.readouterr().err == "error: app_dsn is not a valid DSN\n"

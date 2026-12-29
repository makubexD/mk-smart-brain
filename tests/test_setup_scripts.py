"""The two setup scripts that write private configuration. Nothing here reaches Telegram."""

import getpass
import shutil
import stat
import sys
import tomllib
import urllib.error
import warnings
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import config_values  # noqa: E402
import telegram_token  # noqa: E402

TOKEN = "123456789:" + "A" * 35


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for name in ("bot/bot.toml", "sender/sender.toml", "jobs/jobs.toml"):
        path = tmp_path / "config" / name
        path.parent.mkdir(parents=True)
        shutil.copy(ROOT / f"{path.stem}.example.toml", path)
    monkeypatch.setenv("BRAIN_HOME", str(tmp_path))
    return tmp_path


def read(home: Path, name: str) -> dict[str, object]:
    return tomllib.loads((home / "config" / name).read_text("utf-8"))


def answer_telegram(monkeypatch: pytest.MonkeyPatch, confirm: str) -> None:
    update = {"message": {"chat": {"type": "private"}, "from": {"id": 42}, "text": "private words"}}
    replies = {"getMe": {"username": "some_bot"}, "getUpdates": [update]}
    monkeypatch.setattr(telegram_token, "call", lambda _token, method: replies[method])
    monkeypatch.setattr(telegram_token, "read_token", lambda: TOKEN)
    monkeypatch.setattr("builtins.input", lambda _prompt: confirm)


def test_token_is_stored_in_both_files_and_never_printed(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    answer_telegram(monkeypatch, "y")
    assert telegram_token.main() == 0
    for name in telegram_token.CONFIG_FILES:
        assert read(home, name)["bot_token"] == TOKEN
        assert stat.S_IMODE((home / "config" / name).stat().st_mode) == 0o600
    out = capsys.readouterr().out
    assert "Telegram id: 42" in out
    assert TOKEN not in out and "private words" not in out


def test_token_is_not_stored_without_a_yes(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    answer_telegram(monkeypatch, "")
    assert telegram_token.main() == 1
    assert read(home, "bot/bot.toml")["bot_token"] == ""


def test_values_keep_what_is_skipped_and_ask_again_for_a_bad_one(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client_id = "1-a.apps.googleusercontent.com"
    answers = iter(
        [client_id, "has space", "secret-secret", "https://hc.example/x/", "https://hc.example/y", "", "", ""]
    )
    monkeypatch.setattr("builtins.input", lambda _prompt: next(answers))
    monkeypatch.setattr("getpass.getpass", lambda _prompt: next(answers))
    assert config_values.main() == 0
    bot = read(home, "bot/bot.toml")
    assert (bot["google_client_id"], bot["google_client_secret"]) == (client_id, "secret-secret")
    assert read(home, "jobs/jobs.toml")["ping_vivo"] == "https://hc.example/y"


@pytest.mark.parametrize(
    "failure",
    [
        urllib.error.HTTPError(f"https://x/bot{TOKEN}", 401, "no", {}, None),
        urllib.error.URLError("timed out"),
        ValueError(f"unknown url type: https://x/bot{TOKEN}"),
    ],
)
def test_a_failed_check_writes_nothing_and_hides_the_token(
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    failure: Exception,
) -> None:
    def refuse(*_args: object, **_kwargs: object) -> None:
        raise failure

    monkeypatch.setattr("urllib.request.urlopen", refuse)
    monkeypatch.setattr(telegram_token, "read_token", lambda: TOKEN)
    assert telegram_token.main() == 1
    shown = capsys.readouterr()
    assert TOKEN not in shown.out + shown.err
    assert read(home, "bot/bot.toml")["bot_token"] == ""


def test_token_is_not_read_where_it_would_show(monkeypatch: pytest.MonkeyPatch) -> None:
    def echoing(_prompt: str) -> str:
        warnings.warn("echo", getpass.GetPassWarning, stacklevel=1)
        return TOKEN

    monkeypatch.setattr("getpass.getpass", echoing)
    with pytest.raises(SystemExit):
        telegram_token.read_token()

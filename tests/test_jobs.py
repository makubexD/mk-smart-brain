"""What `jobs` pings, and when (spec-operations.md section 5; B7)."""

import logging
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import httpx
import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from brain import __main__ as cli
from brain import backup, health, jobs, run_state
from brain.clock import FixedClock
from brain.config import ConfigError
from test_delivery_due import EVENING
from test_sender import dsn

SECRET = "s3cret-address"
VIVO, TELEGRAM = f"https://hc-ping.example/{SECRET}-vivo", f"https://hc-ping.example/{SECRET}-telegram"
MINUTE = timedelta(minutes=1)
# Nothing listens on port 1.
UNREACHABLE = "host=127.0.0.1 port=1 dbname=brain user=backup password=s3cret-password"


class Stop(BaseException):
    pass


class Pinged:
    """healthchecks.io for tests: it records each request and answers `OK`."""

    def __init__(self) -> None:
        self.requests = []
        self.replies = []  # `httpx.Response` or an exception, used in order before any `OK`
        self.health = httpx.Response(200, json={"status": "up"})  # or an exception: what `api` says

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.host == "api":
            if isinstance(self.health, Exception):
                raise self.health
            return self.health
        if self.replies:
            reply = self.replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply
        return httpx.Response(200, text="OK")

    @property
    def addresses(self) -> list[str]:
        return [str(request.url) for request in self.requests]


@pytest.fixture
def pinged() -> Pinged:
    return Pinged()


@pytest.fixture
def client(pinged: Pinged) -> Iterator[httpx.Client]:
    with httpx.Client(transport=httpx.MockTransport(pinged)) as client:
        yield client


@pytest.fixture
def database(fresh_database: str) -> str:
    return fresh_database


@pytest.fixture
def state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "state"
    directory.mkdir(mode=0o700)
    monkeypatch.setenv("BRAIN_STATE_DIR", str(directory))
    return directory


@pytest.fixture
def clock() -> FixedClock:
    return FixedClock(EVENING)


def settings_for(backup_dsn: str, vivo: str = VIVO, telegram: str = TELEGRAM, api: str = "") -> jobs.Config:
    return jobs.Config(
        backup_dsn,
        vivo,
        telegram,
        health_every=MINUTE,
        stale=5 * MINUTE,
        stuck=30 * MINUTE,
        ping_timeout=timedelta(seconds=10),
        connect_timeout=timedelta(seconds=2),
        statement_timeout=timedelta(seconds=30),
        ping_copia="",
        backup=backup.Config(backup_dsn, "nowhere", "age1nope", 7, 90, timedelta(seconds=10)),
        backup_grace=timedelta(hours=24),
        backup_retry=30 * MINUTE,
        # One slice for the whole wait, so that each sleep is a pass.
        request_check=MINUTE,
        ping_api=api,
    )


def all_alive(state: Path, clock: FixedClock) -> None:
    for process in health.PROCESSES:
        run_state.Recorder(state, process, clock).cycle()


def run_passes(settings, clock, client, monkeypatch, passes: int, between=None) -> list[int]:
    """`passes` passes a minute apart, as the loop makes them. Returns the seconds it asked to sleep."""
    pauses = []

    def sleep(seconds: float) -> None:
        pauses.append(seconds)
        if len(pauses) == passes:
            raise Stop
        clock.advance(timedelta(seconds=seconds))
        if between:
            between(len(pauses))

    monkeypatch.setattr(jobs.timer, "sleep", sleep)
    with pytest.raises(Stop):
        jobs.run(settings, clock, {}, client)
    return pauses


def test_b7_each_good_check_is_an_empty_get_to_its_address(database, state, clock, client, pinged):
    all_alive(state, clock)

    jobs.run(settings_for(dsn(database, "backup")), clock, {}, client, once=True)

    assert pinged.addresses == [VIVO, TELEGRAM]
    assert [(request.method, request.content) for request in pinged.requests] == [("GET", b"")] * 2


def test_b7_a_failing_check_adds_fail_to_its_address(database, state, clock, client, pinged):
    run_state.Recorder(state, "sender", clock).problem("cannot_send")

    jobs.run(settings_for(dsn(database, "backup")), clock, {}, client, once=True)

    assert pinged.addresses == [f"{VIVO}/fail", f"{TELEGRAM}/fail"]


def test_b7_an_empty_address_sends_nothing_and_its_check_is_named(database, state, clock, client, pinged, caplog):
    caplog.set_level(logging.INFO)
    all_alive(state, clock)

    jobs.run(settings_for(dsn(database, "backup"), vivo=""), clock, {}, client, once=True)

    assert pinged.addresses == [TELEGRAM]
    assert "check vivo has no address" in caplog.text


@pytest.mark.parametrize(
    "reply, said",
    [
        (httpx.Response(200, text="OK (not found)"), "status=200"),
        (httpx.Response(500, text="OK"), "status=500"),
        (httpx.ConnectError(f"cannot reach {VIVO}"), "error=ConnectError"),
        (httpx.InvalidURL(f"bad {VIVO}"), "error=InvalidURL"),
    ],
    ids=["wrong address", "server error", "unreachable", "invalid address"],
)
def test_b7_a_ping_that_failed_is_logged_without_its_address_and_the_pass_goes_on(
    reply, said, database, state, clock, client, pinged, caplog
):
    caplog.set_level(logging.DEBUG)
    all_alive(state, clock)
    pinged.replies = [reply]

    jobs.run(settings_for(dsn(database, "backup")), clock, {}, client, once=True)

    assert pinged.addresses == [VIVO, TELEGRAM]
    assert f"ping failed: check vivo, {said}" in caplog.text
    assert SECRET not in caplog.text


@pytest.mark.parametrize("role", ["app", "owner", "ticker"])
def test_another_roles_dsn_is_refused(role, database, state, clock, client, pinged):
    with pytest.raises(ConfigError, match="backup_dsn does not connect as backup"):
        jobs.run(settings_for(dsn(database, role)), clock, {}, client)

    assert pinged.requests == []


def test_b7_an_unreachable_database_fails_vivo_once_it_has_been_so_for_a_while(
    state, clock, client, pinged, monkeypatch, caplog
):
    all_alive(state, clock)

    pauses = run_passes(settings_for(UNREACHABLE), clock, client, monkeypatch, 7)

    # Nothing for the first five minutes; no `telegram` ping, since the database cannot say.
    assert pinged.addresses == [f"{VIVO}/fail"] * 2
    assert pauses == [60] * 7
    assert "database error=OperationalError" in caplog.text
    assert "s3cret-password" not in caplog.text


def test_b7_a_database_lost_mid_pass_fails_vivo(database, state, clock, client, pinged, monkeypatch):
    all_alive(state, clock)

    def lost(*args):
        raise psycopg.OperationalError("Secreto")

    monkeypatch.setattr(health, "overdue", lost)

    jobs.run(settings_for(dsn(database, "backup")), clock, {}, client, once=True)

    assert pinged.addresses == [f"{VIVO}/fail"]


def test_an_error_in_a_pass_leaves_the_next_one(database, state, clock, client, pinged, monkeypatch, caplog):
    all_alive(state, clock)
    real = health.alive

    def broken(*args):
        monkeypatch.setattr(health, "alive", real)
        raise ValueError("Secreto")

    monkeypatch.setattr(health, "alive", broken)

    run_passes(settings_for(dsn(database, "backup")), clock, client, monkeypatch, 2)

    assert pinged.addresses == [VIVO, TELEGRAM]
    assert "the pass failed, error=ValueError" in caplog.text
    assert "Secreto" not in caplog.text


def test_what_is_overdue_is_remembered_between_passes(database, state, clock, client, pinged, monkeypatch):
    seen = []

    def remember(conn, states, now, stuck, holidays, rows):
        seen.append(dict(rows))
        rows["row"] = now
        return True

    monkeypatch.setattr(health, "telegram_ok", remember)

    run_passes(settings_for(dsn(database, "backup"), vivo=""), clock, client, monkeypatch, 2)

    assert seen == [{}, {"row": EVENING}]


def test_the_timeouts_reach_the_connection(database):
    watch = jobs._Watch(settings_for(dsn(database, "backup")), Path(), FixedClock(EVENING), {}, None, EVENING, True)

    with psycopg.connect(watch._dsn()) as conn:
        assert conn.execute("SHOW statement_timeout").fetchone()[0] == "30s"
        assert conn.info.get_parameters()["connect_timeout"] == "2"


def test_the_options_of_the_dsn_are_kept(database):
    backup_dsn = make_conninfo(dsn(database, "backup"), options="-c default_transaction_read_only=on")
    watch = jobs._Watch(settings_for(backup_dsn), Path(), FixedClock(EVENING), {}, None, EVENING, True)

    with psycopg.connect(watch._dsn()) as conn:
        assert conn.execute("SHOW statement_timeout").fetchone()[0] == "30s"
        assert conn.execute("SHOW default_transaction_read_only").fetchone()[0] == "on"


@pytest.mark.parametrize("gap, kept", [(6, True), (7, False)])
def test_what_was_seen_is_forgotten_after_a_pause(gap, kept, database, state, clock, client, pinged, monkeypatch):
    seen = []

    def remember(conn, states, now, stuck, holidays, rows):
        seen.append(dict(rows))
        rows["row"] = now
        return True

    monkeypatch.setattr(health, "telegram_ok", remember)
    # `health_every` passes by itself: the pause is what is added to it, up to `gap` minutes in all.
    pause = (gap - 1) * MINUTE

    run_passes(
        settings_for(dsn(database, "backup"), vivo=""), clock, client, monkeypatch, 2, lambda _: clock.advance(pause)
    )

    assert bool(seen[1]) is kept


def test_the_command_checks_once(database, state, tmp_path, monkeypatch, pinged, capsys):
    configuration = tmp_path / "config"
    configuration.mkdir(mode=0o700)
    path = configuration / "jobs.toml"
    backup_dsn = make_conninfo(dsn(database, "backup"))
    required = f'backup_dsn = "{backup_dsn}"\nbackup_folder = "t:nowhere"\nbackup_public_key = "age1nope"\n'
    path.write_text(f'{required}ping_vivo = "{VIVO}"\n', encoding="utf-8")
    path.chmod(0o600)
    monkeypatch.setenv("BRAIN_CONFIG_DIR", str(configuration))
    real = httpx.Client
    # A new one each time: the command closes its client.
    monkeypatch.setattr(cli.httpx, "Client", lambda: real(transport=httpx.MockTransport(pinged)))
    monkeypatch.setattr(cli, "SystemClock", lambda: FixedClock(EVENING))
    monkeypatch.setattr(cli.logging, "basicConfig", lambda **kwargs: None)

    assert cli.main(["jobs", "--once"]) == 0

    assert capsys.readouterr().out == "checked\n"
    assert pinged.addresses == [f"{VIVO}/fail"]

    monkeypatch.delenv("BRAIN_STATE_DIR")
    assert cli.main(["jobs", "--once"]) == 1
    assert "BRAIN_STATE_DIR" in capsys.readouterr().err


@pytest.mark.parametrize("passes, told", [(1, []), (5, []), (6, [f"{TELEGRAM}/fail"])])
def test_a_failing_telegram_is_not_told_just_after_the_start(
    passes, told, database, state, clock, client, pinged, monkeypatch
):
    run_state.Recorder(state, "bot", clock).problem(run_state.BAD_TOKEN)

    run_passes(settings_for(dsn(database, "backup"), vivo=""), clock, client, monkeypatch, passes)

    assert pinged.addresses == told


def test_a_good_telegram_is_told_at_the_start(database, state, clock, client, pinged, monkeypatch):
    run_passes(settings_for(dsn(database, "backup"), vivo=""), clock, client, monkeypatch, 1)

    assert pinged.addresses == [TELEGRAM]


HEALTH = "http://api:8765/health"
API = f"https://hc-ping.example/{SECRET}-api"


def check_api(database: str, clock: FixedClock, client: httpx.Client) -> None:
    jobs.run(settings_for(dsn(database, "backup"), api=API), clock, {}, client, once=True)


def test_with_no_address_api_is_not_asked(database, state, clock, client, pinged):
    all_alive(state, clock)

    jobs.run(settings_for(dsn(database, "backup")), clock, {}, client, once=True)

    assert HEALTH not in pinged.addresses


def test_an_api_that_is_up_pings_good(database, state, clock, client, pinged):
    all_alive(state, clock)

    check_api(database, clock, client)

    assert pinged.addresses == [VIVO, TELEGRAM, HEALTH, API]


@pytest.mark.parametrize(
    "health",
    [
        httpx.ConnectError("down"),
        httpx.ReadTimeout("slow"),
        httpx.Response(503, json={"status": "up"}),
        httpx.Response(200, json={"status": "other"}),
        httpx.Response(200, text="<html>"),
    ],
    ids=["down", "timeout", "an error status", "a wrong body", "no json"],
)
def test_an_api_that_does_not_answer_pings_fail_and_vivo_stays_good(health, database, state, clock, client, pinged):
    all_alive(state, clock)
    pinged.health = health

    check_api(database, clock, client)

    assert pinged.addresses == [VIVO, TELEGRAM, HEALTH, f"{API}/fail"]


@pytest.mark.parametrize(("passes", "told"), [(5, []), (6, [f"{API}/fail"])], ids=["just started", "after a while"])
def test_a_failing_api_is_not_told_just_after_the_start(
    passes, told, database, state, clock, client, pinged, monkeypatch
):
    pinged.health = httpx.ConnectError("down")
    settings = settings_for(dsn(database, "backup"), vivo="", telegram="", api=API)

    run_passes(settings, clock, client, monkeypatch, passes)

    assert [address for address in pinged.addresses if address != HEALTH] == told

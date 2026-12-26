"""A copy asked for from the chat: `bot` writes the request and `jobs` makes it. The remote is a local directory."""

import json
import logging
from dataclasses import replace
from datetime import time, timedelta
from zoneinfo import ZoneInfo

import pytest

from brain import backup, backup_runs, jobs, pg_tools, run_state
from test_backup_files import key, state  # noqa: F401  fixtures
from test_backup_runs import BAD, HOUR, START, World, admin, world  # noqa: F401  fixtures
from test_jobs import Stop, client, pinged, run_passes  # noqa: F401  fixtures

CHECK = timedelta(seconds=5)
MINUTE = timedelta(minutes=1)


def ask(world: World, at=START) -> str:
    world.clock.set(at)
    return backup.request(world.state, world.clock)


def result(world: World) -> tuple[str | None, bool | None]:
    values = run_state.read(world.state, backup.STATE)
    return values.get(backup.REQUEST_DONE), values.get(backup.REQUEST_OK)


def a_copy_at_the_slot(world: World) -> None:
    world.pass_at(START)
    assert world.copies() == 1


def test_a_request_is_an_id_and_an_instant_in_its_own_file(world: World):
    first, second = ask(world), ask(world)

    assert first != second
    written = json.loads((world.state / "backup_request.json").read_text())
    assert (written["id"], run_state.instant(written["at"])) == (second, START)
    assert written.keys() == {"id", "at"}
    assert backup.requested(world.state) == second


def test_a_request_that_cannot_be_written_raises(world: World):
    (world.state / "backup_request.json").mkdir()

    with pytest.raises(OSError):
        backup.request(world.state, world.clock)

    assert [path.suffix for path in world.state.iterdir() if path.suffix == ".tmp"] == []


@pytest.mark.parametrize("frequency", ["daily", "never"])
def test_a_request_runs_outside_its_slot_once(world: World, frequency):
    a_copy_at_the_slot(world)
    world.choose(frequency)
    asked = ask(world, START + HOUR)

    world.pass_at(START + HOUR)
    world.pass_at(START + 2 * HOUR)

    assert (world.copies(), result(world)) == (2, (asked, True))
    assert backup.requested(world.state) is None


def test_a_request_runs_inside_the_retry_wait(world: World):
    world.pass_at(START, BAD)
    asked = ask(world, START + MINUTE)

    world.pass_at(START + MINUTE)

    assert (world.copies(), result(world)) == (1, (asked, True))


def test_two_requests_before_a_pass_make_one_copy(world: World):
    a_copy_at_the_slot(world)
    ask(world, START + HOUR)
    asked = ask(world, START + HOUR)

    world.pass_at(START + HOUR)
    world.pass_at(START + 2 * HOUR)

    assert (world.copies(), result(world)[0]) == (2, asked)


def test_a_new_request_during_a_run_makes_one_more_after_it(world: World, monkeypatch):
    world.choose("never")
    real, later = backup._copy, []

    def copy_and_ask(*arguments):
        if not later:
            later.append(backup.request(world.state, world.clock))
        return real(*arguments)

    monkeypatch.setattr(backup, "_copy", copy_and_ask)
    first = ask(world)

    world.pass_at(START)
    assert result(world)[0] == first

    world.pass_at(START + MINUTE)
    world.pass_at(START + 2 * MINUTE)

    assert (world.copies(), result(world)[0]) == (2, later[0])


def test_a_failed_request_is_done_not_ok_and_not_repeated(world: World):
    world.choose("never")
    asked = ask(world)

    world.pass_at(START, BAD)
    world.pass_at(START + 2 * HOUR)

    assert (world.copies(), result(world)) == (0, (asked, False))
    assert run_state.instant(run_state.read(world.state, backup.STATE)[backup.FAILED_AT]) == START


def test_the_result_is_written_with_the_instant_it_belongs_to(world: World, monkeypatch):
    seen = []
    monkeypatch.setattr(backup, "_remove_old", lambda *_: seen.append(run_state.read(world.state, backup.STATE)))
    asked = ask(world)

    world.pass_at(START)

    [values] = seen
    assert (values[backup.REQUEST_DONE], values[backup.REQUEST_OK]) == (asked, True)
    assert run_state.instant(values[backup.OK_AT]) == START


def killed(world: World, at=START) -> str:
    """A request that a run tried and never finished."""
    asked = ask(world, at)
    run_state.write(world.state, backup.STATE, {backup.REQUEST_TRIED: asked, backup.TRIED_AT: at})
    return asked


def test_a_killed_request_is_repeated_after_the_retry_wait(world: World):
    world.choose("never")
    asked = killed(world)

    world.pass_at(START + 29 * MINUTE)
    assert world.copies() == 0

    world.pass_at(START + 30 * MINUTE)
    assert (world.copies(), result(world)) == (1, (asked, True))


def test_a_clock_gone_back_runs_a_tried_request_at_once(world: World):
    world.choose("never")
    killed(world, START)

    world.pass_at(START - HOUR)

    assert world.copies() == 1


def test_a_clock_gone_back_does_not_repeat_a_done_request(world: World):
    world.choose("never")
    ask(world)
    world.pass_at(START)

    world.pass_at(START - HOUR)

    assert world.copies() == 1


def test_with_no_account_nothing_runs_and_the_request_stays(world: World):
    (world.state / "rclone.conf").unlink()
    asked = ask(world)

    world.pass_at(START)

    assert not world.remote.exists()
    assert backup.requested(world.state) == asked


def test_while_the_command_holds_the_lock_the_request_is_kept(world: World):
    world.choose("never")
    asked = ask(world)

    with backup.lock(world.state) as held:
        assert held
        world.pass_at(START)
    assert backup.requested(world.state) == asked

    world.pass_at(START + MINUTE)
    assert result(world) == (asked, True)


@pytest.mark.parametrize("content", ["{not json", "[]", '{"id": 5}', '{"id": ""}', "{}"])
def test_a_damaged_request_file_is_ignored(world: World, content):
    world.choose("never")
    (world.state / "backup_request.json").write_text(content)

    world.pass_at(START)

    assert (world.copies(), backup.requested(world.state)) == (0, None)


def test_a_state_file_that_cannot_be_written_does_not_repeat_the_dump(world: World, monkeypatch):
    world.choose("never")
    ask(world)
    calls = []
    monkeypatch.setattr(backup, "_copy", lambda *arguments: calls.append(arguments) or 1)
    monkeypatch.setattr(backup, "_remove_old", lambda *_: None)
    (world.state / "backup.json").mkdir()

    run_passes(world.settings(), world.clock, world.client, monkeypatch, 3)

    assert len(calls) == 1


def test_a_scheduled_run_in_between_does_not_repeat_the_request(world: World, monkeypatch):
    calls = []
    monkeypatch.setattr(backup, "_copy", lambda *arguments: calls.append(arguments) or 1)
    monkeypatch.setattr(backup, "_remove_old", lambda *_: None)
    runs = backup_runs.Runs(world.settings().backup, HOUR, HOUR, world.state, world.clock)
    (world.state / "backup.json").mkdir()
    ask(world)
    daily = backup_runs.Schedule("daily", time(3), ZoneInfo("UTC"))

    for schedule in (replace(daily, frequency="never"), daily, replace(daily, frequency="never")):
        runs.check(schedule, START, wait=True)

    assert len(calls) == 2


def waits(world: World, monkeypatch, passes: int, between=None, settings: jobs.Config | None = None):
    """Run the loop until it has made `passes` passes. The seconds of each slice it slept."""
    slices, made = [], []
    real = jobs._Watch.check

    def check(watch):
        made.append(watch.clock.now())
        if len(made) > passes:
            raise Stop
        real(watch)

    def sleep(seconds):
        slices.append(seconds)
        world.clock.advance(timedelta(seconds=seconds))
        if between:
            between(len(slices))

    monkeypatch.setattr(jobs._Watch, "check", check)
    monkeypatch.setattr(jobs.timer, "sleep", sleep)
    settings = settings or replace(world.settings(), request_check=CHECK)
    with pytest.raises(Stop):
        jobs.run(settings, world.clock, {}, world.client)
    return slices, made


def test_without_a_request_the_wait_lasts_health_every(world: World, monkeypatch):
    world.choose("never")

    slices, made = waits(world, monkeypatch, 2)

    assert slices == [5.0] * 24
    assert [later - earlier for earlier, later in zip(made, made[1:], strict=False)] == [MINUTE, MINUTE]


def test_the_last_slice_is_what_is_left_of_the_wait(world: World, monkeypatch):
    world.choose("never")

    slices, _ = waits(world, monkeypatch, 1, settings=replace(world.settings(), request_check=timedelta(seconds=25)))

    assert slices == [25.0, 25.0, 10.0]


def test_a_request_ends_the_wait_early(world: World, monkeypatch):
    world.choose("never")

    _, made = waits(world, monkeypatch, 2, lambda slept: slept == 2 and backup.request(world.state, world.clock))

    assert made[1] - made[0] == 2 * CHECK
    assert made[2] - made[1] == MINUTE


def database_down(world, monkeypatch):
    settings = world.settings()
    return replace(settings, backup_dsn="host=127.0.0.1 port=1 dbname=none", request_check=CHECK)


def no_owner(world, monkeypatch):
    world.admin.execute("UPDATE app_user SET status = 'disabled'")


def locked(world, monkeypatch):
    held = backup.lock(world.state)
    held.__enter__()
    # Kept alive until the test ends.
    world.held = held


def unwritable(world, monkeypatch):
    (world.state / "backup.json").mkdir()


def killed_run(world, monkeypatch):
    run_state.write(
        world.state,
        backup.STATE,
        {backup.REQUEST_TRIED: backup.requested(world.state), backup.TRIED_AT: START},
    )


@pytest.mark.parametrize("trouble", [database_down, no_owner, locked, unwritable, killed_run])
def test_one_request_gives_one_early_pass(world: World, monkeypatch, trouble, caplog):
    caplog.set_level(logging.CRITICAL)
    world.choose("never")
    ask(world)
    settings = trouble(world, monkeypatch)

    _, made = waits(world, monkeypatch, 3, settings=settings)

    gaps = [later - earlier for earlier, later in zip(made, made[1:], strict=False)]
    assert gaps == [CHECK, MINUTE, MINUTE]


def test_a_tool_failure_of_a_requested_run_is_logged_as_before(world: World, monkeypatch, caplog):
    def fail(*_):
        raise pg_tools.ToolError("pg_dump", 1)

    monkeypatch.setattr(backup, "_copy", fail)
    world.choose("never")
    asked = ask(world)

    world.pass_at(START)

    assert result(world) == (asked, False)
    assert "backup failed, error=ToolError, tool=pg_dump" in caplog.text
    assert asked not in caplog.text

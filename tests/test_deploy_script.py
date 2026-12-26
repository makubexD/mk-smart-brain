"""`scripts/deploy.sh` against a fake `docker`: what it calls, in what order, and what it refuses."""

import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "scripts" / "deploy.sh"
CONFIGURATION = (
    "config/db/superuser_password",
    "config/admin/config.toml",
    "config/bot/bot.toml",
    "config/ticker/ticker.toml",
    "config/sender/sender.toml",
    "config/jobs/jobs.toml",
)
# Records its arguments, and fails when they hold what the test says.
FAKE_DOCKER = f"""#!{sys.executable}
import json, os, sys
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(json.dumps(sys.argv[1:]) + "\\n")
failing = os.environ.get("FAKE_FAIL")
sys.exit(1 if failing and failing in " ".join(sys.argv[1:]) else 0)
"""


def fake(directory: Path, name: str, content: str) -> None:
    path = directory / name
    path.write_text(content)
    path.chmod(0o755)


@dataclass
class Machine:
    directory: Path
    home: Path

    def deploy(self, *arguments: str, **environment: str) -> subprocess.CompletedProcess:
        kept = {key: value for key, value in os.environ.items() if not key.startswith(("BRAIN_", "COMPOSE_"))}
        return subprocess.run(
            ["bash", str(SCRIPT), *arguments],
            cwd=self.directory,
            env={
                **kept,
                "PATH": f"{self.directory / 'bin'}{os.pathsep}{os.environ['PATH']}",
                # So that no default leads to the real `~/brain`.
                "HOME": str(self.directory),
                "BRAIN_HOME": str(self.home),
                "FAKE_LOG": str(self.directory / "docker.log"),
                **environment,
            },
            capture_output=True,
            text=True,
        )

    def calls(self) -> list[list[str]]:
        log = self.directory / "docker.log"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def commands(self) -> list[str]:
        """Each call, without what every `compose` call starts with."""
        said = [" ".join(call) for call in self.calls()]
        return [command.removeprefix("compose -p brain -f compose.yaml ") for command in said]

    def initialise(self) -> None:
        for name in CONFIGURATION:
            (self.home / name).parent.mkdir(parents=True, exist_ok=True)
            (self.home / name).touch()

    def install(self) -> None:
        self.initialise()
        (self.home / "installed").touch()


@pytest.fixture
def machine(tmp_path: Path) -> Machine:
    (tmp_path / "bin").mkdir()
    fake(tmp_path / "bin", "docker", FAKE_DOCKER)
    return Machine(tmp_path, tmp_path / "brain")


def succeeds(done: subprocess.CompletedProcess) -> None:
    assert done.returncode == 0, done.stderr


def refused(machine: Machine, done: subprocess.CompletedProcess, said: str) -> None:
    assert done.returncode != 0
    assert said in done.stderr
    assert machine.calls() == []


def test_init_builds_then_writes_the_configuration_as_you(machine: Machine) -> None:
    succeeds(machine.deploy("init"))

    run = f"run --rm --network none --user {os.getuid()}:{os.getgid()} -v {machine.home}:/home-dir brain-app:live"
    assert machine.commands() == ["build", f"{run} init-config /home-dir --examples /app/examples"]
    assert machine.home.stat().st_mode & 0o777 == 0o700


def test_init_does_not_run_on_an_installed_app(machine: Machine) -> None:
    machine.install()

    refused(machine, machine.deploy("init"), "already installed")


def test_a_failed_build_writes_nothing(machine: Machine) -> None:
    assert machine.deploy("init", FAKE_FAIL="build").returncode != 0

    assert machine.commands() == ["build"]


@pytest.mark.parametrize(
    ("command", "called"),
    [
        (("create-owner", "--telegram-id", "1", "--name", "An Example"), "run --rm admin create-owner"),
        (("backup",), "run --rm jobs backup"),
    ],
)
def test_admin_runs_in_the_service_that_has_the_files(machine: Machine, command: tuple, called: str) -> None:
    machine.install()

    succeeds(machine.deploy("admin", *command))

    (call,) = machine.calls()
    assert " ".join(call).startswith(f"compose -p brain -f compose.yaml {called}")
    assert call[-len(command) :] == list(command)


def test_admin_needs_the_app_installed(machine: Machine) -> None:
    machine.initialise()

    refused(machine, machine.deploy("admin", "backup"), "not installed")


@pytest.mark.parametrize("missing", CONFIGURATION)
@pytest.mark.parametrize("command", [("admin", "backup"), ("status",), ("restart", "bot")])
def test_a_missing_file_is_named(machine: Machine, command: tuple, missing: str) -> None:
    machine.install()
    (machine.home / missing).unlink()

    refused(machine, machine.deploy(*command), missing)


@pytest.mark.parametrize(
    ("command", "called"),
    [
        (("status",), "ps"),
        (("logs",), "logs --tail=200 -f"),
        (("logs", "bot"), "logs --tail=200 -f bot"),
        (("restart",), "restart"),
        (("restart", "bot"), "restart bot"),
        (("stop", "jobs"), "stop jobs"),
    ],
)
def test_the_service_commands_need_no_install(machine: Machine, command: tuple, called: str) -> None:
    machine.initialise()

    succeeds(machine.deploy(*command))

    assert machine.commands() == [called]


def test_the_shell_does_not_choose_the_project(machine: Machine) -> None:
    machine.install()

    succeeds(machine.deploy("status", COMPOSE_PROJECT_NAME="other", COMPOSE_FILE="other.yaml"))

    assert machine.commands() == ["ps"]


def test_another_project_and_the_offline_file(machine: Machine) -> None:
    machine.install()

    succeeds(machine.deploy("status", BRAIN_PROJECT="brain-smoke", BRAIN_OFFLINE="1"))

    assert machine.calls() == [
        ["compose", "-p", "brain-smoke", "-f", "compose.yaml", "-f", "scripts/compose.offline.yaml", "ps"]
    ]


def test_a_relative_home_is_made_absolute(machine: Machine) -> None:
    succeeds(machine.deploy("init", BRAIN_HOME="relative"))

    assert f"{machine.directory / 'relative'}:/home-dir" in machine.calls()[-1]


def test_a_home_inside_a_repository_is_refused(machine: Machine) -> None:
    (machine.directory / ".git").mkdir()

    refused(machine, machine.deploy("init"), "git repository")
    assert not machine.home.exists()


@pytest.mark.parametrize("command", [(), ("nothing",), ("admin",)])
def test_an_unknown_command_is_refused(machine: Machine, command: tuple) -> None:
    machine.install()

    refused(machine, machine.deploy(*command), "usage:")


def test_root_is_refused(machine: Machine) -> None:
    fake(machine.directory / "bin", "id", "#!/bin/sh\necho 0\n")

    refused(machine, machine.deploy("init"), "root")

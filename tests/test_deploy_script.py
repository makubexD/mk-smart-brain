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
    "config/api/api.toml",
)
FOLDERS = ("state", "download")
CONFINEMENT = ("--cap-drop", "ALL", "--security-opt", "no-new-privileges")
# Records its arguments, fails when they hold what the test says, and answers for one container a service.
FAKE_DOCKER = f"""#!{sys.executable}
import json, os, sys
arguments = sys.argv[1:]
log = os.environ["FAKE_LOG"]
with open(log, "a") as file:
    file.write(json.dumps(arguments) + "\\n")
with open(log + ".env", "a") as file:
    file.write(json.dumps([os.environ.get("BRAIN_DB"), os.environ.get("BRAIN_RESTART")]) + "\\n")
with open(log + ".api", "a") as file:
    file.write(json.dumps([os.environ.get("BRAIN_API_ADDRESS"), os.environ.get("BRAIN_API_PORT")]) + "\\n")
failing = os.environ.get("FAKE_FAIL")
if failing and failing in " ".join(arguments):
    sys.exit(1)
if arguments[:2] == ["volume", "ls"]:
    print(os.environ.get("FAKE_VOLUMES", ""))
containers = json.loads(os.environ.get("FAKE_CONTAINERS", "{{}}"))
if "-aq" in arguments:
    if containers.get(arguments[-1], {{}}) is not None:
        print("id-" + arguments[-1])
elif arguments[0] == "inspect" and ".Mounts" in arguments[2]:
    print(os.environ.get("FAKE_SOURCE", os.environ["BRAIN_HOME"] + "/config/db"))
elif arguments[0] == "inspect":
    said = {{"running": "true", "restarts": 0, "started": "2020-01-01T00:00:00Z"}}
    container = containers.get(arguments[-1].removeprefix("id-"), {{}})
    said.update(container)
    with open(log) as file:
        if "--force-recreate" in file.read():
            said.update(container.get("after_up", {{}}))
    fields = {{"State.Running": "running", "RestartCount": "restarts", "State.StartedAt": "started"}}
    line = arguments[2]
    for field, key in fields.items():
        line = line.replace("{{{{." + field + "}}}}", str(said[key]))
    print(line)
"""


# The calls that only ask about containers.
READS = ("ps -aq", "inspect")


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
                "BRAIN_SETTLE_SECONDS": "0",
                **environment,
            },
            capture_output=True,
            text=True,
        )

    def calls(self) -> list[list[str]]:
        log = self.directory / "docker.log"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def settings(self) -> list[list[str | None]]:
        """`BRAIN_DB` and `BRAIN_RESTART` of each call."""
        return [json.loads(line) for line in (self.directory / "docker.log.env").read_text().splitlines()]

    def published(self) -> set[tuple[str, str]]:
        """The address and port that each call was given for `api`."""
        return {tuple(json.loads(line)) for line in (self.directory / "docker.log.api").read_text().splitlines()}

    def commands(self) -> list[str]:
        """Each call, without what every `compose` call starts with."""
        said = [" ".join(call) for call in self.calls()]
        return [command.removeprefix("compose -p brain -f compose.yaml ") for command in said]

    def changes(self) -> list[str]:
        """The commands, without the questions about containers."""
        return [command for command in self.commands() if not command.startswith((*READS, "logs"))]

    def initialise(self) -> None:
        for name in CONFIGURATION:
            (self.home / name).parent.mkdir(parents=True, exist_ok=True)
            (self.home / name).touch()
        for name in FOLDERS:
            (self.home / name).mkdir(exist_ok=True)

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

    run = f"run --rm --pull never --network none --user {os.getuid()}:{os.getgid()} {' '.join(CONFINEMENT)}"
    init = f"-v {machine.home}:/home-dir brain-app:live init-config /home-dir --examples /app/examples"
    assert machine.changes() == ["build", f"{run} {init}"]
    assert machine.home.stat().st_mode & 0o777 == 0o700


def test_init_does_not_run_on_an_installed_app(machine: Machine) -> None:
    machine.install()

    refused(machine, machine.deploy("init"), "already installed")


def test_a_failed_build_writes_nothing(machine: Machine) -> None:
    assert machine.deploy("init", FAKE_FAIL="build").returncode != 0

    assert machine.changes() == ["build"]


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

    (change,) = machine.changes()
    assert change.startswith(called)
    assert machine.calls()[-1][-len(command) :] == list(command)


def test_admin_needs_the_app_installed(machine: Machine) -> None:
    machine.initialise()

    refused(machine, machine.deploy("admin", "backup"), "not installed")


@pytest.mark.parametrize("missing", CONFIGURATION)
@pytest.mark.parametrize("command", [("admin", "backup"), ("status",), ("restart", "bot")])
def test_a_missing_file_is_named(machine: Machine, command: tuple, missing: str) -> None:
    machine.install()
    (machine.home / missing).unlink()

    refused(machine, machine.deploy(*command), missing)


@pytest.mark.parametrize("missing", FOLDERS)
def test_rclone_needs_each_folder_that_it_mounts(machine: Machine, missing: str) -> None:
    machine.initialise()
    (machine.home / missing).rmdir()

    refused(machine, machine.deploy("rclone", "lsf"), f"{machine.home / missing} is missing")


@pytest.mark.parametrize(
    "command",
    [
        ("install",),
        ("update",),
        ("status",),
        ("logs",),
        ("restart",),
        ("stop",),
        ("admin", "backup"),
        ("drill", "copy", "key"),
        ("recover", "copy", "key"),
    ],
    ids=lambda command: command[0],
)
def test_every_command_but_init_needs_state(machine: Machine, command: tuple) -> None:
    machine.initialise()
    (machine.directory / "copy").touch()
    (machine.directory / "key").touch()
    (machine.home / "state").rmdir()

    refused(machine, machine.deploy(*command), f"{machine.home / 'state'} is missing")


@pytest.mark.parametrize(
    ("command", "installed_first"),
    [("install", False), ("update", True), ("status", True), ("logs", True), ("restart", True), ("stop", True)],
)
def test_only_rclone_needs_download(machine: Machine, command: str, installed_first: bool) -> None:
    machine.install() if installed_first else machine.initialise()
    (machine.home / "download").rmdir()

    succeeds(machine.deploy(command))


@pytest.mark.parametrize(
    ("command", "called"),
    [
        (("status",), "ps -a"),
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

    assert [said for said in machine.commands() if not said.startswith(READS)] == [called]


def test_the_shell_does_not_choose_the_project(machine: Machine) -> None:
    machine.install()

    succeeds(machine.deploy("status", COMPOSE_PROJECT_NAME="other", COMPOSE_FILE="other.yaml"))

    assert machine.commands() == ["ps -a"]


def test_another_project_and_the_offline_file(machine: Machine) -> None:
    machine.install()

    succeeds(machine.deploy("status", BRAIN_PROJECT="brain-smoke", BRAIN_OFFLINE="1"))

    assert machine.calls() == [
        ["compose", "-p", "brain-smoke", "-f", "compose.yaml", "-f", "scripts/compose.offline.yaml", "ps", "-a"]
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


START = "up -d --force-recreate --no-deps bot ticker sender jobs"
START_API = "up -d --force-recreate --no-deps api"
STOP = "stop bot ticker sender jobs api"
SET_UP = ["run --rm admin setup-database", "run --rm admin migrate"]
UPDATE = ["build", "up -d --wait db", "run --rm jobs backup", STOP, *SET_UP, START, START_API]


def installed(machine: Machine) -> bool:
    return (machine.home / "installed").exists()


def test_install_sets_up_starts_and_says_what_is_next(machine: Machine) -> None:
    machine.initialise()

    done = machine.deploy("install")

    succeeds(done)
    assert machine.changes() == ["build", "up -d --wait db", *SET_UP, START, START_API]
    assert installed(machine)
    assert "admin create-owner" in done.stdout


def test_every_service_is_checked_after_the_start(machine: Machine) -> None:
    machine.initialise()

    succeeds(machine.deploy("install"))

    commands = machine.commands()
    checked = [command.removeprefix("ps -aq ") for command in commands if command.startswith("ps -aq ")]
    # The first `db` asks whose installation the containers are.
    assert checked == ["db", "db", "bot", "ticker", "sender", "jobs", "db", "api"]
    assert commands.index("ps -aq db") < commands.index(START) < commands.index("ps -aq bot")


def test_update_backs_up_stops_migrates_and_starts(machine: Machine) -> None:
    machine.install()

    done = machine.deploy("update")

    succeeds(done)
    assert machine.changes() == UPDATE
    assert "stopped" not in done.stderr


@pytest.mark.parametrize("failing", ["build", "jobs backup"])
def test_an_update_that_cannot_build_or_back_up_stops_nothing(machine: Machine, failing: str) -> None:
    machine.install()

    done = machine.deploy("update", FAKE_FAIL=failing)

    assert done.returncode != 0
    last = next(step for step in UPDATE if failing in step)
    assert machine.changes() == UPDATE[: UPDATE.index(last) + 1]
    assert "stopped" not in done.stderr


@pytest.mark.parametrize("failing", ["setup-database", "admin migrate"])
def test_an_update_that_cannot_migrate_says_the_app_is_stopped(machine: Machine, failing: str) -> None:
    machine.install()

    done = machine.deploy("update", FAKE_FAIL=failing)

    assert done.returncode != 0
    assert START not in machine.changes()
    assert "the app is stopped" in done.stderr
    assert "no new migration" in done.stderr
    succeeds(machine.deploy("update"))


def test_an_update_whose_start_fails_leaves_nothing_running(machine: Machine) -> None:
    machine.install()

    done = machine.deploy("update", FAKE_CONTAINERS=json.dumps({"sender": {"restarts": 2}}))

    assert done.returncode != 0
    assert machine.changes()[-2:] == [START, STOP]
    assert "the app is stopped" in done.stderr


def test_an_app_that_could_not_be_stopped_is_not_called_stopped(machine: Machine) -> None:
    machine.install()

    done = machine.deploy("update", FAKE_FAIL=STOP)

    assert done.returncode != 0
    assert "the app is stopped" not in done.stderr


def test_a_second_install_is_refused(machine: Machine) -> None:
    machine.install()

    refused(machine, machine.deploy("install"), "already installed")


def test_install_while_recovering_is_refused(machine: Machine) -> None:
    machine.initialise()
    (machine.home / "recovering").touch()

    done = machine.deploy("install")

    assert done.returncode != 0 and "recovery" in done.stderr
    # It asks whose the project is first: the refusal offers to delete its volume.
    assert machine.changes() == []


def test_update_needs_the_app_installed(machine: Machine) -> None:
    machine.initialise()

    refused(machine, machine.deploy("update"), "not installed")


@pytest.mark.parametrize(
    ("environment", "named"),
    [
        ({"FAKE_FAIL": "admin migrate"}, ""),
        ({"FAKE_CONTAINERS": json.dumps({"bot": {"restarts": 1}})}, "bot"),
        ({"FAKE_CONTAINERS": json.dumps({"jobs": {"running": "false"}})}, "jobs"),
        ({"FAKE_CONTAINERS": json.dumps({"ticker": None})}, "ticker"),
        ({"FAKE_CONTAINERS": json.dumps({"db": {"running": "false"}})}, "db"),
        ({"FAKE_CONTAINERS": json.dumps({"db": {"after_up": {"restarts": 1}}})}, "db"),
        ({"FAKE_CONTAINERS": json.dumps({"db": {"after_up": {"started": "2021-01-01T00:00:00Z"}}})}, "db"),
    ],
    ids=["migrate", "restarted", "not running", "no container", "db down", "db restarted", "db started again"],
)
def test_a_failed_install_can_be_run_again(machine: Machine, environment: dict, named: str) -> None:
    machine.initialise()

    done = machine.deploy("install", **environment)

    assert done.returncode != 0
    assert not installed(machine)
    if named:
        assert f"{named} did not stay up" in done.stderr
        assert f"logs --tail=20 {named}" in machine.commands()
    succeeds(machine.deploy("install"))
    assert installed(machine)


def test_a_database_restarted_long_ago_passes(machine: Machine) -> None:
    machine.initialise()

    succeeds(machine.deploy("install", FAKE_CONTAINERS=json.dumps({"db": {"restarts": 3}})))


COPY_NAME = "brain-20260101T030000Z.dump.age"
DRILL = "compose -p brain-drill -f compose.yaml "
REMOVE = f"{DRILL}--profile admin down -v --remove-orphans"


@pytest.fixture
def files(machine: Machine) -> tuple[Path, Path]:
    """A copy and a key, as the owner would hand them over."""
    machine.initialise()
    copy, key = machine.directory / COPY_NAME, machine.directory / "key.txt"
    copy.touch()
    key.touch()
    return copy, key


def restores(copy: Path, key: Path, project: str, kind: str) -> str:
    mounted = f"-v {copy}:/restore/{copy.name}:ro -v {key}:/restore-key/identity:ro"
    command = f"restore /restore/{copy.name} --identity /restore-key/identity {kind}"
    return f"compose -p {project} -f compose.yaml run --rm {mounted} admin {command}"


def test_a_drill_restores_apart_and_removes_what_it_made(machine: Machine, files: tuple) -> None:
    done = machine.deploy("drill", *map(str, files))

    succeeds(done)
    assert machine.commands() == [
        REMOVE,
        f"{DRILL}up -d --wait db",
        restores(*files, "brain-drill", "--drill"),
        REMOVE,
    ]
    assert machine.settings() == [["postgres", "no"]] * 4
    assert "Delete the key file" in done.stderr


@pytest.mark.parametrize("failing", ["up -d", "restore"])
def test_a_drill_that_fails_is_still_removed(machine: Machine, files: tuple, failing: str) -> None:
    done = machine.deploy("drill", *map(str, files), FAKE_FAIL=failing)

    assert done.returncode != 0
    assert machine.commands()[-1] == REMOVE
    assert "the drill passed" not in done.stdout


def test_only_a_drill_ever_deletes_a_volume(machine: Machine, files: tuple) -> None:
    for command in (("install",), ("update",), ("drill", *map(str, files)), ("stop",), ("restart",)):
        succeeds(machine.deploy(*command))

    deleting = [command for command in machine.commands() if "down" in command or " -v --remove" in command]
    assert deleting == [REMOVE, REMOVE]


def test_relative_paths_are_mounted_as_absolute_ones(machine: Machine, files: tuple) -> None:
    succeeds(machine.deploy("drill", COPY_NAME, "key.txt"))

    assert restores(*files, "brain-drill", "--drill") in machine.commands()


@pytest.mark.parametrize("missing", [0, 1], ids=["copy", "key"])
def test_a_missing_file_is_refused(machine: Machine, files: tuple, missing: int) -> None:
    files[missing].unlink()

    refused(machine, machine.deploy("drill", *map(str, files)), str(files[missing]))


@pytest.mark.parametrize("linked", [False, True], ids=["inside", "a link into one"])
def test_a_key_inside_a_repository_is_refused(machine: Machine, files: tuple, linked: bool) -> None:
    copy, key = files
    repository = machine.directory / "repository"
    (repository / ".git").mkdir(parents=True)
    key = key.rename(repository / "key.txt")
    if linked:
        (machine.directory / "link.txt").symlink_to(key)
        key = machine.directory / "link.txt"

    refused(machine, machine.deploy("drill", str(copy), str(key)), "git repository")


def test_a_key_inside_the_apps_folder_is_refused(machine: Machine, files: tuple) -> None:
    copy, key = files
    key = key.rename(machine.home / "download" / "key.txt")

    refused(machine, machine.deploy("drill", str(copy), str(key)), "the app can reach it")


def test_a_drill_needs_both_files(machine: Machine, files: tuple) -> None:
    refused(machine, machine.deploy("drill", str(files[0])), "usage:")


LIVE = "compose -p brain -f compose.yaml "
REMOVE_BY_HAND = "docker compose -p brain --profile admin down -v --remove-orphans"


def recovering(machine: Machine) -> bool:
    return (machine.home / "recovering").exists()


def test_recover_restores_then_sets_up_and_starts(machine: Machine, files: tuple) -> None:
    done = machine.deploy("recover", *map(str, files))

    succeeds(done)
    said = [command.removeprefix(LIVE) for command in machine.changes()]
    restore = restores(*files, "brain", "--recovery").removeprefix(LIVE)
    assert said == ["volume ls -q", "build", "up -d --wait db", restore, *SET_UP, START, START_API]
    database = [setting[0] for call, setting in zip(machine.calls(), machine.settings(), strict=True) if "up" in call]
    # `db` for the restore, then the app and `api`.
    assert database == ["postgres", None, None]
    assert installed(machine) and not recovering(machine)
    assert "old machine must be off" in done.stdout
    assert "create-owner" not in done.stdout


@pytest.mark.parametrize("marked", [False, True], ids=["other data", "a failed restore"])
def test_recover_needs_an_empty_volume(machine: Machine, files: tuple, marked: bool) -> None:
    if marked:
        (machine.home / "recovering").touch()

    done = machine.deploy("recover", *map(str, files), FAKE_VOLUMES="other\nbrain_pgdata")

    assert done.returncode != 0
    assert machine.changes() == ["volume ls -q"]
    assert (REMOVE_BY_HAND in done.stderr) is marked
    assert recovering(machine) is marked and not installed(machine)


def test_another_volumes_name_does_not_stop_a_recovery(machine: Machine, files: tuple) -> None:
    succeeds(machine.deploy("recover", *map(str, files), FAKE_VOLUMES="brain-drill_pgdata\nbrain_pgdata2"))


def test_recover_on_an_installed_app_is_refused(machine: Machine, files: tuple) -> None:
    (machine.home / "installed").touch()

    refused(machine, machine.deploy("recover", *map(str, files)), "already installed")


def test_recover_stops_when_the_volumes_cannot_be_listed(machine: Machine, files: tuple) -> None:
    done = machine.deploy("recover", *map(str, files), FAKE_FAIL="volume ls")

    assert done.returncode != 0
    assert machine.changes() == ["volume ls -q"]
    assert not recovering(machine)


@pytest.mark.parametrize("failing", ["up -d --wait", "--recovery"])
def test_a_failed_restore_stays_marked_and_can_be_run_again(machine: Machine, files: tuple, failing: str) -> None:
    done = machine.deploy("recover", *map(str, files), FAKE_FAIL=failing)

    assert done.returncode != 0
    assert recovering(machine) and not installed(machine)
    assert START not in machine.changes()
    assert machine.commands()[-1] == "stop db"
    assert REMOVE_BY_HAND in done.stderr
    assert "Delete the key file" in done.stderr
    assert not [command for command in machine.commands() if "down" in command]

    succeeds(machine.deploy("recover", *map(str, files)))
    assert installed(machine) and not recovering(machine)


@pytest.mark.parametrize("failing", ["admin migrate", "force-recreate"])
def test_a_failure_after_the_restore_is_finished_with_install(machine: Machine, files: tuple, failing: str) -> None:
    done = machine.deploy("recover", *map(str, files), FAKE_FAIL=failing)

    assert done.returncode != 0
    assert not recovering(machine) and not installed(machine)
    assert "Finish with: bash scripts/deploy.sh install" in done.stderr
    assert "Delete the key file" in done.stderr and "old machine must be off" in done.stderr
    assert machine.commands()[-1] == STOP
    assert not [command for command in machine.commands() if "down" in command]
    succeeds(machine.deploy("install"))


def rclone_call(machine: Machine, *flags: str) -> list[str]:
    mounts = ["-v", f"{machine.home}/state:/state", "-v", f"{machine.home}/download:/download"]
    start = ["run", "--rm", *flags, "--pull", "never", "--user", f"{os.getuid()}:{os.getgid()}"]
    image = ["--entrypoint", "rclone", "brain-app:live", "--config", "/state/rclone.conf"]
    return [*start, *CONFINEMENT, *mounts, *image]


@pytest.mark.parametrize(("offline", "flags"), [("", ()), ("1", ("--network", "none"))], ids=["online", "offline"])
def test_rclone_runs_outside_compose(machine: Machine, offline: str, flags: tuple) -> None:
    machine.initialise()

    succeeds(machine.deploy("rclone", "lsf", "drive:cerebro", BRAIN_OFFLINE=offline))

    assert machine.calls() == [[*rclone_call(machine, *flags), "lsf", "drive:cerebro"]]


def test_rclone_needs_init(machine: Machine) -> None:
    refused(machine, machine.deploy("rclone", "lsf"), "run init first")


OTHER_HOME = "/elsewhere/brain/config/db"
# Each command that checks whose the containers are, and how the machine must be for it to get there.
CHECKED = {
    "init": (("init",), None),
    "install": (("install",), Machine.initialise),
    "update": (("update",), Machine.install),
    "recover": (("recover", "copy", "key"), Machine.initialise),
    "admin": (("admin", "backup"), Machine.install),
    "restart": (("restart",), Machine.initialise),
    "stop": (("stop",), Machine.initialise),
    "network": (("network",), Machine.install),
}


def prepared(machine: Machine, name: str) -> tuple[str, ...]:
    command, prepare = CHECKED[name]
    if prepare:
        prepare(machine)
    (machine.directory / "copy").touch()
    (machine.directory / "key").touch()
    return command


@pytest.mark.parametrize("name", CHECKED)
def test_another_installations_containers_are_left_alone(machine: Machine, name: str) -> None:
    done = machine.deploy(*prepared(machine, name), FAKE_SOURCE=OTHER_HOME)

    assert done.returncode != 0
    assert OTHER_HOME in done.stderr and f"{machine.home}/config/db" in done.stderr
    assert "docker compose -p brain --profile admin down`" in done.stderr
    # `restart` would find no container after `down`, and start nothing.
    assert "bash scripts/deploy.sh update`" in done.stderr
    # With no backup account linked, `update` stops before it starts the app.
    assert f"delete {machine.home}/installed and run `install`" in done.stderr
    assert " -v" not in done.stderr
    assert all(said.startswith(READS) for said in machine.commands())
    assert not recovering(machine)
    assert name != "init" or not machine.home.exists()


@pytest.mark.parametrize("failing", ["ps -aq db", "inspect"])
@pytest.mark.parametrize("name", CHECKED)
def test_a_check_that_cannot_be_made_stops_the_command(machine: Machine, name: str, failing: str) -> None:
    done = machine.deploy(*prepared(machine, name), FAKE_FAIL=failing)

    assert done.returncode != 0
    assert "could not" in done.stderr
    assert all(said.startswith(READS) for said in machine.commands())


@pytest.mark.parametrize("name", ["init", "admin", "restart", "stop"])
def test_with_no_container_there_is_nothing_to_compare(machine: Machine, name: str) -> None:
    containers = json.dumps({"db": None})

    succeeds(machine.deploy(*prepared(machine, name), FAKE_CONTAINERS=containers, FAKE_SOURCE=OTHER_HOME))

    assert not [said for said in machine.commands() if said.startswith("inspect")]


@pytest.mark.parametrize("command", [("status",), ("logs",), ("drill", "copy", "key")], ids=lambda command: command[0])
def test_what_changes_no_installation_is_not_checked(machine: Machine, command: tuple) -> None:
    machine.install()
    (machine.directory / "copy").touch()
    (machine.directory / "key").touch()

    succeeds(machine.deploy(*command, FAKE_SOURCE=OTHER_HOME))

    assert not [said for said in machine.commands() if said.startswith("inspect")]


@pytest.mark.parametrize("command", [("install",), ("drill", "copy", "key")], ids=lambda command: command[0])
def test_a_project_named_like_a_drill_is_refused(machine: Machine, command: tuple) -> None:
    machine.initialise()
    (machine.directory / "copy").touch()
    (machine.directory / "key").touch()

    refused(machine, machine.deploy(*command, BRAIN_PROJECT="x-drill"), "ends in -drill")


def test_another_installations_volume_is_never_offered_for_removal(machine: Machine) -> None:
    machine.initialise()
    (machine.home / "recovering").touch()

    done = machine.deploy("install", FAKE_SOURCE=OTHER_HOME)

    assert OTHER_HOME in done.stderr
    assert "down -v" not in done.stderr


@pytest.mark.parametrize("failing", ["admin migrate", "setup-database"])
def test_api_is_stopped_before_a_migration_and_stays_so_if_it_fails(machine: Machine, failing: str) -> None:
    machine.install()

    done = machine.deploy("update", FAKE_FAIL=failing)

    assert done.returncode != 0
    commands = machine.changes()
    assert commands.index(STOP) < commands.index("run --rm admin setup-database")
    assert START_API not in commands
    assert commands[-1] == STOP


@pytest.mark.parametrize(
    "environment",
    [{"FAKE_FAIL": "--no-deps api"}, {"FAKE_CONTAINERS": json.dumps({"api": {"restarts": 1}})}],
    ids=["up fails", "restarts"],
)
@pytest.mark.parametrize("command", ["install", "update"])
def test_a_failed_api_only_warns(machine: Machine, command: str, environment: dict) -> None:
    machine.install() if command == "update" else machine.initialise()

    done = machine.deploy(command, **environment)

    succeeds(done)
    assert "warning: api did not stay up" in done.stderr
    assert "logs --tail=20 api" in machine.commands()
    assert "the app is stopped" not in done.stderr
    assert installed(machine)


def test_recover_starts_api(machine: Machine, files: tuple) -> None:
    succeeds(machine.deploy("recover", *map(str, files)))

    assert START_API in machine.changes()


def test_network_recreates_only_api(machine: Machine) -> None:
    machine.install()

    succeeds(machine.deploy("network"))

    assert machine.changes() == [START_API]


def test_network_needs_the_app_installed(machine: Machine) -> None:
    machine.initialise()

    refused(machine, machine.deploy("network"), "not installed")


def test_with_no_network_file_api_is_on_this_machine_only(machine: Machine) -> None:
    machine.install()

    # Compose lets the shell win over a `.env`, so what is exported here is what counts.
    succeeds(machine.deploy("network", BRAIN_API_ADDRESS="0.0.0.0", BRAIN_API_PORT="1"))

    assert machine.published() == {("127.0.0.1", "8765")}


@pytest.mark.parametrize(
    ("content", "address", "port"),
    [
        ("BRAIN_API_ADDRESS=192.168.1.20\nBRAIN_API_PORT=9000\n", "192.168.1.20", "9000"),
        ("\nBRAIN_API_PORT=65535", "127.0.0.1", "65535"),
        ("BRAIN_API_ADDRESS=10.0.0.5", "10.0.0.5", "8765"),
        ("# casa\n  # otra\n   \nBRAIN_API_ADDRESS=172.31.0.2", "172.31.0.2", "8765"),
        ("BRAIN_API_ADDRESS=100.100.1.1", "100.100.1.1", "8765"),
    ],
    ids=["both", "port, no last newline", "address", "a comment", "a VPN"],
)
def test_the_network_file_chooses_the_address(machine: Machine, content: str, address: str, port: str) -> None:
    machine.install()
    (machine.home / "network.env").write_text(content)

    succeeds(machine.deploy("network", BRAIN_API_ADDRESS="0.0.0.0"))

    assert machine.published() == {(address, port)}


@pytest.mark.parametrize(
    "line",
    [
        "BRAIN_API_ADDRESS=0.0.0.0",
        "BRAIN_API_ADDRESS=8.8.8.8",
        "BRAIN_API_ADDRESS=172.32.0.1",
        "BRAIN_API_ADDRESS=100.128.0.1",
        "BRAIN_API_ADDRESS=::",
        "BRAIN_API_ADDRESS=myhost",
        "BRAIN_API_ADDRESS=256.1.1.1",
        "BRAIN_API_ADDRESS=$(touch marker)",
        "BRAIN_API_ADDRESS=10.0.0.5; touch marker",
        'BRAIN_API_ADDRESS="10.0.0.5"',
        "BRAIN_API_PORT=0",
        "BRAIN_API_PORT=08",
        "BRAIN_API_PORT=65536",
        "BRAIN_TAG=other",
        "BRAIN_API_PORT=9000\nBRAIN_API_PORT=9001",
    ],
)
def test_a_network_file_with_anything_else_is_refused(machine: Machine, line: str) -> None:
    machine.install()
    (machine.home / "network.env").write_text(line + "\n")

    refused(machine, machine.deploy("network"), "network.env")
    assert not (machine.directory / "marker").exists()

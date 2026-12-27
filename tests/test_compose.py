"""`compose.yaml` as Docker Compose reads it: who reaches what, and who sees which file (spec-api.md R11)."""

import json
import os
import re
import subprocess
from pathlib import Path

import pytest

REPOSITORY = Path(__file__).parents[1]
HOME = "/invented/brain"
VALUES = {"BRAIN_HOME": HOME, "BRAIN_UID": "1234", "BRAIN_GID": "1235"}
APPS = {"bot", "ticker", "sender", "jobs"}
ALWAYS_ON = {"db", *APPS, "api"}
SERVICES = {*ALWAYS_ON, "admin"}


def read(*arguments: str, values: dict[str, str] = VALUES) -> subprocess.CompletedProcess:
    environment = {key: value for key, value in os.environ.items() if not key.startswith(("BRAIN_", "COMPOSE_"))}
    command = ["docker", "compose", "--env-file", os.devnull, "-f", "compose.yaml", *arguments]
    return subprocess.run(
        [*command, "--profile", "admin", "config", "--format", "json"],
        cwd=REPOSITORY,
        env={**environment, **values},
        capture_output=True,
        text=True,
    )


def parsed(*arguments: str) -> dict:
    done = read(*arguments)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@pytest.fixture(scope="module")
def project() -> dict:
    return parsed()


def mounts(service: dict) -> dict[str, str]:
    """Each target and its source, under `BRAIN_HOME` for the directories of this machine."""
    return {volume["target"]: volume["source"].removeprefix(f"{HOME}/") for volume in service.get("volumes", [])}


def rendered_bind(tmp_path: Path, create_host_path: str) -> dict:
    """How this Compose writes the option out: versions differ in which of the two values they leave unwritten."""
    probe = tmp_path / f"{create_host_path}.yaml"
    volume = f"{{type: bind, source: /a, target: /b, bind: {{create_host_path: {create_host_path}}}}}"
    probe.write_text(f"name: probe\nservices:\n  s:\n    image: x\n    volumes: [{volume}]\n")
    command = ["docker", "compose", "-f", str(probe), "config", "--format", "json"]
    done = subprocess.run(command, capture_output=True, text=True, check=True)
    return json.loads(done.stdout)["services"]["s"]["volumes"][0].get("bind", {})


def test_no_directory_is_made_by_docker(project: dict, tmp_path: Path) -> None:
    refusing = rendered_bind(tmp_path, "false")
    assert refusing != rendered_bind(tmp_path, "true")
    for name, service in project["services"].items():
        for volume in service["volumes"]:
            if volume["type"] == "bind":
                assert volume.get("bind", {}) == refusing, (name, volume["target"])


def published(project: dict) -> dict[str, list[tuple[str, str, int]]]:
    return {
        name: [(port["host_ip"], port["published"], port["target"]) for port in service["ports"]]
        for name, service in project["services"].items()
        if service.get("ports")
    }


def test_only_the_api_publishes_a_port_and_on_this_machine_only(project: dict) -> None:
    assert set(project["services"]) == SERVICES
    assert published(project) == {"api": [("127.0.0.1", "8765", 8765)]}


def test_the_home_network_is_one_address_and_port() -> None:
    done = read(values={**VALUES, "BRAIN_API_ADDRESS": "192.168.1.20", "BRAIN_API_PORT": "9000"})

    assert done.returncode == 0, done.stderr
    assert published(json.loads(done.stdout)) == {"api": [("192.168.1.20", "9000", 8765)]}


def test_only_what_talks_to_the_world_has_a_way_out(project: dict) -> None:
    for name in SERVICES:
        expected = {"data"} if name in ("db", "ticker", "admin") else {"data", "outside"}
        if name == "api":
            expected = {"data", "api"}
        assert set(project["services"][name]["networks"]) == expected, name
    assert project["networks"]["data"]["internal"] is True
    assert not project["networks"]["outside"].get("internal")
    assert not project["networks"]["api"].get("internal")
    assert project["networks"]["api"]["driver_opts"] == {"com.docker.network.bridge.enable_ip_masquerade": "false"}


def test_each_service_mounts_its_own_configuration_only(project: dict) -> None:
    services = project["services"]
    assert mounts(services["db"]) == {"/var/lib/postgresql/data": "pgdata", "/config": "config/db"}
    for name in APPS | {"admin"}:
        assert mounts(services[name]) == {"/config": f"config/{name}", "/state": "state"}, name
    assert mounts(services["api"]) == {"/config": "config/api"}
    for name, service in services.items():
        for volume in service["volumes"]:
            if volume["type"] == "bind":
                assert volume.get("read_only", False) is (volume["target"] == "/config"), (name, volume["target"])


def test_the_administrator_runs_only_when_asked(project: dict) -> None:
    admin = project["services"]["admin"]

    assert admin["profiles"] == ["admin"]
    assert "restart" not in admin
    assert admin["tmpfs"] == ["/tmp"]
    assert admin["logging"] == {"driver": "none"}


def test_the_processes_run_as_you_from_the_local_image(project: dict) -> None:
    for name in APPS | {"api", "admin"}:
        service = project["services"][name]
        assert (service["user"], service["image"]) == ("1234:1235", "brain-app:live"), name
        assert (service["pull_policy"], service["init"]) == ("never", True), name
        assert (service["cap_drop"], service["security_opt"]) == (["ALL"], ["no-new-privileges:true"]), name
        # `api` has no `state`, so it names none.
        state = {} if name == "api" else {"BRAIN_STATE_DIR": "/state"}
        assert service["environment"] == {"BRAIN_CONFIG_DIR": "/config", **state}, name
        assert service["depends_on"]["db"]["condition"] == "service_healthy", name
    assert [name for name, service in project["services"].items() if "build" in service] == ["jobs"]


def test_what_runs_for_good_restarts_and_keeps_its_logs_small(project: dict) -> None:
    for name in ALWAYS_ON:
        service = project["services"][name]
        assert service["restart"] == "unless-stopped", name
        assert service["logging"] == {"driver": "json-file", "options": {"max-size": "10m", "max-file": "3"}}, name


def test_the_database_image_is_the_tests_one(project: dict, tmp_path: Path) -> None:
    script = REPOSITORY / "scripts" / "pg.sh"
    started = tmp_path / "started"
    fake = tmp_path / "docker"
    # Says what `run` was given, and answers `port`; the other calls just pass.
    fake.write_text(f"""#!/bin/sh
case $1 in
    run) printf '%s\\n' "$@" >'{started}'; echo id ;;
    port) echo 127.0.0.1:1 ;;
esac
""")
    fake.chmod(0o755)
    environment = {**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"}

    done = subprocess.run(["bash", str(script), "true"], env=environment, capture_output=True, text=True)

    assert done.returncode == 0, done.stderr
    assert started.read_text().splitlines()[-1] == project["services"]["db"]["image"]
    # An image named here is one that Dependabot would leave behind.
    assert not re.search(r"postgres:\d", script.read_text())


def test_another_project_gets_its_own_volume() -> None:
    assert parsed("-p", "brain-drill")["volumes"]["pgdata"]["name"] == "brain-drill_pgdata"


@pytest.mark.parametrize("missing", sorted(VALUES))
def test_a_missing_value_refuses_the_file(missing: str) -> None:
    done = read(values={key: value for key, value in VALUES.items() if key != missing})

    assert done.returncode != 0
    assert missing in done.stderr


def test_offline_nothing_has_a_way_out() -> None:
    networks = parsed("-f", "scripts/compose.offline.yaml")["networks"]

    assert [networks[name]["internal"] for name in ("data", "outside", "api")] == [True, True, True]


def test_ci_and_the_image_use_one_uv() -> None:
    # Dependabot updates the Dockerfile's, and not the version that the workflows ask for.
    image = re.search(r"astral-sh/uv:([\d.]+)@", (REPOSITORY / "Dockerfile").read_text())[1]
    workflows = (REPOSITORY / ".github" / "workflows").glob("*.yml")
    asked = {version for path in workflows for version in re.findall(r'version: "([\d.]+)"', path.read_text())}

    assert asked == {image}

#!/usr/bin/env bash
# Set up and run the app on this machine with Docker Compose (spec-operations.md section 2).
# The app's files live in BRAIN_HOME (`~/brain` unless set), outside any repository.
set -euo pipefail

usage() {
    cat >&2 <<'END'
usage: bash scripts/deploy.sh <command>
  init                                  build, and write the first configuration
  install                               first start: database, roles, migrations, processes
  update                                after `git pull`: build, back up, migrate, restart
  admin <command ...>                   create-owner, relink, disable, backup and the like
  status, logs, restart, stop [service]
END
    exit 2
}

die() {
    echo "error: $*" >&2
    exit 1
}

[ $# -gt 0 ] || usage
command=$1
shift
case $command in
    init | install | update | status | logs | restart | stop) ;;
    admin) [ $# -gt 0 ] || usage ;;
    *) usage ;;
esac

BRAIN_UID=$(id -u)
BRAIN_GID=$(id -g)
[ "$BRAIN_UID" != 0 ] || die "do not run this as root: the app runs as you"
# Before the `cd`: a relative one is from where you are.
BRAIN_HOME=$(realpath -m -- "${BRAIN_HOME:-$HOME/brain}")
directory=$BRAIN_HOME
while :; do
    # The containers cannot see this: they get the folders alone.
    [ ! -e "$directory/.git" ] || die "BRAIN_HOME is inside a git repository"
    [ "$directory" != / ] || break
    directory=$(dirname "$directory")
done
export BRAIN_HOME BRAIN_UID BRAIN_GID
cd "$(dirname "$(realpath "$0")")/.."
image=brain-app:${BRAIN_TAG:-live}
# The services that run the app's image for good.
apps=(bot ticker sender jobs)

# The project is always named, so that COMPOSE_PROJECT_NAME in the shell cannot change it.
compose() {
    local files=(-f compose.yaml)
    [ "${BRAIN_OFFLINE:-}" != 1 ] || files+=(-f scripts/compose.offline.yaml)
    docker compose -p "${BRAIN_PROJECT:-brain}" "${files[@]}" "$@"
}

# Every file that `init-config` writes.
require_configuration() {
    local file
    for file in db/superuser_password admin/config.toml bot/bot.toml ticker/ticker.toml sender/sender.toml \
        jobs/jobs.toml; do
        [ -f "$BRAIN_HOME/config/$file" ] || die "$BRAIN_HOME/config/$file is missing: run init first"
    done
}

require_installed() {
    [ -e "$BRAIN_HOME/installed" ] || die "the app is not installed"
}

run_admin() {
    compose run --rm admin "$@"
}

# What `docker inspect` says of a service's container, in the given format. Fails with no container.
inspect_service() {
    local id
    id=$(compose ps -aq "$1") && [ -n "$id" ] && docker inspect --format "$2" "$id"
}

database_state() {
    inspect_service db '{{.State.Running}} {{.RestartCount}} {{.State.StartedAt}}'
}

fail_service() {
    echo "error: $1 did not stay up; its last lines:" >&2
    compose logs --tail=20 "$1" >&2 || true
    exit 1
}

# «Running» alone can be caught between two restarts of a crash loop.
start_and_check() {
    local before service
    before=$(database_state) && [[ $before == "true "* ]] || fail_service db
    # New containers, so that each count of restarts starts at 0.
    compose up -d --force-recreate --no-deps "${apps[@]}"
    sleep "${BRAIN_SETTLE_SECONDS:-10}"
    for service in "${apps[@]}"; do
        [ "$(inspect_service "$service" '{{.State.Running}} {{.RestartCount}}')" = "true 0" ] ||
            fail_service "$service"
    done
    [ "$(database_state)" = "$before" ] || fail_service db
}

# The same for a first start and for an update.
set_up_and_start() {
    run_admin setup-database
    run_admin migrate
    start_and_check
}

# On the way out of an update that did not finish.
report_stopped() {
    # A failed start can leave some of them running, or restarting for ever.
    if ! compose stop "${apps[@]}" >&2; then
        echo "error: the update did not finish, and the app could not be stopped: see status" >&2
        return
    fi
    cat >&2 <<'END'
error: the update did not finish, and the app is stopped.
Going back to the old commit (then update) works only if the update applied no new migration.
Otherwise the way out is a fixed commit, then update.
END
}

[ "$command" = init ] || require_configuration

case $command in
    init)
        # A build would replace the image of the running app.
        [ ! -e "$BRAIN_HOME/installed" ] || die "the app is already installed in $BRAIN_HOME"
        # Before Docker can: it would make it as root.
        mkdir -p "$BRAIN_HOME"
        chmod 700 "$BRAIN_HOME"
        compose build
        # Plain `docker run`: `compose run` would make the folders that it mounts.
        docker run --rm --network none --user "$BRAIN_UID:$BRAIN_GID" -v "$BRAIN_HOME:/home-dir" "$image" \
            init-config /home-dir --examples /app/examples
        echo "/home-dir above is $BRAIN_HOME on this machine"
        ;;
    install)
        [ ! -e "$BRAIN_HOME/installed" ] || die "the app is already installed: use update"
        [ ! -e "$BRAIN_HOME/recovering" ] || die "a recovery has not finished: run recover, not install"
        compose build
        compose up -d --wait db
        set_up_and_start
        touch "$BRAIN_HOME/installed"
        echo "installed. Now: bash scripts/deploy.sh admin create-owner --telegram-id <number> --name <name>"
        ;;
    update)
        require_installed
        compose build
        compose up -d --wait db
        compose run --rm jobs backup
        # Ctrl+C and a stop end through the same trap.
        trap report_stopped EXIT
        trap 'exit 130' INT
        trap 'exit 143' TERM HUP
        compose stop "${apps[@]}"
        set_up_and_start
        trap - EXIT
        echo "updated"
        ;;
    admin)
        require_installed
        service="admin"
        # A backup uses the files of `jobs`.
        [ "$1" != backup ] || service="jobs"
        compose run --rm "$service" "$@"
        ;;
    status) compose ps "$@" ;;
    logs) compose logs --tail=200 -f "$@" ;;
    restart | stop) compose "$command" "$@" ;;
esac

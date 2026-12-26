#!/usr/bin/env bash
# Set up and run the app on this machine with Docker Compose (spec-operations.md section 2).
# The app's files live in BRAIN_HOME (`~/brain` unless set), outside any repository.
set -euo pipefail

usage() {
    cat >&2 <<'END'
usage: bash scripts/deploy.sh <command>
  init                                  build, and write the first configuration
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
    init | status | logs | restart | stop) ;;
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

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
  drill <copy> <key>                    a restore test, apart from the running app
  recover <copy> <key>                  the real restore, on a new machine
  rclone <arguments>                    rclone with the app's account file
  admin <command ...>                   create-owner, relink, disable, enable, backup,
                                        create-api-key, list-api-keys, revoke-api-key
  network                               restart `api` with the address in network.env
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
    init | install | update | network | status | logs | restart | stop) ;;
    admin) [ $# -gt 0 ] || usage ;;
    drill | recover) [ $# -eq 2 ] || usage ;;
    rclone) [ $# -gt 0 ] || usage ;;
    *) usage ;;
esac

# `drill` adds this ending to the project, then deletes what that project holds.
[[ ${BRAIN_PROJECT:-} != *-drill ]] || die "BRAIN_PROJECT ends in -drill: that ending is for drills only"

BRAIN_UID=$(id -u)
BRAIN_GID=$(id -g)
[ "$BRAIN_UID" != 0 ] || die "do not run this as root: the app runs as you"
# The containers cannot see this: they get single folders and files.
in_repository() {
    local directory=$1
    while :; do
        [ ! -e "$directory/.git" ] || return 0
        [ "$directory" != / ] || return 1
        directory=$(dirname "$directory")
    done
}

# Before the `cd`: a relative path is from where you are.
BRAIN_HOME=$(realpath -m -- "${BRAIN_HOME:-$HOME/brain}")
! in_repository "$BRAIN_HOME" || die "BRAIN_HOME is inside a git repository"
if [ "$command" = drill ] || [ "$command" = recover ]; then
    [ -f "$1" ] || die "there is no file $1"
    [ -f "$2" ] || die "there is no file $2"
    # Absolute: Docker reads a bare name given to `-v` as a volume.
    copy=$(realpath -s -- "$1")
    key=$(realpath -s -- "$2")
    # Where it is, and where a link leads.
    for path in "$key" "$(realpath -- "$key")"; do
        ! in_repository "$(dirname "$path")" || die "the key file is inside a git repository"
        # The running app reads `state/`.
        [[ $path != "$BRAIN_HOME"/* ]] || die "the key file is inside $BRAIN_HOME, where the app can reach it"
    done
fi
export BRAIN_HOME BRAIN_UID BRAIN_GID

# Where `api` is published: this machine only, unless `network.env` says otherwise. The file is read, never sourced.
read_network() {
    local file=$BRAIN_HOME/network.env line seen="" octet port private
    BRAIN_API_ADDRESS=127.0.0.1
    BRAIN_API_PORT=8765
    # Both always exported, so that neither the shell nor a `.env` in the checkout can set them.
    export BRAIN_API_ADDRESS BRAIN_API_PORT
    [ -e "$file" ] || return 0
    [ -f "$file" ] && [ -r "$file" ] || die "$file cannot be read"
    octet='(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])'
    port='([1-9][0-9]{0,4})'
    # Loopback, the private ranges and a VPN's 100.64/10: never a public address (spec-api.md section 10).
    private='^(10|127|192\.168|172\.(1[6-9]|2[0-9]|3[01])|100\.(6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7]))\.'
    # The second test keeps a last line that has no newline.
    while IFS= read -r line || [ -n "$line" ]; do
        [[ ! $line =~ ^[[:space:]]*(#|$) ]] || continue
        [[ $seen != *" ${line%%=*} "* ]] || die "$file sets ${line%%=*} twice"
        seen+=" ${line%%=*} "
        if [[ $line =~ ^BRAIN_API_ADDRESS=($octet(\.$octet){3})$ ]] && [[ ${BASH_REMATCH[1]} =~ $private ]]; then
            # The second match replaced `BASH_REMATCH`.
            BRAIN_API_ADDRESS=${line#*=}
        elif [[ $line =~ ^BRAIN_API_PORT=$port$ ]] && ((BASH_REMATCH[1] <= 65535)); then
            BRAIN_API_PORT=${BASH_REMATCH[1]}
        else
            die "$file: only BRAIN_API_ADDRESS=<one private IPv4 address> and BRAIN_API_PORT=<1-65535>"
        fi
    done <"$file"
}
read_network
cd "$(dirname "$(realpath "$0")")/.."
image=brain-app:${BRAIN_TAG:-live}
# The services that run the app's image for good.
apps=(bot ticker sender jobs)
# What is stopped around a migration. `api` is started apart, so that its failure fails no command.
stopped=("${apps[@]}" api)
# What a plain `docker run` needs too: `compose.yaml` gives the services the same.
confinement=(--cap-drop ALL --security-opt no-new-privileges)

# The project is always named, so that COMPOSE_PROJECT_NAME in the shell cannot change it.
compose() {
    local files=(-f compose.yaml)
    [ "${BRAIN_OFFLINE:-}" != 1 ] || files+=(-f scripts/compose.offline.yaml)
    docker compose -p "${BRAIN_PROJECT:-brain}" "${files[@]}" "$@"
}

# Every file that `init-config` writes, and the folders that the command mounts.
require_configuration() {
    local file directory directories=(state)
    for file in db/superuser_password admin/config.toml bot/bot.toml ticker/ticker.toml sender/sender.toml \
        jobs/jobs.toml api/api.toml; do
        [ -f "$BRAIN_HOME/config/$file" ] || die "$BRAIN_HOME/config/$file is missing: run init first"
    done
    # A plain `docker run` would make a missing one as root.
    [ "$command" != rclone ] || directories+=(download)
    for directory in "${directories[@]}"; do
        [ -d "$BRAIN_HOME/$directory" ] || die "$BRAIN_HOME/$directory is missing: make it (mkdir -m 700)"
    done
}

require_installed() {
    [ -e "$BRAIN_HOME/installed" ] || die "the app is not installed"
}

# Another BRAIN_HOME with the same project name would take over its containers and its database.
# shortcut: a volume with no container is not checked, nor is another project building over the image `live`.
refuse_another_home() {
    local id source project=${BRAIN_PROJECT:-brain} expected=$BRAIN_HOME/config/db
    id=$(compose ps -aq db) || die "could not see the containers of project $project"
    [ -n "$id" ] || return 0
    source=$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/config"}}{{.Source}}{{end}}{{end}}' \
        "$id") || die "could not inspect the database container of project $project"
    [ "$source" = "$expected" ] || die "project $project is another installation: its database mounts
  $source
and not
  $expected
If you moved the folder, run \`docker compose -p $project --profile admin down\`, then
\`bash scripts/deploy.sh update\` (\`install\` if the app is not installed yet).
\`update\` needs a linked backup account: without one, delete $BRAIN_HOME/installed and run \`install\`."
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

# Each status by itself: `set -e` is off for a function called under `if`.
api_stays_up() {
    compose up -d --force-recreate --no-deps api || return 1
    sleep "${BRAIN_SETTLE_SECONDS:-10}" || return 1
    [ "$(inspect_service api '{{.State.Running}} {{.RestartCount}}')" = "true 0" ]
}

# Never `fail_service`: the reminders work without `api`.
start_api_or_warn() {
    if ! api_stays_up; then
        compose logs --tail=20 api >&2 || true
        echo "warning: api did not stay up; the rest of the app runs. See: bash scripts/deploy.sh logs api" >&2
    fi
}

# The same for a first start and for an update.
set_up_and_start() {
    run_admin setup-database
    run_admin migrate
    start_and_check
}

# Restores a copy inside `admin`, with both files mounted read only. $1 says what kind of restore.
run_restore() {
    local name
    name=$(basename "$copy")
    compose run --rm -v "$copy:/restore/$name:ro" -v "$key:/restore-key/identity:ro" admin \
        restore "/restore/$name" --identity /restore-key/identity "$1"
}

# Only ever called with the project of a drill: it deletes the database.
remove_drill() {
    compose --profile admin down -v --remove-orphans
}

end_drill() {
    echo "Delete the key file now: $key" >&2
    remove_drill || die "the drill could not be removed: run drill again, or remove project $BRAIN_PROJECT"
}

# For the owner to run: this script never deletes live data.
removal_command() {
    echo "docker compose -p ${BRAIN_PROJECT:-brain} --profile admin down -v --remove-orphans"
}

# A restore goes into an empty volume only.
refuse_existing_data() {
    local volumes volume=${BRAIN_PROJECT:-brain}_pgdata
    volumes=$(docker volume ls -q) || die "could not list the volumes"
    grep -qxF -- "$volume" <<<"$volumes" || return 0
    [ -e "$BRAIN_HOME/recovering" ] || die "the volume $volume holds data that is not from a recovery"
    die "the volume $volume holds a restore that failed. To remove it, then run recover again:
  $(removal_command)"
}

recovery_failed() {
    compose stop db >&2 || echo "error: the database could not be stopped: see status" >&2
    echo "error: the restore did not finish. Remove what it made, then run recover again:" >&2
    echo "  $(removal_command)" >&2
    echo "Delete the key file when you are done with it: $key" >&2
}

# What the owner must do once the data is on this machine.
remind_after_restore() {
    echo "Delete the key file now: $key"
    echo "The old machine must be off: two would use one bot token."
}

finish_with_install() {
    compose stop "${stopped[@]}" >&2 || echo "error: the app could not be stopped: see status" >&2
    echo "error: the data is restored, but the app did not start. Finish with: bash scripts/deploy.sh install" >&2
    remind_after_restore >&2
}

# On the way out of an update that did not finish.
report_stopped() {
    # A failed start can leave some of them running, or restarting for ever.
    if ! compose stop "${stopped[@]}" >&2; then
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
        refuse_another_home
        # Before Docker can: it would make it as root.
        mkdir -p "$BRAIN_HOME"
        chmod 700 "$BRAIN_HOME"
        compose build
        # Plain `docker run`: `compose run` would make the folders that it mounts.
        docker run --rm --pull never --network none --user "$BRAIN_UID:$BRAIN_GID" "${confinement[@]}" \
            -v "$BRAIN_HOME:/home-dir" "$image" init-config /home-dir --examples /app/examples
        echo "/home-dir above is $BRAIN_HOME on this machine"
        ;;
    install)
        [ ! -e "$BRAIN_HOME/installed" ] || die "the app is already installed: use update"
        # Before the next refusal, which gives the command that deletes this project's volume.
        refuse_another_home
        [ ! -e "$BRAIN_HOME/recovering" ] || die "a recovery has not finished: run recover, not install. To start empty
instead, run \`$(removal_command)\` and delete $BRAIN_HOME/recovering"
        compose build
        compose up -d --wait db
        set_up_and_start
        touch "$BRAIN_HOME/installed"
        start_api_or_warn
        echo "installed. With no user yet: bash scripts/deploy.sh admin create-owner --telegram-id <number> --name <name>"
        ;;
    update)
        require_installed
        refuse_another_home
        compose build
        compose up -d --wait db
        compose run --rm jobs backup
        # Ctrl+C and a stop end through the same trap.
        trap report_stopped EXIT
        trap 'exit 130' INT
        trap 'exit 143' TERM HUP
        compose stop "${stopped[@]}"
        set_up_and_start
        trap - EXIT
        start_api_or_warn
        echo "updated"
        ;;
    drill)
        # A project of its own, so its own database volume, starting on the database every server has.
        BRAIN_PROJECT=${BRAIN_PROJECT:-brain}-drill
        export BRAIN_DB=postgres BRAIN_RESTART=no
        # What a killed drill left.
        remove_drill
        trap end_drill EXIT
        trap 'exit 130' INT
        trap 'exit 143' TERM HUP
        compose up -d --wait db
        run_restore --drill
        echo "the drill passed"
        ;;
    recover)
        [ ! -e "$BRAIN_HOME/installed" ] || die "the app is already installed: recover is for a new machine"
        refuse_another_home
        refuse_existing_data
        compose build
        touch "$BRAIN_HOME/recovering"
        trap recovery_failed EXIT
        trap 'exit 130' INT
        trap 'exit 143' TERM HUP
        BRAIN_DB=postgres compose up -d --wait db
        run_restore --recovery
        rm "$BRAIN_HOME/recovering"
        trap finish_with_install EXIT
        set_up_and_start
        touch "$BRAIN_HOME/installed"
        trap - EXIT
        echo "recovered."
        remind_after_restore
        start_api_or_warn
        ;;
    rclone)
        flags=(--rm)
        [ ! -t 0 ] || [ ! -t 1 ] || flags+=(-it)
        [ "${BRAIN_OFFLINE:-}" != 1 ] || flags+=(--network none)
        # Outside Compose, which would make the database volume, and `recover` needs there to be none.
        docker run "${flags[@]}" --pull never --user "$BRAIN_UID:$BRAIN_GID" "${confinement[@]}" \
            -v "$BRAIN_HOME/state:/state" -v "$BRAIN_HOME/download:/download" --entrypoint rclone "$image" \
            --config /state/rclone.conf "$@"
        ;;
    admin)
        require_installed
        refuse_another_home
        service="admin"
        # A backup uses the files of `jobs`.
        [ "$1" != backup ] || service="jobs"
        compose run --rm "$service" "$@"
        ;;
    network)
        require_installed
        refuse_another_home
        compose up -d --force-recreate --no-deps api
        ;;
    status) compose ps -a "$@" ;;
    logs) compose logs --tail=200 -f "$@" ;;
    restart | stop)
        refuse_another_home
        compose "$command" "$@"
        ;;
esac

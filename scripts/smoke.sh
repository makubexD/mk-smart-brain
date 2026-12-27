#!/usr/bin/env bash
# `deploy.sh` against a real Docker: a first start, an update, a drill and a recovery (CI runs this).
# Its own projects, image tag and temporary directories; offline, so nothing reaches Telegram or Google.
set -euo pipefail

cd "$(dirname "$(realpath "$0")")/.."

die() {
    echo "smoke: $*" >&2
    exit 1
}

[ "${BRAIN_PROJECT:-}" != brain ] || die "not with the project of the real app"
live=brain-smoke
second=brain-smoke-recover
export BRAIN_PROJECT=$live BRAIN_TAG=smoke BRAIN_OFFLINE=1
BRAIN_UID=$(id -u)
BRAIN_GID=$(id -g)
export BRAIN_UID BRAIN_GID
image=brain-app:$BRAIN_TAG

temporary=$(mktemp -d)
export BRAIN_HOME=$temporary/first

compose() {
    docker compose -p "$BRAIN_PROJECT" -f compose.yaml -f scripts/compose.offline.yaml "$@"
}

# Only these projects: a killed run leaves a volume with old passwords.
remove() {
    local project
    for project in "$live" "$live-drill" "$second"; do
        BRAIN_PROJECT=$project compose --profile admin down -v --remove-orphans >/dev/null 2>&1 ||
            echo "smoke: could not remove the project $project" >&2
    done
    [ -z "$(docker image ls -q "$image")" ] || docker image rm "$image" >/dev/null
}

finish() {
    local status=$?
    # Invented values only, so the logs may be shown.
    [ "$status" = 0 ] || compose logs --tail=50 >&2 || true
    remove
    rm -rf "$temporary"
    exit "$status"
}

deploy() {
    bash scripts/deploy.sh "$@"
}

step() {
    echo "== smoke: $*"
}

# $1: the file under `config/`, $2: the key, $3: its value.
set_value() {
    sed -i "s|^$2 = .*|$2 = \"$3\"|" "$BRAIN_HOME/config/$1"
    grep -qxF "$2 = \"$3\"" "$BRAIN_HOME/config/$1" || die "$2 was not written to $1"
}

# `api` is up, has never restarted, and answers another container. Offline, no port is published.
check_api() {
    local id
    id=$(compose ps -aq api) && [ -n "$id" ] || die "there is no api container"
    [ "$(docker inspect --format '{{.State.Running}} {{.RestartCount}}' "$id")" = "true 0" ] || die "api did not stay up"
    compose exec -T jobs python -c \
        'import urllib.request; urllib.request.urlopen("http://api:8765/health", timeout=10)' ||
        die "jobs got no answer from api"
}

# What the owner types after `init`, all invented. $1: the port of this home's `api`.
fill() {
    echo "BRAIN_API_PORT=$1" >"$BRAIN_HOME/network.env"
    set_value bot/bot.toml bot_token "123456:invented-token"
    set_value sender/sender.toml bot_token "123456:invented-token"
    set_value jobs/jobs.toml backup_folder "drive:/state/remote"
    set_value jobs/jobs.toml backup_public_key "$public_key"
    (umask 077 && printf '[drive]\ntype = local\n' >"$BRAIN_HOME/state/rclone.conf")
}

remove
trap finish EXIT
trap 'exit 130' INT
trap 'exit 143' TERM HUP

step "init"
deploy init

step "a missing value is named"
said=$(compose run --rm -T --no-deps bot bot --once 2>&1) && die "bot started with no token"
grep -q bot_token <<<"$said" || die "bot did not name bot_token: $said"

mkdir -m 700 "$temporary/keys"
key=$temporary/keys/key.txt
(umask 077 && docker run --rm --network none --entrypoint age-keygen "$image" >"$key")
public_key=$(sed -n 's/^# public key: //p' "$key")
fill 18765

step "an install that fails, then one that passes"
cp "$BRAIN_HOME/config/bot/bot.toml" "$temporary/bot.toml"
set_value bot/bot.toml app_dsn ""
said=$(deploy install 2>&1) && die "install passed with an empty app_dsn"
grep -q "bot did not stay up" <<<"$said" && grep -q app_dsn <<<"$said" || die "install failed for another reason: $said"
[ ! -e "$BRAIN_HOME/installed" ] || die "a failed install was marked as installed"
cp "$temporary/bot.toml" "$BRAIN_HOME/config/bot/bot.toml"
deploy install
check_api

step "the owner, an update and a backup"
deploy admin create-owner --telegram-id 123456 --name "Smoke Test"
# `admin` logs nowhere, and the key still has to reach the terminal.
said=$(deploy admin create-api-key --name smoke) || die "no key was made"
grep -q brain_ <<<"$said" || die "the new key was not shown"
# It would start the due backup itself, and `update` would find one running.
deploy stop jobs
deploy update
deploy status
deploy stop jobs
deploy admin backup

copies=("$BRAIN_HOME"/state/remote/brain-*.dump.age)
copy=${copies[-1]}
[ -f "$copy" ] || die "there is no copy"

step "a drill"
drill=$(deploy drill "$copy" "$key" 2>&1) || die "the drill failed: $drill"
echo "$drill"
! grep -qE "$live-drill-(bot|ticker|sender|jobs)" <<<"$drill" || die "the drill started a process of the app"
[ ! -e "$BRAIN_HOME/state/restored.json" ] || die "the drill left a restore mark"
! docker volume ls -q | grep -qxF "$live-drill_pgdata" || die "the drill left its volume"

step "a recovery on another machine"
export BRAIN_PROJECT=$second BRAIN_HOME=$temporary/second
deploy init
fill 18766
mkdir -m 700 "$BRAIN_HOME/state/remote"
cp "$copy" "$BRAIN_HOME/state/remote/"
deploy rclone copy drive:/state/remote /download
deploy recover "$BRAIN_HOME/download/$(basename "$copy")" "$key"
check_api
owners=$(compose exec -T db psql -U postgres -d brain -tAc "SELECT count(*) FROM app_user WHERE is_owner")
[ "$owners" = 1 ] || die "the owner's row is not there"
# Offline, `bot` cannot tell the owner, so the mark stays.
[ -e "$BRAIN_HOME/state/restored.json" ] || die "the recovery left no mark"

step "passed"

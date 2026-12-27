#!/usr/bin/env bash
# Run a command against a disposable PostgreSQL, exposed as $TEST_DSN.
set -euo pipefail

[ $# -gt 0 ] || { echo "usage: $0 <command...>" >&2; exit 2; }

# The app's own server, which Dependabot updates in one place.
image=$(grep -oE 'postgres:[^[:space:]]+@sha256:[0-9a-f]{64}' "$(dirname "$0")/../compose.yaml") ||
    { echo "no PostgreSQL image in compose.yaml" >&2; exit 1; }

id=''
cleanup() { [ -z "$id" ] || docker rm -f -v "$id" >/dev/null; }
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

id=$(docker run -d -e POSTGRES_PASSWORD=test -p 127.0.0.1::5432 "$image")

deadline=$((SECONDS + 60))
# -h 127.0.0.1: the init-time server listens on the socket only.
until docker exec "$id" pg_isready -q -h 127.0.0.1 -U postgres; do
    if ((SECONDS >= deadline)); then
        echo "PostgreSQL not ready after 60s" >&2
        docker logs "$id" >&2
        exit 1
    fi
    sleep 0.2
done

address=$(docker port "$id" 5432/tcp)
export TEST_DSN="postgresql://postgres:test@${address}/postgres"
export PYTHONDONTWRITEBYTECODE=1

"$@"

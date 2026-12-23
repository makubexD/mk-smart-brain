#!/usr/bin/env bash
# Run a command against a disposable PostgreSQL, exposed as $TEST_DSN.
set -euo pipefail

[ $# -gt 0 ] || { echo "usage: $0 <command...>" >&2; exit 2; }

id=''
cleanup() { [ -z "$id" ] || docker rm -f -v "$id" >/dev/null; }
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

id=$(docker run -d -e POSTGRES_PASSWORD=test -p 127.0.0.1::5432 postgres:17-alpine@sha256:84962f84a57fd2e6333de040999ad81cb6497e10bbf428579955fec06c5db325)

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

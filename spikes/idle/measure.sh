#!/usr/bin/env bash
# Idle memory and image size of the Python and Go services next to PostgreSQL.
set -euo pipefail
cd "$(dirname "$0")"

name="spike-idle-$$"
containers=()
network=''
cleanup() {
    [ ${#containers[@]} -eq 0 ] || docker rm -f -v "${containers[@]}" >/dev/null
    [ -z "$network" ] || docker network rm "$network" >/dev/null
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

docker build -q -t mk-spike-idle-python python >/dev/null
docker build -q -t mk-spike-idle-go go >/dev/null

network=$(docker network create "$name")

db=$(docker run -d --network "$network" --network-alias db -e POSTGRES_PASSWORD=spike postgres:17-alpine)
containers+=("$db")
deadline=$((SECONDS + 60))
until docker exec "$db" pg_isready -q -h 127.0.0.1 -U postgres; do
    ((SECONDS < deadline)) || { docker logs "$db" >&2; exit 1; }
    sleep 0.2
done

url=postgresql://postgres:spike@db:5432/postgres
declare -A service address
for lang in python go; do
    id=$(docker run -d --network "$network" -e DATABASE_URL="$url" -p 127.0.0.1::8000 "mk-spike-idle-$lang")
    containers+=("$id")
    service[$lang]=$id
    address[$lang]=$(docker port "$id" 8000/tcp)
done

for lang in python go; do
    deadline=$((SECONDS + 30))
    until curl -sf -o /dev/null "http://${address[$lang]}/health"; do
        ((SECONDS < deadline)) || { docker logs "${service[$lang]}" >&2; exit 1; }
        sleep 0.2
    done
    for _ in $(seq 100); do
        curl -sf -o /dev/null "http://${address[$lang]}/health" || { echo "$lang: health check failed" >&2; exit 1; }
    done
    echo "$lang: 100 requests ok"
done

sleep 60

# Under the containerd image store, the size is unpacked plus compressed layers.
echo "container  memory  image-bytes(docker image inspect)"
for entry in "postgres:$db" "python:${service[python]}" "go:${service[go]}"; do
    label=${entry%%:*} id=${entry#*:}
    memory=$(docker stats --no-stream --format '{{.MemUsage}}' "$id")
    size=$(docker image inspect --format '{{.Size}}' "$(docker inspect --format '{{.Image}}' "$id")")
    echo "$label  ${memory%% /*}  $size"
done
docker images --format '{{.Repository}}:{{.Tag}} disk={{.Size}}' | grep -E '^(mk-spike-idle-(python|go):|postgres:17-alpine )'

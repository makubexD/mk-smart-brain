#!/usr/bin/env bash
# Restore test without an editor: fetches the newest backup and runs `deploy.sh drill` with your private key.
# Usage, in your own terminal: bash scripts/restore_test.sh
# The key is typed hidden, written to /dev/shm (memory, which the system may swap) and removed on the way out.
# The running app is not touched.
set -euo pipefail

# Before the `cd`, so a relative BRAIN_HOME means what it means to the caller.
BRAIN_HOME=$(realpath -m -- "${BRAIN_HOME:-$HOME/brain}")
export BRAIN_HOME
image=brain-app:${BRAIN_TAG:-live}
# Lines that arrive this soon after the key belong to the same paste.
paste_wait_seconds=0.3
cd "$(dirname "$0")/.."

[ -t 0 ] || { echo "Run this in a terminal of your own." >&2; exit 1; }
folder=$(sed -nE 's/^backup_folder = "(.+)"$/\1/p' "$BRAIN_HOME/config/jobs/jobs.toml")
public_key=$(sed -nE 's/^backup_public_key = "(.+)"$/\1/p' "$BRAIN_HOME/config/jobs/jobs.toml")
if [ -z "$folder" ] || [ -z "$public_key" ]; then
    echo "jobs.toml needs backup_folder and backup_public_key, each as name = \"value\"." >&2
    exit 1
fi

names=$(bash scripts/deploy.sh rclone lsf "$folder")
newest=$(grep '\.age$' <<<"$names" | sort | tail -1 || true)
[ -n "$newest" ] || { echo "No backup in $folder." >&2; exit 1; }

key_file=""
terminal=$(stty -g)
cleanup() {
    # The files first: after the window is closed `stty` fails, and `set -e` would end the trap there.
    rm -f "$BRAIN_HOME/download/$newest" ${key_file:+"$key_file"}
    stty "$terminal" 2>/dev/null || true
}
trap cleanup EXIT
echo "Testing $newest"
bash scripts/deploy.sh rclone copy "$folder/$newest" /download

# The whole output of `age-keygen` may be pasted: lines before the key are skipped and lines after it are read here,
# so none of them reaches the shell, its screen or its history.
stty -echo
printf 'Paste your private key (AGE-SECRET-KEY-..., not shown): '
key=""
while [[ $key != AGE-SECRET-KEY-* ]]; do
    IFS= read -r key || exit 1
done
# Byte by byte, so a last line with no newline is read too.
stty -icanon
while IFS= read -r -t "$paste_wait_seconds" _; do :; done
stty "$terminal"
echo
key_file=$(mktemp -p /dev/shm brain-key.XXXXXX)
printf '%s\n' "$key" >"$key_file"
unset key

# Checked first, so a wrong key is told apart from a damaged backup. `age-keygen` comes from the app's image.
found=$(docker run --rm --pull never --network none --read-only --cap-drop ALL --user "$(id -u):$(id -g)" \
    -v "$key_file:/key:ro" --entrypoint age-keygen "$image" -y /key 2>/dev/null || true)
if [ "$found" != "$public_key" ]; then
    echo "That key does not match the public key in jobs.toml. The drill was not run." >&2
    exit 1
fi

bash scripts/deploy.sh drill "$BRAIN_HOME/download/$newest" "$key_file"

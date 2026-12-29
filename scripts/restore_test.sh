#!/usr/bin/env bash
# Restore test without an editor: fetches the newest backup and runs `deploy.sh drill` with your private key.
# Usage, in your own terminal: bash scripts/restore_test.sh
# The key is typed hidden, kept in memory (/dev/shm) only and removed on the way out. The running app is not touched.
set -euo pipefail

cd "$(dirname "$0")/.."
home=${BRAIN_HOME:-$HOME/brain}

folder=$(sed -nE 's/^backup_folder = "(.+)"$/\1/p' "$home/config/jobs/jobs.toml")
public_key=$(sed -nE 's/^backup_public_key = "(.+)"$/\1/p' "$home/config/jobs/jobs.toml")

read -rsp "Paste your private key (AGE-SECRET-KEY-..., not shown): " key
echo
key_file=$(mktemp -p /dev/shm brain-key.XXXXXX)
trap 'rm -f "$key_file"' EXIT
printf '%s\n' "$key" >"$key_file"
unset key

# Checked first, so a wrong key is told apart from a damaged backup.
if [ "$(age-keygen -y "$key_file" 2>/dev/null)" != "$public_key" ]; then
    echo "That key does not match the public key in jobs.toml. Nothing was run." >&2
    exit 1
fi

newest=$(bash scripts/deploy.sh rclone lsf "$folder" | grep '\.age$' | sort | tail -1)
[ -n "$newest" ] || { echo "No backup in $folder." >&2; exit 1; }
echo "Testing $newest"
bash scripts/deploy.sh rclone copy "$folder/$newest" /download
trap 'rm -f "$key_file" "$home/download/$newest"' EXIT
bash scripts/deploy.sh drill "$home/download/$newest" "$key_file"

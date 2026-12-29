#!/usr/bin/env bash
# Can the Desktop OAuth client, the one a new machine uses, see the backups the bot made?
# Usage, in your own terminal, with a browser on this machine: bash scripts/desktop_client_check.sh
# The client secret is typed hidden. The sign-in lives in a throwaway container's memory and ends with it, so the
# running app and its account file are not touched.
set -euo pipefail

home=${BRAIN_HOME:-$HOME/brain}
image=brain-app:${BRAIN_TAG:-live}
sign_in_seconds=600

[ -t 0 ] || { echo "Run this in a terminal of your own." >&2; exit 1; }
folder=$(sed -nE 's/^backup_folder = "[^":]+:(.+)"$/\1/p' "$home/config/jobs/jobs.toml")
[ -n "$folder" ] || { echo "No backup_folder in jobs.toml." >&2; exit 1; }

read -rp "Desktop client ID: " RCLONE_DRIVE_CLIENT_ID
read -rsp "Desktop client secret (not shown): " RCLONE_DRIVE_CLIENT_SECRET
echo
export RCLONE_DRIVE_CLIENT_ID RCLONE_DRIVE_CLIENT_SECRET

# Host network: the browser hands the sign-in back to 127.0.0.1. The variables are passed by name, so no value is in
# the process list. `config create` prints the token, hence /dev/null; the link to open comes on stderr.
# `-it` and `timeout --foreground` let Ctrl+C end the container.
docker run --rm -it --log-driver none --name brain-desktop-check --network host --pull never --read-only --cap-drop ALL \
    --security-opt no-new-privileges --tmpfs /tmp --user "$(id -u):$(id -g)" -e HOME=/tmp \
    -e RCLONE_CONFIG=/tmp/rclone.conf -e RCLONE_DRIVE_CLIENT_ID -e RCLONE_DRIVE_CLIENT_SECRET \
    --entrypoint sh "$image" -c '
        echo "Open the link below in your browser and sign in with the account of the backups."
        timeout --foreground "$1" rclone config create check drive scope drive.file >/dev/null || exit 1
        found=$(rclone lsf "check:$2" | grep "\.age$" || true)
        if [ -z "$found" ]; then
            echo "FAILED: this client sees no backup."
            exit 1
        fi
        echo "$found"
        echo "PASSED: the Desktop client sees the backups."
    ' sh "$sign_in_seconds" "$folder"

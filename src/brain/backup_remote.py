"""The folder the copies go to, through `rclone`. Every failure is a ToolError."""

import json
import os
from datetime import timedelta
from pathlib import Path
from typing import Any

from brain import pg_tools


class Remote:
    def __init__(self, folder: str, config_file: Path, timeout: timedelta) -> None:
        self._folder = folder
        self._config_file = config_file
        self._timeout = timeout

    def upload(self, path: Path, name: str) -> None:
        """Copy to `<name>.part`: it takes its name only once verified."""
        self._rclone("copyto", str(path), self._path(f"{name}.part"))

    def describe(self, name: str) -> tuple[int, str] | None:
        """The size and MD5 the remote has for `name`; None when it has no such file."""
        for entry in self._list("--hash", "--hash-type", "md5"):
            if entry["Name"] == name:
                return entry["Size"], entry.get("Hashes", {}).get("md5", "")
        return None

    def rename(self, old: str, new: str) -> None:
        self._rclone("moveto", self._path(old), self._path(new))

    def names(self) -> list[str]:
        return [entry["Name"] for entry in self._list()]

    def remove(self, name: str) -> None:
        self._rclone("deletefile", self._path(name))

    def _list(self, *options: str) -> list[dict[str, Any]]:
        return json.loads(self._rclone("lsjson", "--files-only", *options, self._folder))

    def _path(self, name: str) -> str:
        # `drive:` is the remote's root; a slash after the colon would mean another place on some remotes.
        separator = "" if self._folder.endswith((":", "/")) else "/"
        return f"{self._folder}{separator}{name}"

    def _rclone(self, *arguments: str) -> bytes:
        command = ["rclone", "--config", str(self._config_file), *arguments]
        return pg_tools.run(command, os.environ, self._timeout)

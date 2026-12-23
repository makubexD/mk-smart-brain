"""Apply the numbered SQL files, each one in its own transaction."""

import hashlib
import re
from pathlib import Path

MIGRATIONS = Path(__file__).parent.parent / "migrations"

_FILE_NAME = re.compile(r"(\d{4})_(\w+)\.sql")


class MigrationError(Exception):
    pass


def _read(directory):
    """Return (version, name, sql, sha256) per file, checking that the numbers are 1, 2, 3, ..."""
    files = []
    for path in sorted(directory.glob("*.sql")):
        match = _FILE_NAME.fullmatch(path.name)
        if not match:
            raise MigrationError(f"{path.name}: the name must be NNNN_name.sql")
        content = path.read_bytes()
        files.append((int(match[1]), match[2], content.decode(), hashlib.sha256(content).hexdigest()))
    for expected, (version, name, _, _) in enumerate(files, start=1):
        if version != expected:
            raise MigrationError(f"expected migration {expected:04}, found {version:04}_{name}.sql")
    return files


def migrate(owner_conn, directory, at):
    """Apply the files not applied yet and return their numbers. `directory` None means the package's own."""
    if not owner_conn.autocommit:
        raise MigrationError("the connection must be in autocommit mode")
    files = _read(Path(directory or MIGRATIONS))
    owner_conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migration (
            version integer PRIMARY KEY,
            name text NOT NULL,
            sha256 text NOT NULL,
            applied_at timestamptz NOT NULL
        )
        """
    )
    applied = {
        version: (name, digest)
        for version, name, digest in owner_conn.execute("SELECT version, name, sha256 FROM schema_migration")
    }
    on_disk = {version: (name, digest) for version, name, _, digest in files}
    for version, recorded in sorted(applied.items()):
        if on_disk.get(version) != recorded:
            raise MigrationError(f"applied migration {version:04}_{recorded[0]}.sql was changed or removed")

    done = []
    for version, name, sql, digest in files:
        if version in applied:
            continue
        with owner_conn.transaction():
            owner_conn.execute(sql)
            owner_conn.execute(
                "INSERT INTO schema_migration (version, name, sha256, applied_at) VALUES (%s, %s, %s, %s)",
                [version, name, digest, at],
            )
        done.append(version)
    return done

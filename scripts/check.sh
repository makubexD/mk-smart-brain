#!/usr/bin/env bash
# The checks that need no database: format, lint, unused code. Stops at the first failure.
set -euo pipefail

cd "$(dirname "$0")/.."
uv run --locked ruff format --check
uv run --locked ruff check
uv run --locked vulture

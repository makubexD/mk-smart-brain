# Plan: tooling (ruff and a few checks)

Asked by the owner on 2026-12-25: install `ruff` and copy what is useful from the visa scheduler app.
Branch: `feat/tooling`. Do it before phase 9c, so that 9c is written under the checks.

## What was measured (2026-12-26, read-only runs)

| Tool, as the visa app sets it | On this repo |
|---|---|
| `ruff check`, its rules, 120 columns | 2476 findings; 2192 are `F811` from imported pytest fixtures, about 57 are in `src` |
| `ruff format`, 120 columns | 80 of 220 files change, about 800 lines |
| `ruff` security rules (`S`), `src` | 25: 22 `S608` (SQL built from text), 2 `S105`, 1 `S603`; `bandit` has nothing High |
| `pyright`, standard, `src` | 389 errors, mostly values that may be `None` |
| `vulture` | about 60 at 60% confidence (functions waiting for the API); none at 80% |
| `pip-audit` | no known vulnerabilities |

## Decisions

**Owner: change any of them here before `/next`.**

| Choice | Value |
|---|---|
| `ruff` | yes: lint and format, the visa app's rules plus `S` (security) |
| `spikes/` and Markdown | left out of `ruff`: finished experiments with recorded results, and documents |
| Line length | 120, what the code already follows (the visa app uses 200) |
| `N818` (exception names must end in `Error`) | ignored: `NotFound`, `AlreadyRunning` read well |
| Tests | `F811`, `ARG` and `S` ignored there |
| `bandit` | no: `ruff`'s `S` rules cover it |
| `vulture`, at 80% confidence | yes |
| `pip-audit` (instead of `safety`, which wants an account) | yes, weekly and when `uv.lock` changes, so a new advisory does not block other work |
| `pytest-timeout` | yes: 300 seconds a test, so a hung process test fails |
| `pytest-cov` | yes, to look at; no minimum |
| `pyright` | not now: 389 errors need their own plan |
| `import-linter`, `radon`, complexity rules | no: the package has no layers to guard |
| The visa app's `tools/` folder (formatters, tracers, analyzers) | no: a lot of code to maintain for what `ruff` does |
| A git pre-commit hook | no: CI and `scripts/check.sh` |

## Rules for every step

- Claude only: nothing goes to `mk-exec`. Commit trailer: `Route: inline:worker unavailable`.
- No behavior change. A lint fix that would change behavior is reported, not made.
- A `# noqa` names its rule and says why on the same line.
- Tests run as `bash scripts/pg.sh uv run pytest -q <paths>`.

## Step 1: add `ruff` and format the tree `[inline: worker unavailable]`

Files: `pyproject.toml`, `uv.lock`, every `.py` file the formatter changes.

- `uv add --dev ruff`. `[tool.ruff]`: `line-length = 120`, `target-version = "py314"`,
  `src = ["src", "tests"]` (else test helpers sort as third-party), `extend-exclude = ["spikes", "*.md"]`;
  `[tool.ruff.format]`:
  `quote-style = "double"`.
- `uv run ruff format`. This commit holds the formatting and the configuration only. The `# fmt: skip` markers stay.

Test: `uv run ruff format --check`; `bash scripts/pg.sh uv run pytest -q`, the whole suite, since every file may move.

## Step 2: keep `git blame` useful `[inline: worker unavailable]`

Files: `.git-blame-ignore-revs` (new), `README.md`.

- The file names step 1's commit. The README gives `git config blame.ignoreRevsFile .git-blame-ignore-revs`.
- The pull request is merged with a merge commit, so the hash stays.

Test: `git blame --ignore-revs-file .git-blame-ignore-revs src/brain/bot.py` runs.

## Step 3: turn the lint rules on and fix what they find `[inline: worker unavailable]`

Files: `pyproject.toml`, the files `ruff check` names.

- `select`: `E`, `W`, `F`, `I`, `N`, `UP`, `B`, `C4`, `PIE`, `SIM`, `ARG`, `PTH`, `RET`; `ignore`: `ARG001`,
  `ARG002`, `RET504`, `N818`. `tests/**`: `F811`, `ARG`.
- **Before any `--fix`:** `src/brain/replies.py` imports `messages` on a shared line marked `# noqa: F401`; the sort
  splits it and `F401` then deletes `messages`, which declares `line_max_chars`. Move it to its own line first:
  `from brain import messages  # noqa: F401  declares line_max_chars`. After the fix, check it is still there.
- `ruff check --fix` (safe fixes only), then the rest by hand: long lines, nested `with`, `zip()` without `strict=`,
  calls in default arguments, unused imports.
- `zip()`: `strict=True` only where the lengths are equal by construction, else `strict=False`.
- `SIM115` on `NamedTemporaryFile` in `src/brain/run_state.py` gets `# noqa: SIM115`, closed by the `with` below; moving
  the rename inside that block would rename an open file.
- Then `uv run ruff format`, since sorted imports and hand fixes move lines. A `# fmt: skip` block that the import
  rule rewrites may lose its layout.

Test: `uv run ruff check`; `uv run ruff format --check`; the whole suite.

## Step 4: the security rules `[inline: worker unavailable]`

Files: `pyproject.toml`, `src/brain/**` where `ruff` names a line.

- Add `S` to `select`, ignored in `tests/**`.
- Each `S608` line is read: where every inserted part is a name written in the code, it gets `# noqa: S608` with that
  reason. One that takes anything from outside is a bug: stop and report it.
- `S105` (two, on `_TOKEN_VARIABLE`, the name of an environment variable) and `S603` (`pg_tools.run`, an argument list
  the code builds, no shell) get `# noqa` with that reason. Nothing in `S` is ignored for the whole project.

Test: `uv run ruff check`; `uv run ruff format --check`; the tests of the touched modules.

## Step 5: the small checks and CI `[inline: worker unavailable]`

Files: `pyproject.toml`, `uv.lock`, `scripts/check.sh` (new), `.github/workflows/test.yml`,
`.github/workflows/audit.yml` (new), `README.md`, `.gitignore`.

- `uv add --dev vulture pytest-cov pytest-timeout pip-audit`. `[tool.vulture]`: `paths = ["src"]`,
  `min_confidence = 80`. `[tool.pytest.ini_options]`: `timeout = 300`. `.gitignore`: `.ruff_cache/`, `.coverage`.
- `scripts/check.sh`: `ruff format --check`, `ruff check`, `vulture`, each through `uv run --locked`; it stops at the
  first failure.
- `test.yml`: a `lint` job that runs `scripts/check.sh`, with the same pinned actions and `contents: read`.
- `audit.yml`: weekly, and on pull requests that change `uv.lock`: `uv export --no-hashes --all-groups
  --no-emit-project` into a file, then `pip-audit --disable-pip --no-deps -r` on it (run 2026-12-26).
- The README says how to run `scripts/check.sh`, the coverage report (`--cov=brain --cov-report=term-missing`) and the
  audit.

Test: `bash scripts/check.sh`; `bash scripts/pg.sh uv run pytest -q tests/test_run_state_processes.py`; the pull
request's run shows the new jobs.

## At the finish

Workflow files change, so the review is full. `pr-ready` has refused a workflow change before: then ask the owner in
chat whether to merge. Run the full suite with `--durations=10`, to see how close any test comes to 300 seconds.

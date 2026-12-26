"""The words the bot says, in Spanish, in text/es.toml. Modules declare each key and its placeholders."""

import importlib
import string
import tomllib
from pathlib import Path

ES = Path(__file__).parent / "text" / "es.toml"

# The modules that declare texts. A module with text adds its name, so that `check` sees it.
MODULES = [
    "brain.backup_text",
    "brain.contact_links",
    "brain.layout",
    "brain.prompts",
    "brain.replies",
    "brain.screen_text",
    "brain.settings_text",
    "brain.trip_text",
    "brain.view_edit_text",
    "brain.view_money_text",
    "brain.week_text",
]


def import_modules():
    for name in MODULES:
        importlib.import_module(name)


def _read(path, table=None, prefix=""):
    """The file as {key: text}; a TOML table `[a]` gives the keys `a.b`."""
    if table is None:
        table = tomllib.loads(path.read_text(encoding="utf-8"))
    entries = {}
    for name, value in table.items():
        if isinstance(value, dict):
            entries.update(_read(path, value, f"{prefix}{name}."))
        else:
            entries[prefix + name] = value
    return entries


def _placeholders(text):
    return {field for _, field, _, _ in string.Formatter().parse(text) if field is not None}


def check(declared, path):
    """What is wrong between the declared keys and the file, one line each."""
    written = _read(path)
    problems = [f"{key}: missing" for key in declared.keys() - written.keys()]
    problems += [f"{key}: not declared" for key in written.keys() - declared.keys()]
    for key in declared.keys() & written.keys():
        try:
            found = _placeholders(written[key])
        except TypeError, ValueError:
            problems.append(f"{key}: not a valid text")
            continue
        if found != declared[key]:
            problems.append(f"{key}: placeholders differ")
    return sorted(problems)


class Texts:
    def __init__(self, path=ES):
        self.declared = {}
        self._path = path

    def declare(self, key, *placeholders):
        if key in self.declared:
            raise ValueError(f"{key} is already declared")
        self.declared[key] = set(placeholders)

    def render(self, key, **values):
        # Read every time, so an edited text applies at once.
        if key not in self.declared:
            raise ValueError(f"{key} is not declared")
        if values.keys() != self.declared[key]:
            raise ValueError(f"{key} takes {sorted(self.declared[key])}")
        return _read(self._path)[key].format(**values)


# Modules declare into this one; tests make their own.
texts = Texts()

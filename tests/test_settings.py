import logging
from contextlib import nullcontext
from datetime import time

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from brain.db.session import as_user, connect
from brain.settings import Registry, Setting
from conftest import PASSWORDS, USER_A, USER_B
from seed import AT

SETTINGS = [
    Setting("t.flag", "bool", False, "t"),
    Setting("t.count", "int", 3, "t"),
    Setting("t.word", "str", "hola", "t"),
    Setting("t.hour", "time", time(7, 0), "t"),
    Setting("t.even", "int", 2, "t", validate=lambda value: value % 2 == 0),
]


@pytest.fixture
def registry():
    registry = Registry()
    for setting in SETTINGS:
        registry.declare(setting)
    return registry


@pytest.fixture
def app(seeded_database):
    with connect(make_conninfo(seeded_database, user="app", password=PASSWORDS["app"])) as conn:
        yield conn


def test_no_row_gives_the_default(registry, app):
    assert [registry.get(app, USER_A, setting.key) for setting in SETTINGS] == [False, 3, "hola", time(7, 0), 2]


@pytest.mark.parametrize("key, value", [("t.flag", True), ("t.count", 9), ("t.word", "chau"), ("t.hour", time(21, 5))])
def test_a_set_value_is_read_back(registry, app, key, value):
    registry.set_value(app, USER_A, key, value, AT)
    registry.set_value(app, USER_A, key, value, AT)

    assert registry.get(app, USER_A, key) == value


def test_a_time_is_stored_as_hours_and_minutes(registry, app):
    registry.set_value(app, USER_A, "t.hour", time(9, 5), AT)

    with as_user(app, USER_A):
        assert app.execute("SELECT value FROM user_setting WHERE key = 't.hour'").fetchone()[0] == "09:05"


@pytest.mark.parametrize(
    "key, value",
    [
        ("t.flag", 1),
        ("t.count", True),
        ("t.count", "3"),
        ("t.word", 3),
        ("t.hour", "07:00"),
        ("t.hour", time(7, 0, 30)),
    ],
)
def test_a_wrong_type_is_refused(registry, app, key, value):
    with pytest.raises(ValueError, match=key):
        registry.set_value(app, USER_A, key, value, AT)


def test_a_value_the_setting_refuses_is_not_stored(registry, app):
    with pytest.raises(ValueError, match="t.even"):
        registry.set_value(app, USER_A, "t.even", 3, AT)

    assert registry.get(app, USER_A, "t.even") == 2


def test_an_unknown_key_raises(registry, app):
    for call in (
        lambda: registry.get(app, USER_A, "t.none"),
        lambda: registry.set_value(app, USER_A, "t.none", 1, AT),
        lambda: registry.reset(app, USER_A, "t.none", AT),
        lambda: registry.on_change("t.none", print),
    ):
        with pytest.raises(KeyError):
            call()


def test_reset_returns_the_default(registry, app):
    registry.set_value(app, USER_A, "t.count", 9, AT)
    registry.reset(app, USER_A, "t.count", AT)

    assert registry.get(app, USER_A, "t.count") == 3


def test_a_second_declaration_of_a_key_raises(registry):
    with pytest.raises(ValueError, match="t.flag"):
        registry.declare(Setting("t.flag", "bool", True, "other"))


@pytest.mark.parametrize(
    "setting", [Setting("t.bad", "float", 1.0, "t"), Setting("t.bad", "int", "1", "t")], ids=["kind", "default"]
)
def test_a_wrong_declaration_raises(registry, setting):
    with pytest.raises(ValueError, match="t.bad"):
        registry.declare(setting)


def test_a_subscriber_hears_set_and_reset_inside_the_transaction(registry, app):
    heard = []
    registry.on_change(
        "t.count", lambda conn, user_id, at: heard.append((registry.value(conn, user_id, "t.count"), at))
    )

    registry.set_value(app, USER_A, "t.count", 9, AT)
    registry.reset(app, USER_A, "t.count", AT)

    assert heard == [(9, AT), (3, AT)]


def test_a_failing_subscriber_undoes_the_change(registry, app):
    def fail(conn, user_id, at):
        raise RuntimeError

    registry.set_value(app, USER_A, "t.count", 9, AT)
    registry.on_change("t.count", fail)

    for change in (
        lambda: registry.set_value(app, USER_A, "t.count", 11, AT),
        lambda: registry.reset(app, USER_A, "t.count", AT),
    ):
        with pytest.raises(RuntimeError):
            change()

    assert registry.get(app, USER_A, "t.count") == 9


@pytest.mark.parametrize("role", ["app", "ticker"])
def test_another_user_does_not_get_the_value(registry, app, seeded_database, role):
    registry.set_value(app, USER_A, "t.count", 9, AT)

    with connect(make_conninfo(seeded_database, user=role, password=PASSWORDS[role])) as conn:
        assert registry.get(conn, USER_B, "t.count") == 3
        assert registry.get(conn, USER_A, "t.count") == 9


@pytest.mark.parametrize("key, stored", [("t.count", '"many"'), ("t.hour", '"25:00"'), ("t.even", "3")])
def test_a_stale_stored_value_gives_the_default(registry, app, seeded_database, caplog, key, stored):
    with psycopg.connect(seeded_database) as admin:
        admin.execute("INSERT INTO user_setting (user_id, key, value) VALUES (%s, %s, %s)", [USER_A, key, stored])
    caplog.set_level(logging.WARNING)

    assert registry.get(app, USER_A, key) == next(s.default for s in SETTINGS if s.key == key)
    assert key in caplog.text


@pytest.mark.parametrize("block", ["none", "another user"])
def test_value_outside_the_users_block_is_refused(registry, app, block):
    context = as_user(app, USER_B) if block == "another user" else nullcontext()
    with context, pytest.raises(RuntimeError, match="as_user"):
        registry.value(app, USER_A, "t.count")


def test_the_declared_settings_are_listed(registry):
    assert registry.settings() == SETTINGS


def test_two_changes_in_one_transaction_both_apply(registry, app):
    registry.set_value(app, USER_A, "t.word", "chau", AT)

    with as_user(app, USER_A):
        registry.set_value_in(app, USER_A, "t.count", 9, AT)
        registry.reset_in(app, USER_A, "t.word", AT)

    assert registry.get(app, USER_A, "t.count") == 9
    assert registry.get(app, USER_A, "t.word") == "hola"


def test_an_exception_after_the_changes_undoes_both(registry, app):
    registry.set_value(app, USER_A, "t.word", "chau", AT)

    with pytest.raises(RuntimeError), as_user(app, USER_A):
        registry.set_value_in(app, USER_A, "t.count", 9, AT)
        registry.reset_in(app, USER_A, "t.word", AT)
        raise RuntimeError

    assert registry.get(app, USER_A, "t.count") == 3
    assert registry.get(app, USER_A, "t.word") == "chau"


@pytest.mark.parametrize("current", [None, USER_B], ids=["no transaction", "another user"])
def test_a_change_without_the_users_transaction_raises(registry, app, current):
    registry.set_value(app, USER_A, "t.count", 9, AT)

    for change in (
        lambda: registry.set_value_in(app, USER_A, "t.count", 11, AT),
        lambda: registry.reset_in(app, USER_A, "t.count", AT),
    ):
        with pytest.raises(RuntimeError, match="as_user"):
            with as_user(app, current) if current else nullcontext():
                change()

    assert registry.get(app, USER_A, "t.count") == 9
    assert registry.get(app, USER_B, "t.count") == 3

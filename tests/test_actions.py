"""The refusals, the locks and the version of a change to an item (spec-api.md section 2)."""

import uuid
from datetime import timedelta

import psycopg
import pytest

from brain import actions, follow_up, items, states
from brain.db.session import as_user
from brain.errors import NotFound, NotOpen, Stale
from seed import seed
from test_messages import (  # noqa: F401  `admin` and the like are fixtures
    NOW,
    admin,
    conn,
    create,
    queue,
    user,
)  # fmt: skip


def title_of(admin, item_id):
    return admin.execute("SELECT title FROM item WHERE id = %s", [item_id]).fetchone()[0]


def version_of(admin, item_id):
    return admin.execute("SELECT updated_at FROM item WHERE id = %s", [item_id]).fetchone()[0]


def marked(admin, item_id):
    query = "SELECT count(*) FROM outbox WHERE item_id = %s AND stale_at IS NOT NULL"
    return admin.execute(query, [item_id]).fetchone()[0]


@pytest.fixture
def sent_item(conn, user, queue):
    item_id = create(conn, user)
    queue.send(queue.row(item_id))
    return item_id


def close(conn, user, item_id, how):
    if how == "done":
        states.done(conn, user, item_id, "key", NOW)
    else:
        states.drop(conn, user, item_id, NOW)


def test_an_open_item_passes(conn, user):
    item_id = create(conn, user)

    with as_user(conn, user):
        states.require_open(conn, user, item_id)


@pytest.mark.parametrize("how", ["done", "dropped"])
def test_a_closed_item_is_not_open(conn, user, how):
    item_id = create(conn, user)
    close(conn, user, item_id, how)

    with as_user(conn, user), pytest.raises(NotOpen) as refused:
        states.require_open(conn, user, item_id)

    assert refused.value.state == how


def test_another_users_item_is_not_found(admin, conn, user):
    other = uuid.uuid4()
    seed(admin, other)
    item_id = admin.execute("SELECT id FROM item WHERE user_id = %s LIMIT 1", [other]).fetchone()[0]

    with as_user(conn, user):
        with pytest.raises(NotFound):
            states.state_of(conn, user, item_id)
        with pytest.raises(NotFound):
            actions.lock_for_change(conn, user, item_id)


def test_the_current_version_passes(conn, admin, user, sent_item):
    version = version_of(admin, sent_item)

    with as_user(conn, user), actions.changing_item(conn, user, NOW, sent_item, version=version):
        items.edit_in(conn, user, sent_item, NOW, title="Otro")

    assert title_of(admin, sent_item) == "Otro"
    assert marked(admin, sent_item) == 1


def test_an_older_version_is_stale_and_writes_nothing(conn, admin, user, sent_item):
    version = version_of(admin, sent_item) - timedelta(seconds=1)

    with (
        pytest.raises(Stale),
        as_user(conn, user),
        actions.changing_item(conn, user, NOW, sent_item, version=version),
    ):
        pytest.fail("the body ran")

    assert title_of(admin, sent_item) == "Foco"
    assert marked(admin, sent_item) == 0


def test_an_error_in_the_body_writes_nothing(conn, admin, user, sent_item):
    with as_user(conn, user), pytest.raises(RuntimeError), actions.changing_item(conn, user, NOW, sent_item):
        items.edit_in(conn, user, sent_item, NOW, title="Otro")
        raise RuntimeError

    assert title_of(admin, sent_item) == "Foco"
    assert marked(admin, sent_item) == 0


def test_the_items_that_wait_are_locked_too(conn, admin, user):
    awaited = create(conn, user)
    waiting = create(conn, user, "Otro")
    follow_up.set_wait(conn, user, waiting, NOW, awaited)
    query = "SELECT 1 FROM item WHERE id = %s FOR UPDATE NOWAIT"

    with as_user(conn, user):
        actions.lock_for_change(conn, user, awaited, waits=True)

        with pytest.raises(psycopg.errors.LockNotAvailable):
            admin.execute(query, [waiting])

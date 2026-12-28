"""spec-api.md section 9, the writing half: R3-R8 and R14 over every write."""

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal

import pytest
from psycopg import sql

import private_data
from api_client import request
from brain import availability, calendar_store, callbacks, capture, follow_up, item_taps, items, ledger, lists, settings
from brain.api import shapes
from brain.channel import Sent
from brain.db.session import as_user
from seed import SEEDS
from test_api_done import (  # noqa: F401  fixtures
    TODAY,
    app,
    assert_answer,
    clock,
    completions,
    create,
    headers,
    refused,
)
from test_api_drop import marked
from test_api_lists import make_key  # noqa: F401  fixture
from test_api_reschedule import LATER, repeating, taking_turns
from test_delivery_edits import edit
from test_delivery_send import channel  # noqa: F401  fixture
from test_messages import LATER as REMINDED_AT
from test_messages import NOW, admin, conn, no_holidays, queue, user  # noqa: F401  fixtures

MISSING = {"error": "not_found"}
OTHER_INSTANT = "2000-01-01T00:00:00+00:00"


@dataclass(frozen=True)
class Call:
    """One request that succeeds."""

    path: str
    body: dict = field(default_factory=dict)
    changed: dict = field(default_factory=dict)  # makes it another body
    other_path: str | None = None  # makes it another request, where there is no body to change


def version(admin, item_id):
    return shapes.version(admin.execute("SELECT updated_at FROM item WHERE id = %s", [item_id]).fetchone()[0])


def on_item(admin, action, item_id, **body):
    body |= {"version": version(admin, item_id)}
    return Call(f"/v1/items/{item_id}/{action}", body, {"version": OTHER_INSTANT})


def done(conn, admin, user):
    return on_item(admin, "done", create(conn, user))


def drop(conn, admin, user):
    return on_item(admin, "drop", create(conn, user))


def undo_done(conn, admin, user):
    item_id = create(conn, user)
    completion_id = ledger.done(conn, user, item_id, "bot", NOW).completion_id
    return on_item(admin, "undo-done", item_id, completion_id=str(completion_id))


def undo_drop(conn, admin, user):
    item_id = create(conn, user)
    ledger.drop(conn, user, item_id, "bot", NOW)
    return on_item(admin, "undo-drop", item_id)


def snooze(conn, admin, user):
    return on_item(admin, "snooze", create(conn, user), choice="tomorrow")


def undo_snooze(conn, admin, user):
    item_id = create(conn, user)
    follow_up.snooze(conn, user, item_id, NOW, "tomorrow", 0)
    return on_item(admin, "undo-snooze", item_id)


def keep(conn, admin, user):
    return on_item(admin, "keep", create(conn, user))


def reschedule(conn, admin, user):
    return on_item(admin, "reschedule", create(conn, user, due=TODAY), day=LATER.isoformat())


def skip_once(conn, admin, user):
    return on_item(admin, "skip-once", repeating(conn, user))


def swap_turn(conn, admin, user):
    return on_item(admin, "swap-turn", taking_turns(conn, user))


def change_item(conn, admin, user):
    item_id = create(conn, user)
    return Call(f"/v1/items/{item_id}", {"title": "Uno", "version": version(admin, item_id)}, {"title": "Dos"})


def on_dates(admin, item_id, **body):
    body |= {"role": "due", "version": version(admin, item_id)}
    return Call(f"/v1/items/{item_id}/dates", body, {"version": OTHER_INSTANT})


def set_date(conn, admin, user):
    return on_dates(admin, create(conn, user), day=LATER.isoformat())


def remove_date(conn, admin, user):
    return on_dates(admin, create(conn, user, due=TODAY))


def on_people(admin, item_id, person_id):
    body = {"person_id": str(person_id), "role": "with", "version": version(admin, item_id)}
    return Call(f"/v1/items/{item_id}/people", body, {"version": OTHER_INSTANT})


def add_person(conn, admin, user):
    return on_people(admin, create(conn, user), lists.add(conn, user, "person", "Eva"))


def remove_person(conn, admin, user):
    ana = lists.add(conn, user, "person", "Eva")
    return on_people(admin, create(conn, user, people=[(ana, "with")]), ana)


def on_links(admin, item_id, other_id):
    body = {"item_id": str(other_id), "version": version(admin, item_id)}
    return Call(f"/v1/items/{item_id}/links", body, {"version": OTHER_INSTANT})


def add_link(conn, admin, user):
    return on_links(admin, create(conn, user), create(conn, user))


def remove_link(conn, admin, user):
    item_id, other_id = create(conn, user), create(conn, user)
    items.link(conn, user, item_id, NOW, other_id)
    return on_links(admin, item_id, other_id)


def set_wait(conn, admin, user):
    item_id, awaited = create(conn, user), create(conn, user)
    body = {"item_id": str(awaited), "version": version(admin, item_id)}
    return Call(f"/v1/items/{item_id}/waits-for", body, {"version": OTHER_INSTANT})


def on_setting(admin, setting, item_id, **body):
    body |= {"version": version(admin, item_id)}
    return Call(f"/v1/items/{item_id}/{setting}", body, {"version": OTHER_INSTANT})


def set_pace(conn, admin, user):
    return on_setting(admin, "pace", create(conn, user), every=3, unit="day")


def set_repeat(conn, admin, user):
    return on_setting(admin, "repeat", create(conn, user, due=TODAY), every=1, unit="week", **{"from": "date"})


def set_on_ignore(conn, admin, user):
    return on_setting(admin, "on-ignore", create(conn, user), on_ignore="never")


def set_turns(conn, admin, user):
    ana = lists.add(conn, user, "person", "Eva")
    return on_setting(admin, "turns", create(conn, user, people=[(ana, "with")]), days=7)


def set_moment(conn, admin, user):
    return on_setting(admin, "moment", create(conn, user), moment="free")


def set_needs_home(conn, admin, user):
    return on_setting(admin, "needs-home", create(conn, user), needs_home=True)


def put_money(conn, admin, user):
    return on_setting(admin, "money", create(conn, user), direction="owed")


def remove_money(conn, admin, user):
    item_id = create(conn, user)
    ledger.set_money(conn, user, item_id, NOW, "owe", "PEN")
    return on_setting(admin, "money", item_id)


def add_entry(conn, admin, user):
    item_id = create(conn, user)
    ledger.set_money(conn, user, item_id, NOW, "owe", "PEN")
    body = {"type": "principal", "amount": "5", "version": version(admin, item_id)}
    return Call(f"/v1/items/{item_id}/entries", body, {"version": OTHER_INSTANT})


def reverse_entry(conn, admin, user):
    item_id = create(conn, user)
    ledger.set_money(conn, user, item_id, NOW, "owe", "PEN")
    entry_id = ledger.record(conn, user, item_id, NOW, "principal", Decimal(5), "bot:lent").entry_id
    body = {"version": version(admin, item_id)}
    return Call(f"/v1/entries/{entry_id}/reverse", body, {"version": OTHER_INSTANT})


def keep_held(conn, admin, user):
    return Call("/v1/money/held", {"person": "Ana"}, {"person": "Beto"})


def add_name(path):
    def call(conn, admin, user):
        return Call(path, {"name": "Casa"}, {"name": "Obra"})

    return call


def on_entry(path, kind, suffix=""):
    def call(conn, admin, user):
        first, second = (lists.add(conn, user, kind, name) for name in ("Uno", "Dos"))
        return Call(f"{path}/{first}{suffix}", other_path=f"{path}/{second}{suffix}")

    return call


def create_item(conn, admin, user):
    return Call("/v1/items", {"title": "comprar arena"}, {"title": "comprar pan"})


def capture_text(conn, admin, user):
    return Call("/v1/capture", {"text": "comprar arena"}, {"text": "comprar pan"})


def change_part(conn, admin, user):
    made = capture.capture(conn, user, NOW, "comprar arena urgente", "telegram", 1)
    [part] = [each for each in made.parts if each.kind == "urgent"]
    return Call(f"/v1/capture/parts/{part.id}", {"action": "remove"}, {"action": "confirm"})


def set_setting(conn, admin, user):
    return Call("/v1/settings/snooze_limit", {"value": 5}, {"value": 6})


def reset_setting(conn, admin, user):
    # A stored value, so that the first request has a change to remove.
    with as_user(conn, user):
        settings.registry.set_value_in(conn, user, "snooze_limit", 5, NOW)
    return Call("/v1/settings/snooze_limit", other_path="/v1/settings/due_lead_days")


def set_timezone(conn, admin, user):
    return Call("/v1/timezone", {"name": "Europe/Madrid"}, {"name": "America/Bogota"})


def replace_week(conn, admin, user):
    with as_user(conn, user):
        version = availability.week_version(calendar_store.blocks_of(conn, user))
    block = {"weekdays": [6], "starts": "10:00", "ends": "11:00"}
    return Call("/v1/week/work", {"version": version, "blocks": [block]}, {"blocks": []})


def add_day(conn, admin, user):
    body = {"kind": "off", "first_day": TODAY.isoformat()}
    return Call("/v1/days-off", body, {"kind": "work"})


def coming_day(conn, user, days_ahead=0):
    with as_user(conn, user):
        return availability.add_day_in(conn, user, NOW, "off", TODAY + timedelta(days=days_ahead)).id


def remove_day(conn, admin, user):
    first, second = coming_day(conn, user), coming_day(conn, user, 1)
    return Call(f"/v1/days-off/{first}", other_path=f"/v1/days-off/{second}")


def add_trip(conn, admin, user):
    day = TODAY.isoformat()
    body = {"first_day": day, "last_day": day}
    return Call("/v1/trips", body, {"last_day": (TODAY + timedelta(days=1)).isoformat()})


def coming_trip(conn, user, days_ahead=0):
    with as_user(conn, user):
        day = TODAY + timedelta(days=days_ahead)
        return availability.add_trip_in(conn, user, NOW, day, day).id


def move_trip(conn, admin, user):
    day = (TODAY + timedelta(days=5)).isoformat()
    body = {"first_day": day, "last_day": day}
    return Call(f"/v1/trips/{coming_trip(conn, user)}", body, {"last_day": (TODAY + timedelta(days=6)).isoformat()})


def remove_trip(conn, admin, user):
    first, second = coming_trip(conn, user), coming_trip(conn, user, 1)
    return Call(f"/v1/trips/{first}", other_path=f"/v1/trips/{second}")


ROUTES: dict[tuple[str, str], Callable[..., Call]] = {
    ("POST", "/v1/items/{item_id}/done"): done,
    ("POST", "/v1/items/{item_id}/drop"): drop,
    ("POST", "/v1/items/{item_id}/undo-done"): undo_done,
    ("POST", "/v1/items/{item_id}/undo-drop"): undo_drop,
    ("POST", "/v1/items/{item_id}/snooze"): snooze,
    ("POST", "/v1/items/{item_id}/undo-snooze"): undo_snooze,
    ("POST", "/v1/items/{item_id}/keep"): keep,
    ("POST", "/v1/items/{item_id}/reschedule"): reschedule,
    ("POST", "/v1/items/{item_id}/skip-once"): skip_once,
    ("POST", "/v1/items/{item_id}/swap-turn"): swap_turn,
    ("POST", "/v1/items"): create_item,
    ("PATCH", "/v1/items/{item_id}"): change_item,
    ("PUT", "/v1/items/{item_id}/moment"): set_moment,
    ("PUT", "/v1/items/{item_id}/needs-home"): set_needs_home,
    ("PUT", "/v1/items/{item_id}/pace"): set_pace,
    ("PUT", "/v1/items/{item_id}/repeat"): set_repeat,
    ("PUT", "/v1/items/{item_id}/on-ignore"): set_on_ignore,
    ("PUT", "/v1/items/{item_id}/turns"): set_turns,
    ("PUT", "/v1/items/{item_id}/waits-for"): set_wait,
    ("PUT", "/v1/items/{item_id}/links"): add_link,
    ("DELETE", "/v1/items/{item_id}/links"): remove_link,
    ("PUT", "/v1/items/{item_id}/people"): add_person,
    ("DELETE", "/v1/items/{item_id}/people"): remove_person,
    ("PUT", "/v1/items/{item_id}/dates"): set_date,
    ("DELETE", "/v1/items/{item_id}/dates"): remove_date,
    ("PUT", "/v1/items/{item_id}/money"): put_money,
    ("DELETE", "/v1/items/{item_id}/money"): remove_money,
    ("POST", "/v1/items/{item_id}/entries"): add_entry,
    ("POST", "/v1/entries/{entry_id}/reverse"): reverse_entry,
    ("POST", "/v1/money/held"): keep_held,
    ("POST", "/v1/categories"): add_name("/v1/categories"),
    ("POST", "/v1/projects"): add_name("/v1/projects"),
    ("POST", "/v1/people"): add_name("/v1/people"),
    ("DELETE", "/v1/categories/{entry_id}"): on_entry("/v1/categories", "category"),
    ("DELETE", "/v1/projects/{entry_id}"): on_entry("/v1/projects", "project"),
    ("DELETE", "/v1/people/{entry_id}"): on_entry("/v1/people", "person"),
    ("POST", "/v1/projects/{entry_id}/restore"): on_entry("/v1/projects", "project", "/restore"),
    ("POST", "/v1/people/{entry_id}/restore"): on_entry("/v1/people", "person", "/restore"),
    ("POST", "/v1/capture"): capture_text,
    ("POST", "/v1/capture/parts/{part_id}"): change_part,
    ("PUT", "/v1/settings/{key}"): set_setting,
    ("DELETE", "/v1/settings/{key}"): reset_setting,
    ("PUT", "/v1/timezone"): set_timezone,
    ("PUT", "/v1/week/{kind}"): replace_week,
    ("POST", "/v1/days-off"): add_day,
    ("DELETE", "/v1/days-off/{day_id}"): remove_day,
    ("POST", "/v1/trips"): add_trip,
    ("PATCH", "/v1/trips/{trip_id}"): move_trip,
    ("DELETE", "/v1/trips/{trip_id}"): remove_trip,
}
ITEM_ROUTES = [route for route in ROUTES if route[1].startswith("/v1/items/{item_id}")]
UNDO_DONE = ("POST", "/v1/items/{item_id}/undo-done")
_METHODS = ("post", "put", "patch", "delete")


@pytest.fixture
def post(app, headers):
    def post(path, body, key: str | None = "one", method: str = "POST"):
        sent = headers() | {"content-type": "application/json"}
        if key is not None:
            sent["idempotency-key"] = key
        return request(app, method, path, content=json.dumps(body), headers=sent)

    return post


def stored(admin, user):
    """Every row of the user, but the keys."""
    query = (
        "SELECT table_schema, table_name FROM information_schema.columns"
        " WHERE column_name = 'user_id' AND table_name <> 'api_key' ORDER BY 1, 2"
    )
    found = {}
    for schema, table in admin.execute(query).fetchall():
        rows = sql.SQL("SELECT t::text FROM {} AS t WHERE user_id = %s ORDER BY 1").format(
            sql.Identifier(schema, table)
        )
        found[table] = admin.execute(rows, [user]).fetchall()
    return found


def leaked(response, data, held):
    """What the answer holds of the private side of `private_data`."""
    private = [
        *map(str, (data.hidden.item, data.hidden.person, data.hidden.project, data.hidden.category, held)),
        "Cita médica",
        "Guardar para Rosa",
        "Salud",
        "Cuidado",
        # Its debt and the money kept for it.
        "30.0000",
        "20.0000",
    ]
    return [each for each in private if each in response.text]


def test_every_write_is_in_the_table(app):
    paths = app.openapi()["paths"].items()
    found = {
        (method.upper(), path)
        for path, methods in paths
        if path.startswith("/v1")
        for method in methods
        if method in _METHODS
    }
    assert found == set(ROUTES)


# R6 and R7


@pytest.mark.parametrize("route", ROUTES, ids=" ".join)
def test_a_write_needs_its_key_runs_once_and_keeps_to_one_body(conn, admin, user, post, route):
    call, method = ROUTES[route](conn, admin, user), route[0]

    assert_answer(post(call.path, call.body, key=None, method=method), 422, {"error": "invalid"})
    first = post(call.path, call.body, method=method)
    assert first.status_code == 200, first.json()
    after = stored(admin, user)
    assert_answer(post(call.path, call.body, method=method), 200, first.json())
    assert stored(admin, user) == after
    assert_answer(
        post(call.other_path or call.path, call.body | call.changed, method=method), 409, refused("key_reused")
    )


# R3 and R5


def body_of(route, completion_id, version, other_id, person_id):
    extra = {
        UNDO_DONE: {"completion_id": str(completion_id)},
        ("POST", "/v1/items/{item_id}/snooze"): {"choice": "tomorrow"},
        ("POST", "/v1/items/{item_id}/reschedule"): {"day": LATER.isoformat()},
        ("PATCH", "/v1/items/{item_id}"): {"title": "Otro"},
        ("PUT", "/v1/items/{item_id}/moment"): {"moment": "free"},
        ("PUT", "/v1/items/{item_id}/needs-home"): {"needs_home": True},
        ("PUT", "/v1/items/{item_id}/pace"): {"every": 3, "unit": "day"},
        ("PUT", "/v1/items/{item_id}/repeat"): {"every": None, "unit": None},
        ("PUT", "/v1/items/{item_id}/on-ignore"): {"on_ignore": None},
        ("PUT", "/v1/items/{item_id}/turns"): {"days": 7},
        ("PUT", "/v1/items/{item_id}/waits-for"): {"item_id": None},
        ("PUT", "/v1/items/{item_id}/links"): {"item_id": str(other_id)},
        ("DELETE", "/v1/items/{item_id}/links"): {"item_id": str(other_id)},
        ("PUT", "/v1/items/{item_id}/people"): {"person_id": str(person_id), "role": "with"},
        ("DELETE", "/v1/items/{item_id}/people"): {"person_id": str(person_id), "role": "with"},
        ("PUT", "/v1/items/{item_id}/dates"): {"role": "due", "day": LATER.isoformat()},
        ("DELETE", "/v1/items/{item_id}/dates"): {"role": "due"},
        ("PUT", "/v1/items/{item_id}/money"): {"direction": "owe"},
        ("POST", "/v1/items/{item_id}/entries"): {"type": "principal", "amount": "5"},
    }
    return {"version": version} | extra.get(route, {})


def on(route, item_id, completion_id, version, other_id, person_id):
    """The method, path and body of an item's route."""
    method, path = route
    return method, path.format(item_id=item_id), body_of(route, completion_id, version, other_id, person_id)


def completed(conn, user, item_id):
    return ledger.done(conn, user, item_id, f"bot:{item_id}", NOW, rest="paid", seen=1).completion_id


def assert_not_found(post, admin, user, attempts):
    before = stored(admin, user)
    assert before["item"]
    for number, (method, path, body) in enumerate(attempts):
        assert_answer(post(path, body, key=f"attempt-{number}", method=method), 404, MISSING)
    assert stored(admin, user) == before


def offered_part(conn, user, text, kind):
    made = capture.capture(conn, user, NOW, text, "telegram", 1)
    [part] = [each for each in made.parts if each.kind == kind]
    return part


@pytest.mark.parametrize("owner", ["private", "another"])
def test_a_write_on_what_the_key_cannot_see_is_not_found(conn, admin, user, post, owner):
    other = user
    if owner == "another":
        other = uuid.uuid4()
        SEEDS["app_user"](admin, other)
    theirs = private_data.make(conn, other, NOW)
    # Public but not the user's own, so only the owner hides it.
    side = theirs.hidden if owner == "private" else theirs.shown
    completion_id = completed(conn, other, side.item)
    part = offered_part(conn, other, "almorzar con Carla", "new_person")
    if owner == "private":
        admin.execute("UPDATE item SET is_private = true WHERE id = %s", [part.item_id])
    mine = create(conn, user)
    my_completion = ledger.done(conn, user, mine, "bot:mine", NOW).completion_id
    ana = lists.add(conn, user, "person", "Ana Luz")
    visible = create(conn, user)
    debt = create(conn, user, people=[(ana, "counterparty")])
    ledger.set_money(conn, user, debt, NOW, "owed", "PEN")
    payment = capture.capture(conn, user, NOW, "Ana Luz me pagó 5", "telegram", 2)
    [offer] = [each for each in payment.parts if each.kind == "payment"]

    # The other ids in these bodies are the user's own, so only the item in the path can be refused.
    attempts = [on(route, side.item, completion_id, version(admin, side.item), visible, ana) for route in ITEM_ROUTES]
    [entry_id, *_] = [row[0] for row in admin.execute("SELECT id FROM ledger_entry WHERE item_id = %s", [side.item])]
    attempts += [
        ("POST", f"/v1/entries/{entry_id}/reverse", {"version": version(admin, side.item)}),
        ("POST", "/v1/money/held", {"person_id": str(side.person)}),
        ("DELETE", f"/v1/categories/{side.category}", {}),
        ("DELETE", f"/v1/projects/{side.project}", {}),
        ("DELETE", f"/v1/people/{side.person}", {}),
        ("POST", f"/v1/projects/{side.project}/restore", {}),
        ("POST", f"/v1/people/{side.person}/restore", {}),
        on(UNDO_DONE, mine, completion_id, version(admin, mine), visible, ana),
        ("POST", f"/v1/capture/parts/{part.id}", {"action": "confirm"}),
        ("POST", f"/v1/capture/parts/{part.id}", {"action": "remove"}),
        ("POST", f"/v1/capture/parts/{offer.id}", {"action": "confirm", "choice": str(side.item)}),
    ]

    # Their ids in the body of a request on the user's own.
    open_id = create(conn, user)
    seen = {"version": version(admin, open_id)}
    mine_path = f"/v1/items/{open_id}"
    for name, entry_id in (("category_id", side.category), ("project_id", side.project)):
        attempts += [
            ("POST", "/v1/items", {"title": "Uno", name: str(entry_id)}),
            ("PATCH", mine_path, seen | {name: str(entry_id)}),
        ]
    attempts += [
        ("PUT", f"{mine_path}/links", seen | {"item_id": str(side.item)}),
        ("DELETE", f"{mine_path}/links", seen | {"item_id": str(side.item)}),
        ("PUT", f"{mine_path}/waits-for", seen | {"item_id": str(side.item)}),
        ("PUT", f"{mine_path}/people", seen | {"person_id": str(side.person), "role": "with"}),
        ("DELETE", f"{mine_path}/people", seen | {"person_id": str(side.person), "role": "with"}),
    ]

    # A day and a trip have no private side.
    if owner == "another":
        trip_path, today = f"/v1/trips/{coming_trip(conn, other)}", TODAY.isoformat()
        attempts += [
            ("DELETE", f"/v1/days-off/{coming_day(conn, other)}", {}),
            ("PATCH", trip_path, {"first_day": today, "last_day": today}),
            ("DELETE", trip_path, {}),
        ]

    assert my_completion != completion_id
    assert_not_found(post, admin, user, attempts)


@pytest.mark.parametrize("relation", ["linked", "waiting"])
@pytest.mark.parametrize("route", ITEM_ROUTES, ids=" ".join)
def test_no_answer_to_a_write_holds_a_private_thing(conn, admin, user, post, route, relation):
    data = private_data.make(conn, user, NOW)
    _, held = private_data.add_held(conn, user, NOW, data)
    call = ROUTES[route](conn, admin, user)
    item_id = uuid.UUID(call.path.split("/")[3])
    if relation == "linked":
        items.link(conn, user, item_id, NOW, data.hidden.item)
    else:
        follow_up.set_wait(conn, user, item_id, NOW, data.hidden.item)

    response = post(call.path, call.body | {"version": version(admin, item_id)}, method=route[0])

    # A refusal would hold nothing whatever the code does.
    assert response.status_code == 200, response.json()
    assert leaked(response, data, held) == []
    assert "Rosa" not in response.text


def test_no_answer_to_a_write_off_an_item_holds_a_private_thing(conn, admin, user, post):
    data = private_data.make(conn, user, NOW)
    _, held = private_data.add_held(conn, user, NOW, data)
    shown = data.shown
    [entry_id, *_] = [row[0] for row in admin.execute("SELECT id FROM ledger_entry WHERE item_id = %s", [shown.item])]
    item = {"title": "Uno", "category_id": str(shown.category), "project_id": str(shown.project)}
    attempts = [
        ("POST", "/v1/items", item, 200),
        ("POST", f"/v1/entries/{entry_id}/reverse", {"version": version(admin, shown.item)}, 200),
        ("POST", "/v1/money/held", {"person_id": str(shown.person)}, 200),
        # Names that only the private item uses are refused as taken.
        ("POST", "/v1/categories", {"name": "Cuidado"}, 422),
        ("POST", "/v1/projects", {"name": "Salud"}, 422),
        ("POST", "/v1/people", {"name": "Rosa"}, 422),
        ("POST", "/v1/money/held", {"person": "Rosa"}, 422),
        ("DELETE", f"/v1/categories/{shown.category}", {}, 200),
        ("DELETE", f"/v1/projects/{shown.project}", {}, 200),
        ("DELETE", f"/v1/people/{shown.person}", {}, 200),
        ("POST", f"/v1/projects/{shown.project}/restore", {}, 200),
        ("POST", f"/v1/people/{shown.person}/restore", {}, 200),
    ]

    for number, (method, path, body, status) in enumerate(attempts):
        response = post(path, body, key=f"write-{number}", method=method)
        assert response.status_code == status, (method, path, response.text)
        assert leaked(response, data, held) == [], (path, response.text)
        assert "Rosa" not in response.text, path


# R4


@pytest.mark.parametrize(
    "text",
    [
        "¿cuánto me debe Rosa?",
        "¿cuánto le guardo a Rosa?",
        "¿cuánto debo?",
        "le pagué 10 a Rosa",
        "le pagué 10 a Ana",
        "guardé 5 soles de Rosa",
    ],
)
def test_capture_gives_and_offers_nothing_of_a_private_item(conn, user, post, text):
    data = private_data.make(conn, user, NOW)
    _, held = private_data.add_held(conn, user, NOW, data)

    response = post("/v1/capture", {"text": text})

    assert response.status_code == 200, response.json()
    assert leaked(response, data, held) == []


def test_a_person_only_private_items_use_is_asked_about_as_no_one(conn, user, post):
    private_data.make(conn, user, NOW)

    answered = post("/v1/capture", {"text": "¿cuánto me debe Rosa?"}).json()

    assert (answered["answer"], answered["person_id"], answered["rows"]) == ("no_one", None, [])


def test_no_wait_is_set_on_a_private_pay_item(conn, admin, user, post):
    awaited = create(conn, user, is_private=True)
    admin.execute("UPDATE item SET title = 'Cobrar sueldo' WHERE id = %s", [awaited])
    follow_up.set_repeat(conn, user, awaited, NOW, 1, "month")

    response = post("/v1/capture", {"text": "cuando me paguen comprar zapatos"})

    assert response.status_code == 200, response.json()
    assert str(awaited) not in response.text
    with as_user(conn, user):
        waits = conn.execute("SELECT count(*) FROM follow_up WHERE waits_for_item_id = %s", [awaited]).fetchone()
    assert waits == (0,)


# R8


def test_an_item_done_in_the_bot_is_not_done_again_with_the_old_version(conn, admin, user, post):
    item_id = repeating(conn, user)
    seen = version(admin, item_id)
    tapped = callbacks.unpack(callbacks.pack(callbacks.DONE, item_id, 0))
    assert item_taps.tap(conn, user, REMINDED_AT, *tapped).toast is None

    response = post(f"/v1/items/{item_id}/done", {"version": seen})

    assert_answer(response, 409, {"error": "stale"})
    assert len(completions(admin, item_id)) == 1


# R14


def test_a_rename_after_the_reminder_was_sent_edits_the_message(conn, admin, user, post, queue, channel):
    item_id = create(conn, user)
    queue.send(queue.row(item_id))

    body = {"title": "Pagar agua", "version": version(admin, item_id)}
    assert post(f"/v1/items/{item_id}", body, method="PATCH").status_code == 200

    assert marked(admin, item_id) == 1
    assert isinstance(edit(queue, channel, now=REMINDED_AT).answer, Sent)
    assert marked(admin, item_id) == 0
    [message] = [sent for what, _, _, sent in channel.calls if what == "edit"]
    assert [(line.item_id, line.title) for line in message.lines] == [(item_id, "Pagar agua")]

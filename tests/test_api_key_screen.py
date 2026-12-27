"""«Llaves de la API» in the chat, for the owner only (spec-api.md section 2)."""

import uuid
from datetime import UTC, datetime

import pytest

from brain import api_keys, bot, callbacks
from brain.clock import FixedClock
from test_messages import admin, conn, no_holidays, user  # noqa: F401  fixtures
from test_screens import CHAT, GONE, MESSAGE_ID, data_of, edited, other, send, tap  # noqa: F401  fixtures

ROW, YES, NO, BACK = "Llaves de la API", "Sí, revocar", "No", "‹ Volver"
NOW_AT = datetime(2026, 12, 21, 14, 0, tzinfo=UTC)  # Monday 09:00 in Lima
CREATED = datetime(2026, 12, 19, 15, 0, tzinfo=UTC)
USED = datetime(2026, 12, 21, 13, 15, tzinfo=UTC)
LISTED = (
    "Llaves de la API\n\n"
    "casa · ve privados\nCreada el sáb 19 dic · usada hoy 08:15\n\n"
    "visa\nCreada el lun 21 dic · sin usar"
)
NONE = "Llaves de la API\n\nNo hay llaves. Se crean en la terminal de la máquina."


@pytest.fixture
def database(fresh_database: str) -> str:
    """One owner at most: no other test's users."""
    return fresh_database


@pytest.fixture(autouse=True)
def owner(admin, user):
    admin.execute("UPDATE app_user SET is_owner = true WHERE id = %s", [user])


@pytest.fixture
def handlers():
    return bot.ChatHandlers(FixedClock(NOW_AT), {})


@pytest.fixture
def screen(send, tap):
    """The screen, reached through `/ajustes`."""

    def screen():
        _, keyboard = send("/ajustes")
        return edited(tap(data_of(keyboard, ROW)))

    return screen


def add_key(admin, user_id, name, private=False, created=CREATED, used=None) -> uuid.UUID:
    key_id = uuid.uuid4()
    admin.execute(
        "INSERT INTO api_key (id, user_id, name, key_hash, can_see_private, created_at, last_used_at)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s)",
        [key_id, user_id, name, api_keys.hash_of(str(key_id)), private, created, used],
    )
    return key_id


@pytest.fixture
def two_keys(admin, user):
    casa = add_key(admin, user, "casa", private=True, used=USED)
    visa = add_key(admin, user, "visa", created=USED)
    return casa, visa


def live(admin) -> list[str]:
    return [row[0] for row in admin.execute("SELECT name FROM api_key WHERE revoked_at IS NULL ORDER BY name")]


def data(*parts) -> str:
    return callbacks.pack(callbacks.API_KEYS, *parts)


def labels(keyboard) -> list[list[str]]:
    return [[button["text"] for button in row] for row in keyboard]


def assert_gone(out):
    assert (out.calls, out.toast) == ((), GONE)


def test_the_row_is_the_last_one_of_ajustes(send):
    _, keyboard = send("/ajustes")

    assert labels(keyboard)[-1] == [ROW]


def test_another_user_has_no_row(send, admin, user, other):
    admin.execute("UPDATE app_user SET is_owner = false WHERE id = %s", [user])
    admin.execute("UPDATE app_user SET is_owner = true WHERE id = %s", [other])

    _, keyboard = send("/ajustes")

    assert [ROW] not in labels(keyboard)


@pytest.mark.parametrize("parts", [(callbacks.KEYS_SHOW,), (callbacks.KEYS_ASK_REVOKE,), (callbacks.KEYS_REVOKE,)])
def test_a_tap_of_another_user_does_nothing(tap, admin, user, two_keys, parts):
    admin.execute("UPDATE app_user SET is_owner = false WHERE id = %s", [user])
    key_id = () if parts == (callbacks.KEYS_SHOW,) else (two_keys[0],)

    assert_gone(tap(data(*parts, *key_id)))
    assert live(admin) == ["casa", "visa"]


def test_the_list(screen, two_keys):
    text, keyboard = screen()

    assert text == LISTED
    assert labels(keyboard) == [["Revocar casa"], ["Revocar visa"], [BACK]]


def test_a_use_of_yesterday_and_of_an_older_day(screen, admin, user):
    add_key(admin, user, "auto", used=datetime(2026, 12, 21, 4, 0, tzinfo=UTC))
    add_key(admin, user, "moto", used=datetime(2025, 12, 1, 17, 5, tzinfo=UTC))

    text = screen()[0]

    assert "usada ayer 23:00" in text
    assert "usada lun 1 dic 2025 12:05" in text


def test_without_keys(screen):
    text, keyboard = screen()

    assert text == NONE
    assert labels(keyboard) == [[BACK]]


def test_revoked_keys_and_other_users_are_not_listed(screen, admin, user, other):
    add_key(admin, user, "vieja")
    admin.execute("UPDATE api_key SET revoked_at = %s", [USED])
    add_key(admin, other, "ajena")

    assert screen()[0] == NONE


def test_back_goes_to_ajustes(screen, tap, send):
    _, keyboard = screen()

    assert edited(tap(data_of(keyboard, BACK)))[0] == send("/ajustes")[0]


def test_revoke_asks_first_and_no_keeps_the_key(screen, tap, admin, two_keys):
    _, keyboard = screen()

    text, asking = edited(tap(data_of(keyboard, "Revocar casa")))

    assert text == "¿Revocar la llave «casa»? Lo que la use dejará de entrar."
    assert labels(asking) == [[YES, NO]]
    assert live(admin) == ["casa", "visa"]
    assert edited(tap(data_of(asking, NO)))[0] == LISTED
    assert live(admin) == ["casa", "visa"]


def test_yes_revokes_and_redraws_the_list(screen, tap, admin, two_keys):
    _, keyboard = screen()
    _, asking = edited(tap(data_of(keyboard, "Revocar casa")))

    text, keyboard = edited(tap(data_of(asking, YES)))

    assert live(admin) == ["visa"]
    assert "casa" not in text
    assert labels(keyboard) == [["Revocar visa"], [BACK]]
    assert admin.execute("SELECT revoked_at FROM api_key WHERE name = 'casa'").fetchone()[0] == NOW_AT


def test_an_old_button_answers_as_gone(screen, tap, admin, two_keys):
    _, keyboard = screen()
    ask = data_of(keyboard, "Revocar casa")
    _, asking = edited(tap(ask))
    edited(tap(data_of(asking, YES)))

    assert_gone(tap(ask))
    assert_gone(tap(data_of(asking, YES)))


@pytest.mark.parametrize(
    "parts",
    [(), ("?",), (callbacks.KEYS_REVOKE,), (callbacks.KEYS_REVOKE, "nothing"), (callbacks.KEYS_ASK_REVOKE, "x" * 22)],
)
def test_a_button_that_is_not_ours_answers_as_gone(tap, admin, two_keys, parts):
    assert_gone(tap(data(*parts)))
    assert live(admin) == ["casa", "visa"]


def test_no_text_or_button_holds_a_key_or_a_hash(screen, tap, admin, two_keys):
    text, keyboard = screen()
    asked, asking = edited(tap(data_of(keyboard, "Revocar casa")))
    after, last = edited(tap(data_of(asking, YES)))

    shown = str((text, keyboard, asked, asking, after, last))
    assert "brain_" not in shown
    for key_id in two_keys:
        assert api_keys.hash_of(str(key_id)).hex() not in shown

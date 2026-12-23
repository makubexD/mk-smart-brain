"""Categories, projects and people (spec-items.md sections 2 and 6)."""

import tomllib
import unicodedata

import pytest
from psycopg.conninfo import make_conninfo

from brain import lists
from brain.db.session import as_user, connect
from brain.errors import ArchivedName, NotFound
from conftest import PASSWORDS, USER_A, USER_B
from seed import AT, row_id

KINDS = ["category", "project", "person"]


@pytest.fixture
def conn(seeded_database):
    with connect(make_conninfo(seeded_database, user="app", password=PASSWORDS["app"])) as conn:
        yield conn


def names(conn, kind, **kwargs):
    return [entry.name for entry in lists.entries(conn, USER_A, kind, **kwargs)]


def entry(conn, kind, entry_id):
    return next(e for e in lists.entries(conn, USER_A, kind, archived=True) if e.id == entry_id)


@pytest.mark.parametrize("kind", KINDS)
def test_add_rename_and_set_words(conn, kind):
    entry_id = lists.add(conn, USER_A, kind, "  Salud ", [" cita", "Cita", "médico "])
    assert (entry(conn, kind, entry_id).name, entry(conn, kind, entry_id).also_called) == ("Salud", ["cita", "médico"])

    lists.rename(conn, USER_A, kind, entry_id, "Sanidad")
    lists.set_words(conn, USER_A, kind, entry_id, ["gastro"])

    assert (entry(conn, kind, entry_id).name, entry(conn, kind, entry_id).also_called) == ("Sanidad", ["gastro"])
    assert "Sanidad" in names(conn, kind)


def test_a_name_is_stored_composed(conn):
    entry_id = lists.add(conn, USER_A, "person", unicodedata.normalize("NFD", "María"))

    assert entry(conn, "person", entry_id).name == unicodedata.normalize("NFC", "María")


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("name, words", [(" \t", []), ("Nuevo", ["a", " "]), ("Nuevo", "cita")])
def test_a_blank_name_or_word_is_refused(conn, kind, name, words):
    before = names(conn, kind)

    with pytest.raises(ValueError):
        lists.add(conn, USER_A, kind, name, words)

    assert names(conn, kind) == before


@pytest.mark.parametrize("kind, held", [("category", "CASA"), ("project", "obra")])
def test_a_second_name_in_another_case_is_refused(conn, kind, held):
    other = lists.add(conn, USER_A, kind, "Otro")

    for change in (
        lambda: lists.add(conn, USER_A, kind, held),
        lambda: lists.rename(conn, USER_A, kind, other, held),
    ):
        with pytest.raises(ValueError):
            change()

    assert len(names(conn, kind)) == 2


def test_an_archived_project_holding_the_name_is_named(conn):
    held = row_id(USER_A, "project")
    lists.archive(conn, USER_A, "project", held, AT)

    with pytest.raises(ArchivedName, match="archived") as raised:
        lists.add(conn, USER_A, "project", "OBRA")

    assert raised.value.entry_id == held


def test_two_people_may_share_a_name_and_both_match(conn):
    second = lists.add(conn, USER_A, "person", "Ana")

    assert sorted(lists.match(conn, USER_A, "person", "ana")) == sorted([row_id(USER_A, "person"), second])


def test_matching_reads_names_and_words_ignoring_case_and_accents(conn):
    entry_id = lists.add(conn, USER_A, "person", "María", ["Mamá"])

    for word in ("Maria", "MARÍA", " mama "):
        assert lists.match(conn, USER_A, "person", word) == [entry_id]
    assert lists.match(conn, USER_A, "person", "Mar") == []


@pytest.mark.parametrize("form", ["NFC", "NFD"])
def test_the_enye_is_not_an_accent(conn, form):
    entry_id = lists.add(conn, USER_A, "category", unicodedata.normalize(form, "año"))

    assert lists.match(conn, USER_A, "category", "ano") == []
    for other in ("NFC", "NFD"):
        assert lists.match(conn, USER_A, "category", unicodedata.normalize(other, "AÑO")) == [entry_id]


@pytest.mark.parametrize("kind", ["project", "person"])
def test_archived_entries_are_left_out_unless_asked(conn, kind):
    entry_id = row_id(USER_A, kind)
    name = entry(conn, kind, entry_id).name
    lists.archive(conn, USER_A, kind, entry_id, AT)

    assert names(conn, kind) == []
    assert names(conn, kind, archived=True) == [name]
    assert lists.match(conn, USER_A, kind, name) == []
    assert lists.match(conn, USER_A, kind, name, archived=True) == [entry_id]

    lists.restore(conn, USER_A, kind, entry_id)
    assert names(conn, kind) == [name]


def test_a_persons_details_are_edited_one_at_a_time(conn):
    person = row_id(USER_A, "person")

    lists.edit_person(conn, USER_A, person, phone=" 999 ", telegram_username="ana_t", note="vecina")
    lists.edit_person(conn, USER_A, person, note="  ")

    stored = entry(conn, "person", person)
    assert (stored.phone, stored.telegram_username, stored.note) == ("999", "ana_t", None)
    with pytest.raises(ValueError):
        lists.edit_person(conn, USER_A, person, name="Otra")


def test_a_removed_category_is_gone(conn):
    lists.remove_category(conn, USER_A, row_id(USER_A, "category"))

    assert names(conn, "category") == []


@pytest.mark.parametrize(
    "change",
    [
        lambda conn, kind, other: lists.rename(conn, USER_A, kind, other, "x"),
        lambda conn, kind, other: lists.set_words(conn, USER_A, kind, other, ["x"]),
        lambda conn, kind, other: (
            lists.remove_category(conn, USER_A, other)
            if kind == "category"
            else lists.archive(conn, USER_A, kind, other, AT)
        ),
        lambda conn, kind, other: (
            lists.remove_category(conn, USER_A, other)
            if kind == "category"
            else lists.restore(conn, USER_A, kind, other)
        ),
    ],
    ids=["rename", "words", "archive", "restore"],
)
@pytest.mark.parametrize("kind", KINDS)
def test_another_users_id_is_not_found(conn, change, kind):
    with pytest.raises(NotFound):
        change(conn, kind, row_id(USER_B, kind))

    assert len(lists.entries(conn, USER_B, kind)) == 1


def test_another_users_person_cannot_be_edited(conn):
    with pytest.raises(NotFound):
        lists.edit_person(conn, USER_A, row_id(USER_B, "person"), note="x")


def test_a_caught_duplicate_leaves_the_transaction_usable(conn):
    with as_user(conn, USER_A):
        with pytest.raises(ValueError):
            lists.add_in(conn, USER_A, "category", "casa")
        with pytest.raises(ValueError):
            lists.rename_in(conn, USER_A, "category", row_id(USER_A, "category"), " ")
        lists.add_in(conn, USER_A, "category", "Nueva")

    assert names(conn, "category") == ["Casa", "Nueva"]


def test_the_starting_categories_have_no_repeated_name():
    names = [lists.normalise(c["name"]) for c in tomllib.loads(lists.CATEGORIES.read_text("utf-8"))["category"]]

    assert len(names) == len(set(names))

import pytest

from brain import texts
from brain.texts import Texts, check


@pytest.fixture
def make(tmp_path):
    def make(content):
        path = tmp_path / "es.toml"
        path.write_text(content, encoding="utf-8")
        declared = Texts(path)
        declared.declare("greeting", "name")
        declared.declare("accounts.bye")
        return declared, path

    return make


GOOD = 'greeting = "Hola, {name}"\n[accounts]\nbye = "Chau {{ya}}"\n'


def test_matching_declarations_and_file_have_no_problems(make):
    declared, path = make(GOOD)

    assert check(declared.declared, path) == []


@pytest.mark.parametrize(
    "content, problem",
    [
        ('greeting = "Hola, {name}"\n', "accounts.bye: missing"),
        (GOOD + 'extra = "?"\n', "accounts.extra: not declared"),
        (GOOD.replace("{name}", "{nombre}"), "greeting: placeholders differ"),
        (GOOD.replace("Hola, {name}", "Hola"), "greeting: placeholders differ"),
        (GOOD.replace("{name}", "{name"), "greeting: not a valid text"),
        (GOOD.replace('"Hola, {name}"', "5"), "greeting: not a valid text"),
    ],
    ids=["missing", "unused", "renamed", "dropped", "unbalanced", "number"],
)
def test_check_reports_each_problem(make, content, problem):
    declared, path = make(content)

    assert check(declared.declared, path) == [problem]


def test_the_real_declarations_and_the_file_agree():
    texts.import_modules()

    assert check(texts.texts.declared, texts.ES) == []


def test_render_fills_the_placeholders(make):
    declared, _ = make(GOOD)

    assert declared.render("greeting", name="Ana") == "Hola, Ana"
    assert declared.render("accounts.bye") == "Chau {ya}"


@pytest.mark.parametrize(
    "key, values",
    [("unknown", {}), ("greeting", {}), ("greeting", {"name": "Ana", "more": 1})],
    ids=["undeclared key", "missing value", "extra value"],
)
def test_render_refuses_a_bad_call(make, key, values):
    declared, _ = make(GOOD)

    with pytest.raises(ValueError, match=key):
        declared.render(key, **values)


def test_a_second_declaration_of_a_key_raises(make):
    declared, _ = make(GOOD)

    with pytest.raises(ValueError, match="greeting"):
        declared.declare("greeting")


def test_an_edited_file_applies_without_a_restart(make):
    declared, path = make(GOOD)
    path.write_text(GOOD.replace("Hola", "Buenas"), encoding="utf-8")

    assert declared.render("greeting", name="Ana") == "Buenas, Ana"

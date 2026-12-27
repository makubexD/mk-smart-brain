import psycopg
import pytest

from brain.db.roles import RoleError, create_roles, prepare_database
from conftest import PASSWORDS, connect

NAMES = ["owner", "app", "ticker", "backup", "resolver"]


def names_where(database, column):
    query = f"SELECT rolname FROM pg_roles WHERE rolname = ANY(%s) AND {column}"
    with psycopg.connect(database) as conn:
        return {row[0] for row in conn.execute(query, [NAMES])}


def test_no_role_is_a_superuser(database):
    assert names_where(database, "rolsuper") == set()


def test_only_three_roles_bypass_row_security(database):
    assert names_where(database, "rolbypassrls") == {"ticker", "resolver", "backup"}


def test_resolver_cannot_log_in(database):
    assert names_where(database, "rolcanlogin") == {"owner", "app", "ticker", "backup"}


def test_running_twice_succeeds(empty_database):
    with psycopg.connect(empty_database) as conn:
        for _ in range(2):
            create_roles(conn, PASSWORDS)
            prepare_database(conn)


def test_without_passwords_they_are_unchanged(database):
    with psycopg.connect(database) as conn:
        create_roles(conn)
    with connect(database, "app") as conn:
        assert conn.execute("SELECT current_user").fetchone()[0] == "app"


@pytest.mark.parametrize("statement", ["CREATE TABLE t ()", "CREATE TEMPORARY TABLE t ()"])
def test_app_cannot_create_tables(empty_database, statement):
    with connect(empty_database, "app") as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute(statement)


def test_the_only_membership_is_owner_in_resolver_without_inheriting(database):
    query = (
        "SELECT member::regrole::text, roleid::regrole::text, inherit_option, set_option FROM pg_auth_members"
        " WHERE member::regrole::text = ANY(%s)"
    )
    with psycopg.connect(database) as conn:
        assert conn.execute(query, [NAMES]).fetchall() == [("owner", "resolver", False, True)]


def test_an_unplanned_membership_stops_the_setup(database):
    with psycopg.connect(database) as conn:
        conn.execute("GRANT resolver TO app")
        with pytest.raises(RoleError, match="app is a member of resolver"):
            create_roles(conn)
        conn.rollback()


@pytest.mark.parametrize(
    ("statements", "named"),
    [
        (["CREATE ROLE intruder", "GRANT app TO intruder"], "intruder is a member of app"),
        (
            ["GRANT resolver TO owner WITH ADMIN OPTION"],
            "owner is a member of resolver WITH ADMIN OPTION",
        ),
        (
            [
                "CREATE ROLE intruder",
                "GRANT resolver TO intruder WITH ADMIN OPTION",
                "GRANT resolver TO owner WITH INHERIT TRUE GRANTED BY intruder",
            ],
            "owner is a member of resolver WITH INHERIT OPTION",
        ),
    ],
)
def test_a_membership_of_one_of_the_roles_or_more_rights_in_the_planned_one_stops_the_setup(
    database, statements, named
):
    with psycopg.connect(database) as conn:
        for statement in statements:
            conn.execute(statement)
        with pytest.raises(RoleError, match=named):
            create_roles(conn)
        conn.rollback()


def test_the_setup_runs_twice(database):
    with psycopg.connect(database) as conn:
        create_roles(conn)
        create_roles(conn)


def test_resolver_has_only_the_grants_its_functions_need(database):
    query = (
        "SELECT c.relname, a.privilege_type FROM pg_class AS c, aclexplode(c.relacl) AS a"
        " WHERE c.relnamespace = 'public'::regnamespace AND a.grantee = 'resolver'::regrole"
    )
    columns = "SELECT count(*) FROM pg_attribute AS t, aclexplode(t.attacl) AS a WHERE a.grantee = 'resolver'::regrole"
    with psycopg.connect(database) as conn:
        assert set(conn.execute(query).fetchall()) == {
            ("app_user", "SELECT"),
            ("user_identity", "SELECT"),
            ("user_identity", "DELETE"),
            ("api_key", "SELECT"),
        }
        assert conn.execute(columns).fetchone()[0] == 0
        assert not conn.execute("SELECT has_schema_privilege('resolver', 'public', 'CREATE')").fetchone()[0]


def parameter_limits(database, role):
    with connect(database, role) as conn:
        return tuple(
            conn.execute(f"SHOW {name}").fetchone()[0]
            for name in ("log_parameter_max_length", "log_parameter_max_length_on_error")
        )


def test_apps_values_stay_out_of_the_database_log(database):
    assert parameter_limits(database, "app") == ("0", "0")


def test_the_log_limits_stay_after_a_second_setup(database):
    with psycopg.connect(database) as conn:
        create_roles(conn)
    assert parameter_limits(database, "app") == ("0", "0")


def test_other_roles_keep_the_servers_logging(database):
    # -1: the whole value. The other setting is already 0 on the server.
    assert parameter_limits(database, "owner")[0] == "-1"

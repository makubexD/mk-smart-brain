import os
import threading
import time
import uuid
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest

DSN = os.environ["SPIKE_DSN"]


@pytest.fixture(scope="session", autouse=True)
def schema():
    with psycopg.connect(DSN, autocommit=True) as conn:
        conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
        conn.execute(Path(__file__).with_name("schema.sql").read_text())


@pytest.fixture
def db():
    with psycopg.connect(DSN, autocommit=True) as conn:
        yield conn


class Commitment:
    def __init__(self, conn, kind="receivable", currency="PEN", user_id=None):
        self.conn = conn
        self.currency = currency
        self.user_id = user_id or uuid.uuid4()
        self.id = conn.execute(
            "INSERT INTO commitment (user_id, kind, currency) VALUES (%s, %s, %s) RETURNING id",
            (self.user_id, kind, currency),
        ).fetchone()[0]

    def add(self, entry_type, amount, *, reverses=None, key=None, currency=None, conn=None):
        return (conn or self.conn).execute(
            "INSERT INTO ledger_entry (user_id, commitment_id, entry_type, amount, currency,"
            " reverses_entry_id, idempotency_key) VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (self.user_id, self.id, entry_type, Decimal(amount), currency or self.currency,
             reverses, key or str(uuid.uuid4())),
        ).fetchone()[0]

    def state(self):
        return self.conn.execute(
            "SELECT COALESCE(b.outstanding, 0), c.status FROM commitment c"
            " LEFT JOIN commitment_balance b ON b.commitment_id = c.id WHERE c.id = %s",
            (self.id,),
        ).fetchone()

    def rejects(self, sqlstate, *args, **kwargs):
        before = self.state()
        with pytest.raises(psycopg.Error) as error:
            self.add(*args, **kwargs)
        assert error.value.sqlstate == sqlstate
        assert self.state() == before


@pytest.fixture
def debt(db):
    c = Commitment(db)
    c.add("principal", 500)
    return c


def test_repayments_and_reversals(debt):  # cases 1-4
    debt.add("repayment", 200)
    hundred = debt.add("repayment", 100)
    assert debt.state() == (200, "open")
    debt.add("reversal", 100, reverses=hundred)
    assert debt.state() == (300, "open")
    rest = debt.add("repayment", 300)
    assert debt.state() == (0, "settled")
    debt.add("reversal", 300, reverses=rest)
    assert debt.state() == (300, "open")


def test_overpayment_rejected(debt):  # case 5
    debt.rejects("LG003", "repayment", "500.0001")


@pytest.mark.parametrize("sql", ["UPDATE ledger_entry SET amount = 1", "DELETE FROM ledger_entry"])
def test_append_only(db, debt, sql):  # case 6
    with pytest.raises(psycopg.Error) as error:
        db.execute(sql + " WHERE commitment_id = %s", (debt.id,))
    assert error.value.sqlstate == "LG008"


def test_idempotency_key_is_per_user(db, debt):  # case 7
    key = str(uuid.uuid4())
    debt.add("repayment", 100, key=key)
    with pytest.raises(psycopg.errors.UniqueViolation):
        debt.add("repayment", 100, key=key)
    other = Commitment(db)
    other.add("principal", 500, key=key)
    assert other.state() == (500, "open")


def test_retry_of_settling_repayment_reports_overpayment(debt):  # limit of case 7
    key = str(uuid.uuid4())
    debt.add("repayment", 500, key=key)
    debt.rejects("LG003", "repayment", 500, key=key)


def test_no_double_reversal(debt):  # case 8
    paid = debt.add("repayment", 100)
    reversal = debt.add("reversal", 100, reverses=paid)
    debt.rejects("LG006", "reversal", 100, reverses=paid)
    debt.rejects("LG006", "reversal", 100, reverses=reversal)


def test_reversal_of_another_commitments_entry(db, debt):  # case 9
    other = Commitment(db, user_id=debt.user_id)
    foreign = other.add("principal", 100)
    debt.rejects("LG006", "reversal", 100, reverses=foreign)


def test_currency_mismatch(debt):  # case 10
    debt.rejects("LG007", "repayment", 100, currency="USD")


def test_write_off_and_its_reversal(debt):  # cases 11, 15
    debt.add("repayment", 100)
    forgiven = debt.add("write_off", 400)
    assert debt.state() == (0, "written_off")
    debt.add("reversal", 400, reverses=forgiven)
    assert debt.state() == (400, "open")


def test_concurrent_overpayment(db, debt):  # case 12
    errors = []
    with psycopg.connect(DSN) as t1, psycopg.connect(DSN) as t2:
        debt.add("repayment", 300, conn=t1)
        pid = t2.info.backend_pid

        def second():
            try:
                debt.add("repayment", 300, conn=t2)
                t2.commit()
            except psycopg.Error as error:
                errors.append(error.sqlstate)
                t2.rollback()

        thread = threading.Thread(target=second, daemon=True)
        thread.start()
        deadline = time.monotonic() + 10
        query = "SELECT wait_event_type FROM pg_stat_activity WHERE pid = %s"
        while db.execute(query, (pid,)).fetchone()[0] != "Lock":
            assert time.monotonic() < deadline, "T2 never waited on a lock"
            time.sleep(0.02)
        t1.commit()
        thread.join(10)
        assert not thread.is_alive()
    assert errors == ["LG003"]
    assert debt.state() == (200, "open")


@pytest.mark.parametrize("level", ["REPEATABLE_READ", "SERIALIZABLE"])
def test_higher_isolation_rejected(debt, level):  # case 13
    with psycopg.connect(DSN) as conn:
        conn.isolation_level = psycopg.IsolationLevel[level]
        with pytest.raises(psycopg.Error) as error:
            debt.add("repayment", 100, conn=conn)
        assert error.value.sqlstate == "LG005"
    assert debt.state() == (500, "open")


# case 14
def test_reverses_entry_id_only_on_reversals(debt):
    paid = debt.add("repayment", 100)
    debt.rejects("LG001", "repayment", 100, reverses=paid)
    debt.rejects("LG001", "reversal", 100)


def test_reversal_amount_must_match(debt):
    paid = debt.add("repayment", 100)
    debt.rejects("LG002", "reversal", 99, reverses=paid)


@pytest.mark.parametrize("entry_type", ["write_off", "adjustment_down"])
def test_reduction_below_zero(debt, entry_type):
    debt.rejects("LG003", entry_type, 501)


def test_reversing_principal_below_zero(db):
    c = Commitment(db, kind="payable")
    principal = c.add("principal", 500)
    c.add("repayment", 100)
    c.rejects("LG003", "reversal", 500, reverses=principal)


def test_kind_without_ledger(db):
    Commitment(db, kind="reminder").rejects("LG004", "principal", 100)

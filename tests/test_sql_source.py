import sys
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import pytest
import sql_source
import sql_source as s


def po(**kw):
    row = {
        "EBELN": "4500000045",
        "EBELP": "00010",
        "BUKRS": "2000",
        "LIFNR": "0000100175",
        "BEDAT": "20260101",
        "MENGE": "388,000",
        "MEINS": "BOX",
        "LOEKZ": "",
    }
    return row | kw


def test_same_po_line_gives_same_receipts():
    assert s.receipts_for(po(), "f.csv") == s.receipts_for(po(), "f.csv")


def test_deleted_or_zero_lines_get_no_receipt():
    assert s.receipts_for(po(LOEKZ="L"), "f.csv") == []
    assert s.receipts_for(po(MENGE="0,000"), "f.csv") == []


def test_receipts_after_order_date_and_sum_to_ordered_quantity():
    rows = s.build()
    assert rows, "no PO files found under data/"
    by_line = defaultdict(list)
    for r in rows:
        by_line[(r.ebeln, r.ebelp)].append(r)
    partial = [rs for rs in by_line.values() if len(rs) == 2]
    assert partial, "expected some partial (two-step) receipts"
    for rs in partial:
        assert rs[0].menge > 0 and rs[1].menge > 0
        assert rs[1].budat > rs[0].budat


def test_partial_split_keeps_total():
    for ebelp in (f"{n:05d}" for n in range(10, 2000, 10)):
        rs = s.receipts_for(po(EBELP=ebelp, MENGE="7,000"), "f.csv")
        assert sum(r.menge for r in rs) == Decimal("7.000")


def test_keys_are_unique():
    rows = s.build()
    assert len({(r.mblnr, r.mjahr, r.zeile) for r in rows}) == len(rows)


def test_sid_is_little_endian_guid():
    assert s.sid("00000000-0000-0000-0000-000000000001") == "0x" + "00" * 15 + "01"
    assert (
        s.sid("01020304-0506-0708-090a-0b0c0d0e0f10")
        == "0x0403020106050807090A0B0C0D0E0F10"
    )


def _fake_driver(monkeypatch, errors: list[str]):
    import types

    class OperationalError(Exception):
        pass

    class ProgrammingError(Exception):
        pass

    calls = []

    def fake_connect(*_args, **_kwargs):
        calls.append(1)
        if errors:
            message = errors.pop(0)
            raise (ProgrammingError if "not allowed" in message else OperationalError)(
                message
            )
        return "connection"

    fake = types.SimpleNamespace(
        connect=fake_connect,
        exceptions=types.SimpleNamespace(
            OperationalError=OperationalError, ProgrammingError=ProgrammingError
        ),
    )
    monkeypatch.setitem(sys.modules, "mssql_python", fake)
    monkeypatch.setenv("SQL_SERVER", "example.database.windows.net")
    monkeypatch.setattr(sql_source.time, "sleep", lambda _s: None)
    return calls, OperationalError


def test_connect_retries_while_the_database_resumes(monkeypatch):
    resuming = "Database 'db' on server 's' is not currently available.  Please retry the connection later."
    calls, _ = _fake_driver(monkeypatch, [resuming, resuming])
    assert sql_source.connect() == "connection"
    assert len(calls) == 3


def test_connect_does_not_retry_other_errors(monkeypatch):
    calls, error = _fake_driver(monkeypatch, ["Login failed for user"])
    with pytest.raises(error):
        sql_source.connect()
    assert len(calls) == 1


def test_connect_waits_for_a_new_firewall_rule(monkeypatch):
    blocked = "Cannot open server 's' requested by the login. Client with IP address '1.2.3.4' is not allowed to access the server."
    calls, _ = _fake_driver(monkeypatch, [blocked])
    assert sql_source.connect() == "connection"
    assert len(calls) == 2

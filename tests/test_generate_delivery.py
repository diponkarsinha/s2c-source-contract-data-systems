import csv
import io
import json
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

pa = pytest.importorskip("pyarrow")
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from generate_delivery import INITIAL, build_delivery, load_reference

DAY = date(2026, 11, 2)


@pytest.fixture(scope="module")
def ref():
    return load_reference()


@pytest.fixture(scope="module")
def files(ref):
    return build_delivery(ref, DAY)


def po_rows(files):
    text = files["sap/po_items/sap_po_items_ekpo_20261102.csv"].decode()
    return list(csv.DictReader(io.StringIO(text), delimiter=";"))


def num(s: str) -> Decimal:
    return Decimal(s.replace(",", "."))


def test_same_date_gives_same_bytes(ref, files):
    assert build_delivery(ref, DAY) == files  # a delivery can be rebuilt and re-sent


def test_file_names_carry_the_delivery_date(files):
    assert len(files) == 5
    assert all("20261102" in name for name in files)


def test_netwr_is_quantity_times_price(files):
    for r in po_rows(files):
        assert num(r["NETWR"]) == (
            num(r["MENGE"]) * num(r["NETPR"]) / int(r["PEINH"])
        ).quantize(Decimal("0.01"))


def test_po_items_hold_the_cases_staging_must_handle(files):
    rows = po_rows(files)
    keys = [(r["EBELN"], r["EBELP"]) for r in rows]
    assert len(keys) - len(set(keys)) == 1  # one exact duplicate row
    assert sum(r["LOEKZ"] == "L" for r in rows) == 1  # one deleted line
    changed = [r for r in rows if r["EBELN"].startswith("45")]
    assert changed and all(
        r["AEDAT"] == "20261102" for r in changed
    )  # changes to older lines win by AEDAT
    assert any(r["KONNR"] for r in rows) and any(
        not r["KONNR"] for r in rows
    )  # on contract and maverick


def test_invoices_have_the_initial_schema(files):
    table = pq.read_table(
        pa.BufferReader(files["sap/invoices/sap_invoices_rseg_20261102.parquet"])
    )
    initial = pq.read_table(next((INITIAL / "sap" / "invoices").glob("*.parquet")))
    assert table.schema == initial.schema
    assert "H" in table.column("SHKZG").to_pylist()  # one credit note
    keys = list(
        zip(
            table.column("BELNR").to_pylist(),
            table.column("BUZEI").to_pylist(),
            strict=True,
        )
    )
    assert len(keys) == len(set(keys))


def test_contracts_and_fx(files):
    contracts = json.loads(
        files["ariba_contracts/contracts/ariba_contracts_20261102.json"]
    )
    assert contracts["count"] == len(contracts["contracts"])
    assert all(
        c["lastStatusChangeAt"].startswith("2026-11-02") for c in contracts["contracts"]
    )
    assert b'time="2026-11"' in files["sap/fx_rates/sap_fx_rates_tcurr_20261102.xml"]


def test_scale_multiplies_new_lines(ref):
    small = len(po_rows(build_delivery(ref, DAY, scale=1)))
    big = len(po_rows(build_delivery(ref, DAY, scale=3)))
    assert big >= 2.5 * small

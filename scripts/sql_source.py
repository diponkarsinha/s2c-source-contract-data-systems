"""Mock SAP goods receipts (MSEG-like) in the Azure SQL source database.

Goods receipts are derived from the PO lines in data/: one receipt per open PO
line, a partial second receipt for about 1 in 10 lines. The rows are upserted
with MERGE: `updated_at` is set only when a row is new or changed, so it acts as
a real change timestamp for the platform's watermark copy.

Usage:
  python scripts/sql_source.py --dry-run                 # build rows, print a summary
  python scripts/sql_source.py --setup NAME=APPID ...    # admin once: table + read/write users
  python scripts/sql_source.py                           # upsert (CI after every delivery)

Login: Entra ID only (az login locally, OIDC in CI), via ActiveDirectoryDefault.
Env: SQL_SERVER (FQDN), SQL_DATABASE (default sqldb-s2c-source).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import os
import sys
import time
from dataclasses import astuple, dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"
BATCH = 150  # rows per INSERT: 150 x 12 parameters stays under SQL Server's 2,100 limit

DDL = """
if object_id('dbo.goods_receipts') is null
create table dbo.goods_receipts (
    mblnr      varchar(10)   not null,  -- material document
    mjahr      smallint      not null,  -- document year
    zeile      smallint      not null,  -- document line
    ebeln      varchar(10)   not null,  -- PO number
    ebelp      varchar(5)    not null,  -- PO line
    lifnr      varchar(10)   not null,  -- supplier
    bukrs      varchar(4)    not null,  -- company code
    bwart      varchar(3)    not null,  -- movement type (101 = goods receipt)
    budat      date          not null,  -- posting date
    menge      decimal(15,3) not null,  -- quantity received
    meins      varchar(3)    not null,  -- unit
    source_file varchar(200) not null,
    updated_at datetime2(3)  not null default sysutcdatetime(),
    constraint pk_goods_receipts primary key (mblnr, mjahr, zeile)
);
if not exists (select 1 from sys.indexes where name = 'ix_goods_receipts_updated_at')
create index ix_goods_receipts_updated_at on dbo.goods_receipts (updated_at);
"""

MERGE = """
merge dbo.goods_receipts as t
using #stage as s
   on t.mblnr = s.mblnr and t.mjahr = s.mjahr and t.zeile = s.zeile
when matched and (t.budat <> s.budat or t.menge <> s.menge or t.lifnr <> s.lifnr or t.meins <> s.meins) then
    update set budat = s.budat, menge = s.menge, lifnr = s.lifnr, meins = s.meins,
               source_file = s.source_file, updated_at = sysutcdatetime()
when not matched by target then
    insert (mblnr, mjahr, zeile, ebeln, ebelp, lifnr, bukrs, bwart, budat, menge, meins, source_file)
    values (s.mblnr, s.mjahr, s.zeile, s.ebeln, s.ebelp, s.lifnr, s.bukrs, s.bwart, s.budat, s.menge, s.meins, s.source_file)
output $action;
"""


@dataclass(frozen=True)
class Receipt:
    mblnr: str
    mjahr: int
    zeile: int
    ebeln: str
    ebelp: str
    lifnr: str
    bukrs: str
    bwart: str
    budat: date
    menge: Decimal
    meins: str
    source_file: str


def _h(*parts: str) -> int:
    """Stable pseudo-random number from the PO key (same input, same receipt)."""
    return int(hashlib.sha256("|".join(parts).encode()).hexdigest()[:8], 16)


def receipts_for(row: dict[str, str], source_file: str) -> list[Receipt]:
    if row["LOEKZ"].strip():  # deleted PO line: nothing is received
        return []
    qty = Decimal(row["MENGE"].replace(",", "."))
    if qty <= 0:
        return []
    h = _h(row["EBELN"], row["EBELP"])
    ordered = datetime.strptime(row["BEDAT"], "%Y%m%d").date()
    first = ordered + timedelta(days=3 + h % 14)
    split = (
        [qty] if h % 10 else [(qty * Decimal("0.6")).quantize(Decimal("0.001")), None]
    )
    if split[-1] is None:
        split[-1] = qty - split[0]
    out = []
    for i, part in enumerate(split):
        budat = first + timedelta(days=10 * i)
        out.append(
            Receipt(
                mblnr=f"50{int(row['EBELN']) % 10**8:08d}",
                mjahr=budat.year,
                zeile=int(row["EBELP"]) // 10 * 10 + i + 1,
                ebeln=row["EBELN"],
                ebelp=row["EBELP"],
                lifnr=row["LIFNR"],
                bukrs=row["BUKRS"],
                bwart="101",
                budat=budat,
                menge=part,
                meins=row["MEINS"],
                source_file=source_file,
            )
        )
    return out


def build(data: Path = DATA) -> list[Receipt]:
    """All receipts from every PO file; a later file wins for the same PO line."""
    by_key: dict[tuple[str, int, int], Receipt] = {}
    for f in sorted(data.glob("*/sap/po_items/**/*.csv"), key=lambda p: p.name):
        with f.open(newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh, delimiter=";"):
                for r in receipts_for(row, f.name):
                    by_key[(r.mblnr, r.mjahr, r.zeile)] = r
    return sorted(by_key.values(), key=lambda r: (r.mblnr, r.mjahr, r.zeile))


# Errors that pass with time: the serverless DB resuming from auto-pause (40613),
# and a firewall rule just added for this runner that is not active yet (40615).
TRANSIENT = ("is not currently available", "is not allowed to access the server")


def connect(attempts: int = 12, wait_seconds: int = 15):
    """Connect, retrying the transient errors: Azure refuses at once while the DB resumes or a rule propagates."""
    import mssql_python  # only needed when talking to the database

    server = os.environ["SQL_SERVER"]
    database = os.environ.get("SQL_DATABASE", "sqldb-s2c-source")
    for attempt in range(1, attempts + 1):
        try:
            return mssql_python.connect(
                f"Server=tcp:{server},1433;Database={database};Encrypt=yes;"
                "Authentication=ActiveDirectoryDefault",
                timeout=120,
            )
        except (
            mssql_python.exceptions.OperationalError,
            mssql_python.exceptions.ProgrammingError,
        ) as e:
            if not any(t in str(e) for t in TRANSIENT) or attempt == attempts:
                raise
            reason = (
                "resuming" if TRANSIENT[0] in str(e) else "firewall rule not active yet"
            )
            print(
                f"database not reachable ({reason}), retry {attempt}/{attempts - 1} in {wait_seconds}s"
            )
            time.sleep(wait_seconds)
    raise RuntimeError("unreachable")


def setup(conn, users: list[str]) -> None:
    """Create the table and database users for managed identities / apps (NAME=APPID)."""
    cur = conn.cursor()
    cur.execute(DDL)
    for spec in users:
        name, app_id = spec.split("=", 1)
        role = "db_datawriter" if name.startswith("gh-") else None
        # WITH SID avoids a Microsoft Graph lookup (the server needs no directory role).
        cur.execute(
            f"if database_principal_id(N'{name}') is null "
            f"create user [{name}] with sid = {sid(app_id)}, type = E;"
        )
        cur.execute(f"alter role db_datareader add member [{name}];")
        if role:
            cur.execute(f"alter role {role} add member [{name}];")
        print(f"user {name}: db_datareader{' + ' + role if role else ''}")
    conn.commit()


def sid(app_id: str) -> str:
    """SQL Server SID literal for an Entra application (client) ID."""
    import uuid

    return "0x" + uuid.UUID(app_id).bytes_le.hex().upper()


def upsert(conn, rows: list[Receipt]) -> dict[str, int]:
    cur = conn.cursor()
    cur.execute("select top 0 * into #stage from dbo.goods_receipts;")
    cur.execute("alter table #stage drop column updated_at;")
    cols = "mblnr, mjahr, zeile, ebeln, ebelp, lifnr, bukrs, bwart, budat, menge, meins, source_file"
    for i in range(0, len(rows), BATCH):
        chunk = rows[i : i + BATCH]
        values = ", ".join("(" + ", ".join("?" * 12) + ")" for _ in chunk)
        cur.execute(
            f"insert into #stage ({cols}) values {values}",
            [v for r in chunk for v in astuple(r)],
        )
    cur.execute(MERGE)
    actions = [a[0] for a in cur.fetchall()]
    conn.commit()
    return {"inserted": actions.count("INSERT"), "updated": actions.count("UPDATE")}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--setup", nargs="*", metavar="NAME=APPID")
    args = ap.parse_args(argv)

    if args.setup is not None:
        with connect() as conn:
            setup(conn, args.setup)
        return 0

    rows = build()
    partial = sum(1 for r in rows if r.zeile % 10 == 2)
    print(
        f"{len(rows)} goods receipts from PO files ({partial} partial second receipts)"
    )
    if args.dry_run or not os.environ.get("SQL_SERVER"):
        print("dry run (no SQL_SERVER): nothing written")
        return 0
    with connect() as conn:
        result = upsert(conn, rows)
    print(
        f"merge: {result['inserted']} inserted, {result['updated']} updated, rest unchanged"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

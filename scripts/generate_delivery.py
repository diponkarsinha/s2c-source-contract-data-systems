"""Generate one daily delta delivery (SAP + Ariba Phase 1 files) from the initial data.

Each run builds the files of one delivery date in the same formats as data/initial/:

  sap/po_items   CSV (;)   new PO lines, late lines (PO date 3 days back), changes to older
                           lines (newer AEDAT, one with deletion flag L) and one exact duplicate row
  sap/invoices   Parquet   invoices for most new lines (price variance on some), one credit note
  sap/suppliers  XML       two suppliers move city (feeds the SCD2 snapshot)
  sap/fx_rates   XML       the delivery month's average rates
  ariba_contracts/contracts JSON  one new contract, one draft that goes active

The random generator is seeded by the date (and scale), so a re-run gives the same bytes:
a delivery can be rebuilt and re-sent at any time. NETWR is MENGE x NETPR / PEINH, never a constant.

Usage:
  python scripts/generate_delivery.py --date 20261101                  # one day into data/generated/
  python scripts/generate_delivery.py --date 20261101 --days 7         # seven days in a row
  python scripts/generate_delivery.py --date 20261201 --scale 100      # scale test: 100 x the lines
"""

from __future__ import annotations

import argparse
import copy
import csv
import io
import json
import random
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INITIAL = ROOT / "data" / "initial"
EPOCH = date(2026, 1, 1)  # document numbers carry the day offset from this date
BASE_LINES = 40  # new PO lines per day at scale 1 (history: about 11)
PO_HEADER = [
    "EBELN",
    "EBELP",
    "BUKRS",
    "LIFNR",
    "BEDAT",
    "MATKL",
    "TXZ01",
    "MENGE",
    "MEINS",
    "NETPR",
    "PEINH",
    "NETWR",
    "WAERS",
    "KOSTL",
    "KONNR",
    "LOEKZ",
    "AEDAT",
]
CITIES = [
    "Basel",
    "Zurich",
    "Munich",
    "Lyon",
    "Leiden",
    "Dublin",
    "Boston",
    "Pune",
    "Shanghai",
    "Milan",
]


def money(x: Decimal | float, places: str = "0.01") -> Decimal:
    return Decimal(str(x)).quantize(Decimal(places), rounding=ROUND_HALF_UP)


def sap_num(x: Decimal) -> str:
    """SAP export style: comma as decimal separator, no thousands separator."""
    return str(x).replace(".", ",")


def parse_sap_num(s: str) -> Decimal:
    return Decimal(s.replace(",", "."))


def doc_prefix(day: date) -> str:
    offset = (day - EPOCH).days
    if not 0 <= offset <= 999:
        raise ValueError(f"date {day} is outside {EPOCH} + 999 days")
    return f"{offset:03d}"


# ---------- reference data from data/initial ----------


@dataclass
class Reference:
    po_rows: list[dict[str, str]]
    items: list[
        tuple[str, str, str, str]
    ]  # (MATKL, TXZ01, MEINS, NETPR) seen in history
    qty_by_group: dict[
        str, list[str]
    ]  # MENGE values seen in history per material group
    cost_centers: list[tuple[str, str]]  # (KOSTL, BUKRS)
    supplier_tree: ET.ElementTree
    lifnr_by_vat: dict[str, str]
    lifnrs: list[str]
    contracts: list[dict]
    fx_last: dict[str, Decimal]
    fx_sender: str
    fx_subject: str


def load_reference(initial: Path = INITIAL) -> Reference:
    po_file = next((initial / "sap" / "po_items").glob("*.csv"))
    with po_file.open(newline="", encoding="utf-8") as f:
        po_rows = list(csv.DictReader(f, delimiter=";"))
    items = sorted({(r["MATKL"], r["TXZ01"], r["MEINS"], r["NETPR"]) for r in po_rows})
    qty_by_group: dict[str, list[str]] = {}
    for r in po_rows:
        qty_by_group.setdefault(r["MATKL"], []).append(r["MENGE"])

    cc_file = next((initial / "sap" / "cost_centers").glob("*.csv"))
    with cc_file.open(newline="", encoding="utf-8") as f:
        cost_centers = [(r["kostl"], r["bukrs"]) for r in csv.DictReader(f)]

    sup_file = next((initial / "sap" / "suppliers").glob("*.xml"))
    tree = ET.parse(sup_file)
    lifnr_by_vat: dict[str, str] = {}
    lifnrs: list[str] = []
    for seg in tree.getroot().iter("E1LFA1M"):
        lifnr = seg.findtext("LIFNR", "")
        lifnrs.append(lifnr)
        vat = seg.findtext("STCEG", "")
        if vat:
            lifnr_by_vat.setdefault(vat, lifnr)

    con_file = next((initial / "ariba_contracts" / "contracts").glob("*.json"))
    contracts = json.loads(con_file.read_text(encoding="utf-8"))["contracts"]

    fx_file = next((initial / "sap" / "fx_rates").glob("*.xml"))
    fx_root = ET.parse(fx_file).getroot()
    last_month = list(fx_root)[-1]
    fx_last = {c.get("currency", ""): Decimal(c.get("rate", "0")) for c in last_month}

    return Reference(
        po_rows=po_rows,
        items=items,
        qty_by_group=qty_by_group,
        cost_centers=sorted(cost_centers),
        supplier_tree=tree,
        lifnr_by_vat=lifnr_by_vat,
        lifnrs=sorted(lifnrs),
        contracts=contracts,
        fx_last=fx_last,
        fx_sender=fx_root.get("sender", ""),
        fx_subject=fx_root.get("subject", ""),
    )


# ---------- one delivery ----------


def contract_lines(ref: Reference, day: date) -> list[tuple[dict, str]]:
    """Active contracts valid on the day whose supplier is known in SAP (by VAT): (contract, LIFNR)."""
    out = []
    for c in ref.contracts:
        start = date.fromisoformat(c["term"]["startDate"])
        end = date.fromisoformat(c["term"]["endDate"])
        lifnr = ref.lifnr_by_vat.get(c["supplier"].get("vatNumber", ""))
        if (
            c["status"] == "Active"
            and not c.get("isDeleted")
            and start <= day <= end
            and lifnr
            and c["lineItems"]
        ):
            out.append((c, lifnr))
    return out


def po_line(
    ebeln: str,
    ebelp: int,
    bukrs: str,
    kostl: str,
    lifnr: str,
    bedat: date,
    aedat: date,
    matkl: str,
    txz01: str,
    meins: str,
    menge: Decimal,
    netpr: Decimal,
    waers: str,
    konnr: str,
) -> dict[str, str]:
    peinh = 1
    netwr = money(menge * netpr / peinh)
    return {
        "EBELN": ebeln, "EBELP": f"{ebelp:05d}", "BUKRS": bukrs, "LIFNR": lifnr,
        "BEDAT": bedat.strftime("%Y%m%d"), "MATKL": matkl, "TXZ01": txz01,
        "MENGE": sap_num(money(menge, "0.001")), "MEINS": meins, "NETPR": sap_num(netpr),
        "PEINH": str(peinh), "NETWR": sap_num(netwr), "WAERS": waers, "KOSTL": kostl,
        "KONNR": konnr, "LOEKZ": "", "AEDAT": aedat.strftime("%Y%m%d"),
    }  # fmt: skip


def build_po_items(
    ref: Reference, day: date, rng: random.Random, scale: int
) -> list[dict[str, str]]:
    on_contract = contract_lines(ref, day)
    n_lines = BASE_LINES * scale
    rows: list[dict[str, str]] = []
    po_seq = 0
    prefix = doc_prefix(day)
    while len(rows) < n_lines:
        po_seq += 1
        ebeln = f"46{prefix}{po_seq:05d}"
        late = rng.random() < 0.03  # PO entered 3 days ago, delivered only today
        bedat = day - timedelta(days=3) if late else day
        kostl, bukrs = rng.choice(ref.cost_centers)
        use_contract = on_contract and rng.random() < 0.7
        if use_contract:
            contract, lifnr = rng.choice(on_contract)
        else:
            lifnr = rng.choice(ref.lifnrs)
        for ebelp in range(10, 10 * rng.randint(1, 4) + 1, 10):
            if use_contract:
                item = rng.choice(contract["lineItems"])
                variance = Decimal(
                    str(rng.choice([0, 0, 0, 0.03, -0.02, 0.08]))
                )  # some price variance
                netpr = money(Decimal(str(item["unitPrice"])) * (1 + variance))
                matkl, txz01, meins = (
                    item["materialGroup"],
                    item["description"],
                    item["uom"],
                )
                waers, konnr = contract["value"]["currency"], contract["contractId"]
            else:  # maverick spend: no contract reference
                matkl, txz01, meins, price = rng.choice(ref.items)
                netpr = money(
                    parse_sap_num(price) * Decimal(str(rng.uniform(0.9, 1.15)))
                )
                waers, konnr = rng.choice(["EUR"] * 4 + ["USD", "CHF", "GBP"]), ""
            menge = parse_sap_num(
                rng.choice(ref.qty_by_group.get(matkl) or ["1"])
            )  # history-like sizes
            rows.append(po_line(ebeln, ebelp, bukrs, kostl, lifnr, bedat, day,
                                matkl, txz01, meins, menge, netpr, waers, konnr))  # fmt: skip

    # changes to older lines: new quantity (NETWR recomputed), newer change date; one is deleted
    for i, old in enumerate(
        rng.sample(ref.po_rows, k=min(5 * scale, len(ref.po_rows)))
    ):
        changed = dict(old)
        menge = money(
            parse_sap_num(old["MENGE"]) * Decimal(str(rng.choice([0.5, 0.8, 1.2]))), "1"
        )
        netpr, peinh = parse_sap_num(old["NETPR"]), int(old["PEINH"] or 1)
        changed["MENGE"] = sap_num(money(menge, "0.001"))
        changed["NETWR"] = sap_num(money(menge * netpr / peinh))
        changed["AEDAT"] = day.strftime("%Y%m%d")
        if i == 0:
            changed["LOEKZ"] = "L"
        rows.append(changed)

    rows.append(dict(rows[0]))  # an exact duplicate row: staging must dedupe it
    return rows


def build_invoices(
    po_rows: list[dict[str, str]], ref: Reference, day: date, rng: random.Random
) -> list[dict]:
    prefix = doc_prefix(day)
    new_lines = [
        r for r in po_rows if r["EBELN"].startswith("46" + prefix) and r["LOEKZ"] == ""
    ]
    pos = sorted({r["EBELN"] for r in new_lines})
    invoiced = {
        po for po in pos if rng.random() < 0.6
    }  # about 60 % of POs are invoiced the same day
    by_po: dict[str, list[dict[str, str]]] = {}
    for r in new_lines:
        if r["EBELN"] in invoiced and r not in by_po.setdefault(
            r["EBELN"], []
        ):  # duplicate row: invoiced once
            by_po[r["EBELN"]].append(r)
    invoices = []
    for doc_seq, (ebeln, lines) in enumerate(sorted(by_po.items()), start=1):
        belnr = f"52{prefix}{doc_seq:05d}"
        for buzei, r in enumerate(lines, start=1):
            netwr = parse_sap_num(r["NETWR"])
            variance = Decimal(str(rng.choice([0, 0, 0, 0, 0.02, -0.01, 0.05])))
            invoices.append({
                "BELNR": belnr, "GJAHR": day.year, "BUZEI": buzei,
                "BLDAT": day - timedelta(days=1), "BUDAT": day, "CPUDT": day,
                "LIFNR": r["LIFNR"], "EBELN": ebeln, "EBELP": r["EBELP"],
                "MENGE": float(parse_sap_num(r["MENGE"])), "WRBTR": float(money(netwr * (1 + variance))),
                "WAERS": r["WAERS"], "SHKZG": "S", "XBLNR": f"INV-{rng.randint(10000, 99999)}", "STBLG": None,
            })  # fmt: skip
    if invoices:  # one credit note for part of the first invoice line
        first = invoices[0]
        invoices.append({**first, "BELNR": f"52{prefix}99999", "BUZEI": 1, "SHKZG": "H",
                         "WRBTR": float(money(Decimal(str(first["WRBTR"])) * Decimal("0.1"))),
                         "XBLNR": f"CN-{rng.randint(10000, 99999)}"})  # fmt: skip
    return invoices


def build_suppliers(ref: Reference, day: date, rng: random.Random) -> bytes:
    src_root = ref.supplier_tree.getroot()
    idocs = list(src_root.findall("IDOC"))
    out_root = ET.Element(src_root.tag, src_root.attrib)
    for seq, idoc in enumerate(rng.sample(idocs, k=2), start=1):
        new = copy.deepcopy(idoc)
        dc = new.find("EDI_DC40")
        seg = new.find("E1LFA1M")
        if dc is None or seg is None:
            raise ValueError("unexpected CREMAS layout")
        dc.find("DOCNUM").text = f"{day:%Y%m%d}{seq:08d}"  # type: ignore[union-attr]
        dc.find("CREDAT").text = f"{day:%Y%m%d}"  # type: ignore[union-attr]
        city = seg.find("ORT01")
        if city is not None:
            city.text = rng.choice([c for c in CITIES if c != city.text])
        seg.find("UPDAT").text = f"{day:%Y%m%d}"  # type: ignore[union-attr]
        out_root.append(new)
    ET.indent(out_root, space="  ")
    return (
        b'<?xml version="1.0" encoding="UTF-8"?>\n'
        + ET.tostring(out_root, encoding="utf-8")
        + b"\n"
    )


def build_fx(ref: Reference, day: date, rng: random.Random) -> bytes:
    root = ET.Element("Envelope", {"sender": ref.fx_sender, "subject": ref.fx_subject})
    cube = ET.SubElement(root, "Cube", {"time": f"{day:%Y-%m}"})
    months = (
        (day.year - 2026) * 12 + day.month - 10
    )  # months after the last initial month (2026-10)
    for currency, rate in ref.fx_last.items():
        drift = Decimal(1)
        for _ in range(max(months, 1)):
            drift *= Decimal(str(1 + rng.uniform(-0.01, 0.01)))
        ET.SubElement(
            cube,
            "Cube",
            {
                "currency": currency,
                "rate": str(money(rate * drift, "0.0001")),
                "rateType": "M",
            },
        )
    ET.indent(root, space="  ")
    return (
        b'<?xml version="1.0" encoding="UTF-8"?>\n'
        + ET.tostring(root, encoding="utf-8")
        + b"\n"
    )


def build_contracts(ref: Reference, day: date, rng: random.Random) -> bytes:
    stamp = f"{day.isoformat()}T09:00:00Z"
    template = rng.choice([c for c in ref.contracts if c["status"] == "Active"])
    new = copy.deepcopy(template)
    new["contractId"] = f"CW2{doc_prefix(day)}001"
    new["term"]["signedDate"] = (day - timedelta(days=5)).isoformat()
    new["term"]["startDate"] = day.isoformat()
    new["term"]["endDate"] = (day + timedelta(days=730)).isoformat()
    new["lastStatusChangeAt"] = stamp
    new["amendments"] = []
    out = [new]
    drafts = [c for c in ref.contracts if c["status"] == "Draft"]
    if drafts:
        activated = copy.deepcopy(rng.choice(drafts))
        activated["status"] = "Active"
        activated["lastStatusChangeAt"] = stamp
        out.append(activated)
    return (
        json.dumps({"contracts": out, "count": len(out)}, indent=2, ensure_ascii=False)
        + "\n"
    ).encode()


def po_csv(rows: list[dict[str, str]]) -> bytes:
    buf = io.StringIO()
    writer = csv.DictWriter(
        buf, fieldnames=PO_HEADER, delimiter=";", lineterminator="\n"
    )
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue().encode("utf-8")


def invoices_parquet(rows: list[dict]) -> bytes:
    import pyarrow as pa  # only needed here; the rest runs on the standard library
    import pyarrow.parquet as pq

    schema = pa.schema(
        [
            ("BELNR", pa.string()),
            ("GJAHR", pa.int32()),
            ("BUZEI", pa.int32()),
            ("BLDAT", pa.date32()),
            ("BUDAT", pa.date32()),
            ("CPUDT", pa.date32()),
            ("LIFNR", pa.string()),
            ("EBELN", pa.string()),
            ("EBELP", pa.string()),
            ("MENGE", pa.float64()),
            ("WRBTR", pa.float64()),
            ("WAERS", pa.string()),
            ("SHKZG", pa.string()),
            ("XBLNR", pa.string()),
            ("STBLG", pa.string()),
        ]
    )  # fmt: skip  -- same schema as the initial RSEG file
    buf = pa.BufferOutputStream()
    pq.write_table(pa.Table.from_pylist(rows, schema=schema), buf, compression="snappy")
    return buf.getvalue().to_pybytes()


def build_delivery(ref: Reference, day: date, scale: int = 1) -> dict[str, bytes]:
    """All files of one delivery: {path under the output folder: bytes}."""
    rng = random.Random(f"{day.isoformat()}-{scale}")
    d = f"{day:%Y%m%d}"
    po_rows = build_po_items(ref, day, rng, scale)
    return {
        f"sap/po_items/sap_po_items_ekpo_{d}.csv": po_csv(po_rows),
        f"sap/invoices/sap_invoices_rseg_{d}.parquet": invoices_parquet(
            build_invoices(po_rows, ref, day, rng)
        ),
        f"sap/suppliers/sap_suppliers_cremas_{d}.xml": build_suppliers(ref, day, rng),
        f"sap/fx_rates/sap_fx_rates_tcurr_{d}.xml": build_fx(ref, day, rng),
        f"ariba_contracts/contracts/ariba_contracts_{d}.json": build_contracts(
            ref, day, rng
        ),
    }


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--date", required=True, help="first delivery date, YYYYMMDD")
    p.add_argument(
        "--days", type=int, default=1, help="number of consecutive delivery days"
    )
    p.add_argument(
        "--scale",
        type=int,
        default=1,
        help=f"multiplier for the {BASE_LINES} new PO lines a day",
    )
    p.add_argument("--out", type=Path, default=ROOT / "data" / "generated")
    args = p.parse_args(argv)

    first = datetime.strptime(args.date, "%Y%m%d").date()
    ref = load_reference()
    for i in range(args.days):
        day = first + timedelta(days=i)
        for rel, content in build_delivery(ref, day, args.scale).items():
            target = args.out / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        print(f"delivery {day:%Y-%m-%d}: 5 files in {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

"""Mock risk vendor feed: send supplier risk events to Event Hubs, in three payload versions.

The vendor changed its payload twice, and old senders still run, so all three arrive mixed:

  v1  {"schemaVersion": 1, "supplierVat": "...", "riskScore": 72, "eventType": "NEWS",
       "occurredAt": "2026-11-01T10:00:00Z"}
  v2  {"schema_version": 2, "supplier": {"vat": "..."}, "score": 72, "category": "NEWS",
       "ts": 1793527200000}                                   # renamed fields, epoch milliseconds
  v3  {"version": "3", "eventId": "...", "supplier": {"vatNumber": "...", "name": "..."},
       "risk": {"score": 72, "level": "HIGH"}, "eventType": "NEWS",
       "eventTime": "2026-11-01T10:00:00Z", "source": "RiskCo"}  # added id, level, name, source

Snowflake (STREAM.MERGE_RISK_EVENTS) unifies them into one shape. Only v3 has an event id, so a
resent v1/v2 event is recognised by its content. Suppliers come from the SAP supplier file (by VAT).

Usage:
  python scripts/send_risk_events.py --count 100 --dry-run            # print, send nothing
  python scripts/send_risk_events.py --count 100 --namespace <ns>.servicebus.windows.net
  python scripts/send_risk_events.py --count 20 --duplicates 5 ...    # resend 5 events (dedupe test)
Login: Entra ID (DefaultAzureCredential: az login locally, OIDC in CI); needs Event Hubs Data Sender.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import uuid
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta
from pathlib import Path

SUPPLIERS = (
    Path(__file__).resolve().parent.parent / "data" / "initial" / "sap" / "suppliers"
)
EVENT_TYPES = ["NEWS", "SANCTIONS", "FINANCIAL", "CYBER", "ESG", "LEGAL"]
HUB = "risk-events"


def suppliers() -> list[tuple[str, str]]:
    """(VAT number, name) of the SAP suppliers that have a VAT number."""
    root = ET.parse(next(SUPPLIERS.glob("*.xml"))).getroot()
    out = {}
    for seg in root.iter("E1LFA1M"):
        vat = (seg.findtext("STCEG") or "").strip()
        if vat:
            out.setdefault(vat, (seg.findtext("NAME1") or "").strip())
    return sorted(out.items())


def version_of(e: dict) -> str:
    """The payload version, wherever this version keeps it."""
    return str(e.get("schemaVersion", e.get("schema_version", e.get("version"))))


def level(score: int) -> str:
    return "HIGH" if score >= 70 else "MEDIUM" if score >= 40 else "LOW"


def event(
    version: int, vat: str, name: str, score: int, kind: str, when: datetime
) -> dict:
    iso = when.strftime("%Y-%m-%dT%H:%M:%SZ")
    if version == 1:
        return {
            "schemaVersion": 1,
            "supplierVat": vat,
            "riskScore": score,
            "eventType": kind,
            "occurredAt": iso,
        }
    if version == 2:
        return {"schema_version": 2, "supplier": {"vat": vat}, "score": score, "category": kind,
                "ts": int(when.timestamp() * 1000)}  # fmt: skip
    return {"version": "3", "eventId": str(uuid.uuid4()), "supplier": {"vatNumber": vat, "name": name},
            "risk": {"score": score, "level": level(score)}, "eventType": kind, "eventTime": iso,
            "source": "RiskCo Intelligence (fictional)"}  # fmt: skip


def build(count: int, seed: int, now: datetime) -> list[dict]:
    rng = random.Random(seed)
    pool = suppliers()
    events = []
    for i in range(count):
        vat, name = rng.choice(pool)
        when = now - timedelta(minutes=count - i)  # in time order, one a minute
        events.append(
            event(
                rng.choice([1, 2, 3]),
                vat,
                name,
                rng.randint(5, 99),
                rng.choice(EVENT_TYPES),
                when,
            )
        )
    return events


def send(namespace: str, events: list[dict]) -> None:
    from azure.eventhub import EventData, EventHubProducerClient
    from azure.identity import DefaultAzureCredential

    producer = EventHubProducerClient(
        namespace, HUB, credential=DefaultAzureCredential()
    )
    with producer:
        batch = producer.create_batch()
        for e in events:
            data = EventData(json.dumps(e))
            try:
                batch.add(data)
            except ValueError:  # batch full: send it and start a new one
                producer.send_batch(batch)
                batch = producer.create_batch()
                batch.add(data)
        producer.send_batch(batch)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--count", type=int, default=100)
    ap.add_argument(
        "--duplicates",
        type=int,
        default=0,
        help="resend this many of the events (dedupe test)",
    )
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--namespace", help="<namespace>.servicebus.windows.net")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    events = build(args.count, args.seed, datetime.now(UTC).replace(microsecond=0))
    # exact resends, as an at-least-once sender would do
    events += events[: args.duplicates]
    by_version = {
        v: sum(1 for e in events if version_of(e) == v) for v in ("1", "2", "3")
    }
    print(f"{len(events)} events ({args.duplicates} resent), by version: {by_version}")
    if args.dry_run or not args.namespace:
        for e in events[:3]:
            print(json.dumps(e))
        print("dry run: nothing sent")
        return 0
    send(args.namespace, events)
    print(f"sent to {args.namespace}/{HUB}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

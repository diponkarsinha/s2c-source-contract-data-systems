import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from send_risk_events import build, event, level, suppliers, version_of

WHEN = datetime(2026, 11, 1, 10, 0, tzinfo=UTC)

# The contract the Snowflake procedure relies on: where each version keeps the same fact.
CONTRACT = {
    1: {
        "vat": ("supplierVat",),
        "score": ("riskScore",),
        "type": ("eventType",),
        "time": ("occurredAt",),
    },
    2: {
        "vat": ("supplier", "vat"),
        "score": ("score",),
        "type": ("category",),
        "time": ("ts",),
    },
    3: {
        "vat": ("supplier", "vatNumber"),
        "score": ("risk", "score"),
        "type": ("eventType",),
        "time": ("eventTime",),
    },
}


def get(d, path):
    for key in path:
        d = d[key]
    return d


def test_every_version_carries_the_same_facts_where_the_contract_says():
    for version, paths in CONTRACT.items():
        e = event(version, "DE123", "Acme GmbH", 72, "NEWS", WHEN)
        assert get(e, paths["vat"]) == "DE123"
        assert get(e, paths["score"]) == 72
        assert get(e, paths["type"]) == "NEWS"
        assert get(e, paths["time"]) in ("2026-11-01T10:00:00Z", 1793527200000)


def test_only_v3_has_an_event_id_and_a_level():
    assert "eventId" in event(3, "DE1", "A", 80, "NEWS", WHEN)
    assert level(80) == "HIGH" and level(40) == "MEDIUM" and level(39) == "LOW"
    for version in (1, 2):
        assert "eventId" not in event(version, "DE1", "A", 80, "NEWS", WHEN)


def test_build_mixes_versions_and_uses_real_suppliers():
    events = build(60, seed=1, now=WHEN)
    vats = {v for v, _ in suppliers()}
    versions = {version_of(e) for e in events}
    assert versions == {"1", "2", "3"}
    assert all(get(e, CONTRACT[int(version_of(e))]["vat"]) in vats for e in events)

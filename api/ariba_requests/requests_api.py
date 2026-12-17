"""Paging logic of the mock Ariba requests API (no Azure imports, so pytest runs it locally).

GET /api/requests?page=n returns the same envelope the Ariba request files use:
{"result": [...up to 100 rows...], "meta": {"page", "page_size", "total", "next_page"}}
A page past the end returns "result": [] so a client can page "until an empty page".
"""

from __future__ import annotations

import json
from pathlib import Path

PAGE_SIZE = 100
DATA_DIR = Path(__file__).resolve().parent / "data"


def load_rows(data_dir: Path = DATA_DIR) -> list[dict]:
    """All request rows from the page files, in page order, without duplicates by request_id."""
    rows: list[dict] = []
    seen: set[str] = set()
    for path in sorted(data_dir.glob("*.json")):
        for row in json.loads(path.read_text(encoding="utf-8"))["result"]:
            if row["request_id"] not in seen:
                seen.add(row["request_id"])
                rows.append(row)
    return rows


def parse_page(raw: str | None) -> int:
    """page defaults to 1; anything that is not a whole number >= 1 is a client error."""
    if raw is None or raw == "":
        return 1
    if not raw.isdigit() or int(raw) < 1:
        raise ValueError(f"page must be a whole number >= 1, got {raw!r}")
    return int(raw)


def get_page(rows: list[dict], page: int, page_size: int = PAGE_SIZE) -> dict:
    start = (page - 1) * page_size
    chunk = rows[start : start + page_size]
    has_next = start + page_size < len(rows)
    return {
        "result": chunk,
        "meta": {
            "page": page,
            "page_size": page_size,
            "total": len(rows),
            "next_page": page + 1 if has_next else None,
        },
    }

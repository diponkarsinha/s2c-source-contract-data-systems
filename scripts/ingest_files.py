"""Deliver changed data files to the lake's landing zone.

A push to main (or a manual run) is a delivery. Each data file goes to
landing/<system>/<table>/<YYYY>/<MM>/<DD>/<file>, the date taken from the
8-digit date in the file name. After all files of a date are uploaded,
landing/_deliveries/<YYYY>/<MM>/<DD>/_SUCCESS is written last, with a
manifest (file list and sizes) so the pipeline can check completeness.

With DELIVER_DIR set (e.g. data/generated), every file in that folder is sent
instead of the files changed in git: that is how generated daily deltas go out.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

WATCHED_FOLDERS = ("data/incoming/", "data/initial/", "data/generated/")
DATA_TYPES = (".csv", ".json", ".ndjson", ".xml", ".parquet", ".xlsx")
DATE_IN_NAME = re.compile(r"(20\d{2})(\d{2})(\d{2})")


def folder_files(folder: str) -> list[str]:
    """Every file under a folder (generated deliveries are not in git)."""
    return sorted(p.as_posix() for p in Path(folder).rglob("*") if p.is_file())


def changed_files(before: str, after: str, force_all: bool) -> list[str]:
    """Files added or modified in the push (all files on a first run or a forced run)."""
    if force_all or not before or set(before) == {"0"}:
        cmd = ["git", "ls-tree", "-r", "--name-only", after]
    else:
        cmd = ["git", "diff", "--name-only", "--diff-filter=AM", before, after]
    result = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return [line for line in result.stdout.splitlines() if line]


def landing_path(repo_path: str) -> tuple[str, str]:
    """Map data/<initial|incoming>/<system>/<table>/<file> to (date, landing path)."""
    parts = repo_path.split("/")
    if len(parts) != 5:
        raise ValueError(f"expected data/<folder>/<system>/<table>/<file>: {repo_path}")
    _, _, system, table, name = parts
    match = DATE_IN_NAME.search(name)
    if not match:
        raise ValueError(f"no YYYYMMDD date in file name: {repo_path}")
    yyyy, mm, dd = match.groups()
    return f"{yyyy}/{mm}/{dd}", f"{system}/{table}/{yyyy}/{mm}/{dd}/{name}"


def plan(files: list[str]) -> dict[str, list[tuple[str, str]]]:
    """Group the data files by delivery date: {date: [(repo path, landing path)]}."""
    by_date: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for f in files:
        if f.startswith(WATCHED_FOLDERS) and f.lower().endswith(DATA_TYPES):
            date, dest = landing_path(f)
            by_date[date].append((f, dest))
    return dict(sorted(by_date.items()))


def azcopy(src: str, url: str) -> None:
    subprocess.run(
        [
            "azcopy",
            "copy",
            src,
            url,
            "--overwrite=true",
            "--put-md5",
            "--log-level=WARNING",
        ],
        check=True,
    )


def main() -> int:
    before = os.environ.get("BEFORE_SHA", "")
    after = os.environ.get("AFTER_SHA", "HEAD")
    force_all = os.environ.get("FORCE_ALL", "false").lower() == "true"
    lake = os.environ.get("LAKE_ACCOUNT", "")
    deliver_dir = os.environ.get(
        "DELIVER_DIR", ""
    )  # e.g. data/generated: send that folder, not the git diff

    files = (
        folder_files(deliver_dir)
        if deliver_dir
        else changed_files(before, after, force_all)
    )
    deliveries = plan(files)
    if not deliveries:
        print("No new data files in this push. Nothing to upload.")
        return 0

    base = f"https://{lake}.blob.core.windows.net/landing" if lake else ""
    for date, items in deliveries.items():
        print(f"delivery {date}: {len(items)} file(s)")
        manifest = []
        for src, dest in items:
            print(f"  {src} -> landing/{dest}")
            manifest.append({"path": dest, "bytes": Path(src).stat().st_size})
            if base:
                azcopy(src, f"{base}/{dest}")
        marker = Path("_SUCCESS")
        marker.write_text(json.dumps({"date": date, "files": manifest}, indent=2))
        if base:
            azcopy(str(marker), f"{base}/_deliveries/{date}/_SUCCESS")  # written last
        print(f"  _SUCCESS -> landing/_deliveries/{date}/_SUCCESS")
    if not base:
        print("LAKE_ACCOUNT not set: dry run, nothing uploaded.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

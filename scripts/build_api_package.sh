#!/usr/bin/env bash
# Build the zip for the mock Ariba requests API (Azure Functions, Python 3.12, Linux).
# The packages are installed here (no remote build), so the zip is the exact thing that runs.
# Usage: scripts/build_api_package.sh [out.zip]     (default: build/ariba_api.zip)
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$(realpath -m "${1:-$ROOT/build/ariba_api.zip}")" # absolute: the zip step runs inside the stage folder
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

cp "$ROOT"/api/ariba_requests/{function_app.py,requests_api.py,host.json,requirements.txt} "$STAGE/"
mkdir -p "$STAGE/data"
cp "$ROOT"/data/initial/ariba_sourcing/requests/*.json "$STAGE/data/"

python -m pip install --quiet --only-binary=:all: \
  --platform manylinux2014_x86_64 --python-version 3.12 --implementation cp \
  --target "$STAGE/.python_packages/lib/site-packages" -r "$STAGE/requirements.txt"

mkdir -p "$(dirname "$OUT")"
rm -f "$OUT"
(cd "$STAGE" && python -m zipfile -c "$OUT" .)
echo "built $OUT ($(du -h "$OUT" | cut -f1))"

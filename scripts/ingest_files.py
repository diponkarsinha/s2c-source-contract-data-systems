"""G4 (thin): list the data files that changed in a push.
Upload to Azure comes later, in P1."""
import os
import subprocess
import sys

# Only these folders and file types count as "data deliveries"
WATCHED_FOLDERS = ("data/incoming/", "data/initial/")
DATA_TYPES = (".csv", ".json", ".ndjson", ".xml", ".parquet", ".xlsx")


def changed_files(before, after):
    """Ask Git which files changed between two commits."""
    if not before or set(before) == {"0"}:
        # No 'before' (first run or local test): take every file in the commit
        cmd = ["git", "ls-tree", "-r", "--name-only", after]
    else:
        # Normal push: only files Added (A) or Modified (M)
        cmd = ["git", "diff", "--name-only", "--diff-filter=AM", before, after]
    result = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return [line for line in result.stdout.splitlines() if line]


def main():
    before = os.environ.get("BEFORE_SHA", "")   # commit before the push
    after = os.environ.get("AFTER_SHA", "HEAD")  # commit after the push

    files = [
        f for f in changed_files(before, after)
        if f.startswith(WATCHED_FOLDERS) and f.lower().endswith(DATA_TYPES)
    ]

    if not files:
        print("No new data files in this push. Nothing to upload.")
        return 0

    print(f"{len(files)} data file(s) to upload:")
    for f in files:
        print("  -", f)
    return 0


if __name__ == "__main__":
    sys.exit(main())
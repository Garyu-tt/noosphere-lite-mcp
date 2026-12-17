#!/usr/bin/env bash
# Replay the pinned offline memory acceptance from an empty temporary checkout.
# Usage: bash benchmarks/ns3a/replay_memory_acceptance.sh [/path/to/python3]
# No staging, credentials or hosted CI are used.
set -euo pipefail
python_bin=${1:-python3}
python_bin=$(command -v -- "$python_bin")
if [[ "$python_bin" != /* ]]; then python_bin="$PWD/$python_bin"; fi
"$python_bin" - <<'PY'
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

with tempfile.TemporaryDirectory() as d, closing(sqlite3.connect(":memory:")) as db:
    missing = (Path(d) / "absent.db").as_uri() + "?mode=ro"
    try:
        db.execute("ATTACH DATABASE ? AS readonly_probe", (missing,))
    except sqlite3.OperationalError as exc:
        if getattr(exc, "sqlite_errorcode", None) != sqlite3.SQLITE_CANTOPEN:
            raise
    else:
        raise SystemExit("SQLite did not enforce URI read-only mode for ATTACH")
    present = (Path(d) / "present.db").as_uri()
    db.execute("ATTACH DATABASE ? AS writable_probe", (present + "?mode=rwc",))
    db.execute("CREATE TABLE writable_probe.probe (id INTEGER)")
    db.execute("DETACH DATABASE writable_probe")
    db.execute("ATTACH DATABASE ? AS readonly_probe", (present + "?mode=ro",))
    if db.execute("SELECT count(*) FROM readonly_probe.probe").fetchone() != (0,):
        raise SystemExit("SQLite ATTACH URI preflight returned unexpected data")
    try:
        db.execute("INSERT INTO readonly_probe.probe VALUES (1)")
    except sqlite3.OperationalError as exc:
        if getattr(exc, "sqlite_errorcode", None) != sqlite3.SQLITE_READONLY:
            raise
    else:
        raise SystemExit("SQLite ATTACH URI read-only database accepted a write")
print("SQLite ATTACH URI preflight OK:", sqlite3.sqlite_version, flush=True)
PY
r07=f5c9bb71545d5b776967145a5855a2a849c447e3
r08=d2c16d5f6cd2079d1e009d64adc0d8f5e780beea
r09=5b085fb1984a9542df68d07ae30e58f4cf305a94
expected_tree=8d2fde8d641b53f8b057087adeac8b04dca30cd7
checkout=$(mktemp -d)
trap 'rm -rf -- "$checkout"' EXIT
git -C "$checkout" init -q
git -C "$checkout" config core.hooksPath /dev/null
git -C "$checkout" fetch -q --no-tags https://github.com/Garyu-tt/noosphere-lite-mcp.git "$r07" "$r08" "$r09"
cd "$checkout"
"$python_bin" --version
git checkout -q --detach "$r07"
printf 'R07: %s\n' "$(git rev-parse HEAD)"
PYTHONPATH=. "$python_bin" -m unittest discover -s tests -q
git checkout -q --detach "$r08"
git -c user.name=NS3-A-Replay -c user.email=ns3-replay@example.invalid \
    merge -q --no-commit --no-ff "$r09"
actual_tree=$(git write-tree)
printf 'R08: %s\nR09: %s\nMerge tree: %s\n' "$r08" "$r09" "$actual_tree"
if [[ "$actual_tree" != "$expected_tree" ]]; then
    printf 'Expected tree %s; refusing to run on a different tree.\n' "$expected_tree" >&2
    exit 1
fi
PYTHONPATH=. "$python_bin" -m unittest discover -s tests -q
for test in department_journal_acceptance journal_review_acceptance \
    source_metadata_acceptance publication_acceptance; do
    PYTHONPATH=. "$python_bin" "benchmarks/ns3b/$test.py"
done
PYTHONPATH=. "$python_bin" benchmarks/ns3a/dreamer_restore_acceptance.py

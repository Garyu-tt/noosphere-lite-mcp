"""Protocol checks for R06 ranking over offline R09 test data.

Access and freshness callbacks are trusted fixture inputs, not a production
authorization service. No changes to the MCP server or Router internals.
"""
from contextlib import closing
from pathlib import Path
import sqlite3

from benchmarks.ns3b.migration_fixture import FixtureError, _check_manifest, _cold, _generation
from noosphere_lite.curation_v3 import size
from noosphere_lite.router_v3 import retrieve
from noosphere_lite.vault import VaultError

MAX_VISIBLE = 64
MAX_BODY_BYTES = 256 * 1024
PARTIAL_BYTES = size({"partial": False}) - size({}) + 1


def candidate(record_id, project, source, body):
    """Minimal equivalent hot/cold Router row for synthetic parity checks."""
    return dict(id=record_id, title=record_id, body=body, source=source,
                kind="fact", tags=["project:" + project])


def _current_generation(root):
    try:
        return (root / "CURRENT").read_text(encoding="ascii").strip()
    except (OSError, UnicodeError) as exc:
        raise FixtureError("no published generation") from exc


def retrieve_cold(root, key_path, project, question, *, allowed, current, now,
                  views=None, max_views=3, limit=32, max_bytes=8000):
    """Run one pinned synthetic generation; unread authorized objects set partial."""
    root = Path(root)
    return _retrieve_generation(root, _current_generation(root), key_path, project, question,
                                allowed=allowed, current=current, now=now, views=views,
                                max_views=max_views, limit=limit, max_bytes=max_bytes)


def _retrieve_generation(root, generation, key_path, project, question, *,
                         allowed, current, now, views, max_views, limit, max_bytes):
    if type(max_bytes) is not int or not 1000 + PARTIAL_BYTES <= max_bytes <= 40000:
        raise FixtureError("invalid Router fixture envelope budget")
    path = _generation(root, generation)
    files = _check_manifest(path, full=False)
    index = _cold(path, key_path, files)
    visible = {}
    with closing(sqlite3.connect((path / "catalog.sqlite3").absolute().as_uri() + "?mode=ro",
                                 uri=True)) as con:
        for record_id, source, version, pointer in con.execute(
            "SELECT id,source,logical_version,cold_row FROM node WHERE department=? ORDER BY id",
            (project,),
        ):
            if not allowed(record_id) or not current(record_id, version):
                continue
            if len(visible) >= MAX_VISIBLE:
                raise FixtureError("visible Router fixture capacity exceeded")
            visible[record_id] = (source, pointer)
        # Limit the edge work to authorized endpoints. No hidden candidate enters ranking.
        edges = []
        if visible:
            marks = ",".join("?" for _ in visible)
            values = tuple(visible)
            edges = con.execute(
                f"SELECT src,dst,relation FROM edge WHERE src IN ({marks}) AND dst IN ({marks})",
                values + values,
            ).fetchall()

    bodies = {}
    rows = []
    remaining = MAX_BODY_BYTES
    partial = False
    with index.vault._lock():
        metadata = index._load()
        for record_id, (source, pointer) in visible.items():
            entry = metadata.get(pointer)
            if entry is None or entry["project"] != project or entry["source"] != source:
                partial = True
                continue
            object_id = entry["object_id"]
            if object_id not in bodies:
                declared = entry["bytes"]
                if type(declared) is not int or not 1 <= declared <= remaining:
                    raise FixtureError("authorized body budget exceeded")
                try:
                    body = index._read(project, object_id)
                    if len(body) != declared:
                        raise VaultError("catalog body length mismatch")
                    bodies[object_id] = body.decode()
                    remaining -= len(body)
                except (VaultError, UnicodeError):
                    bodies[object_id] = None
            if bodies[object_id] is None:
                partial = True
                continue
            rows.append(candidate(record_id, project, source, bodies[object_id]))
    readable = {row["id"] for row in rows}
    response = retrieve(rows, [e for e in edges if e[0] in readable and e[1] in readable],
                        project, question, views=views, max_views=max_views, limit=limit,
                        max_bytes=max_bytes - PARTIAL_BYTES, now=now)
    response["partial"] = partial
    return response

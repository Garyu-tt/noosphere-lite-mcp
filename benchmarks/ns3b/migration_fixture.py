"""Offline R09 fixture: persist logical-to-cold references without a hot journal.

Non-production, single-writer fixture. SQLite metadata and the SHA-256 manifest
are not an authorization boundary and must not be used for operator data.
"""
import base64
from contextlib import closing
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import sqlite3

from noosphere_lite.cold_index_v3 import ColdIndex, DirectoryObjects
from noosphere_lite.vault import MemoryVault, _atomic_write, _private_dir


class FixtureError(Exception):
    pass


@dataclass(frozen=True)
class Node:
    id: str
    department: str
    source: str
    body: str
    version: int


def _digest(path):
    if path.is_symlink() or not path.is_file():
        raise FixtureError("missing or nonregular artifact")
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _cold(root, key_path):
    vault = MemoryVault(root / "primary", root / "mirror", key_path,
                        allow_same_device=True)
    return ColdIndex(vault, DirectoryObjects(root / "objects"))


def _generation(root, generation):
    if re.fullmatch(r"g[0-9]{6}", generation) is None:
        raise FixtureError("invalid generation name")
    return root / generation


def _check_manifest(path):
    try:
        if path.is_symlink() or not path.is_dir():
            raise FixtureError("missing or nonregular generation")
        manifest = json.loads((path / "manifest.json").read_bytes())
        files = manifest["sha256"]
        required = {"catalog.sqlite3", "primary/cold-index-v3.enc"}
        if (manifest["format"] != 1 or not required <= files.keys()
                or not any(name.startswith("objects/") for name in files)
                or set(files) != required | {name for name in files if re.fullmatch(
                    r"objects/[a-f0-9]{64}", name)}):
            raise FixtureError("invalid manifest inventory")
        if any(_digest(path / name) != wanted for name, wanted in files.items()):
            raise FixtureError("artifact checksum mismatch")
        return set(files)
    except (OSError, KeyError, TypeError, ValueError, AttributeError) as exc:
        raise FixtureError("invalid generation manifest") from exc


def build(root, generation, key_path, nodes, edges):
    """Build a new generation without creating, deleting or reading a hot journal."""
    root, key_path = Path(root), Path(key_path)
    _private_dir(root)
    path = _generation(root, generation)
    path.mkdir(mode=0o700)
    for name in ("primary", "mirror"):
        _private_dir(path / name)
    index = _cold(path, key_path)
    catalog = path / "catalog.sqlite3"
    files = set()
    with closing(sqlite3.connect(catalog)) as con:
        con.execute("PRAGMA foreign_keys=ON")
        with con:
            con.executescript("""
                CREATE TABLE node (
                    id TEXT PRIMARY KEY, department TEXT NOT NULL, source TEXT NOT NULL,
                    logical_version INTEGER NOT NULL, cold_row TEXT NOT NULL
                ) WITHOUT ROWID;
                CREATE INDEX department_id ON node(department, id);
                CREATE TABLE edge (
                    src TEXT NOT NULL REFERENCES node(id), dst TEXT NOT NULL REFERENCES node(id),
                    relation TEXT NOT NULL, PRIMARY KEY(src,dst,relation)
                ) WITHOUT ROWID;
            """)
            for node in nodes:
                previous = index.store(node.department, "synthetic fixture", node.body,
                                       source=node.source)
                con.execute("INSERT INTO node VALUES (?,?,?,?,?)",
                            (node.id, node.department, node.source, node.version, previous["id"]))
                files.add("objects/" + previous["object_id"])
            con.executemany("INSERT INTO edge VALUES (?,?,?)", edges)
    files.update(("catalog.sqlite3", "primary/cold-index-v3.enc"))
    expected = {name: _digest(path / name) for name in sorted(files)}
    _atomic_write(path / "manifest.json",
                  json.dumps({"format": 1, "sha256": expected}, sort_keys=True).encode())
    _check_manifest(path)


def publish(root, generation):
    root = Path(root)
    _check_manifest(_generation(root, generation))
    _atomic_write(root / "CURRENT", (generation + "\n").encode())


def read(root, key_path, department):
    root = Path(root)
    try:
        generation = (root / "CURRENT").read_text(encoding="ascii").strip()
    except (OSError, UnicodeError) as exc:
        raise FixtureError("no published generation") from exc
    path = _generation(root, generation)
    files = _check_manifest(path)
    index = _cold(path, key_path)
    with closing(sqlite3.connect((path / "catalog.sqlite3").absolute().as_uri() + "?mode=ro",
                                 uri=True)) as con:
        rows = con.execute(
            "SELECT id,source,logical_version,cold_row FROM node WHERE department=? ORDER BY id",
            (department,)).fetchall()
        edges = con.execute(
            """SELECT e.src,e.dst,e.relation FROM edge e
               JOIN node a ON a.id=e.src JOIN node b ON b.id=e.dst
               WHERE a.department=? AND b.department=? ORDER BY e.src,e.dst,e.relation""",
            (department, department)).fetchall()
    result = []
    for node_id, source, version, pointer in rows:
        offset, chunks = 0, []
        while offset is not None:
            row = index.fetch(department, pointer, offset, 40000)
            if row["source"] != source or "objects/" + row["object_id"] not in files:
                raise FixtureError("cold reference does not match the catalog")
            chunks.append(base64.b64decode(row["data_base64"], validate=True))
            offset = row["next_offset"]
        result.append(dict(id=node_id, source=source, version=version,
                           body=b"".join(chunks).decode()))
    return dict(generation=generation, records=result, edges=[list(e) for e in edges])

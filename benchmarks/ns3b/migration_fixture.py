"""Offline R09 fixture: persist logical-to-cold references without a hot journal.

Non-production, single-writer fixture. SQLite metadata and the SHA-256 manifest
are not an authorization boundary and must not be used for operator data.
"""
from contextlib import closing
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import sqlite3

from noosphere_lite.cold_index_v3 import ColdIndex, DirectoryObjects
from noosphere_lite.vault import MemoryVault, VaultError, _atomic_write, _private_dir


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


class _CheckedObjects(DirectoryObjects):
    def __init__(self, path, files):
        super().__init__(path)
        self.files = files

    def get(self, key, max_bytes):
        wanted = self.files.get("objects/" + key)
        if wanted is None:
            raise FixtureError("cold reference is absent from manifest")
        data = super().get(key, max_bytes)
        if hashlib.sha256(data).hexdigest() != wanted:
            raise FixtureError("object checksum mismatch")
        return data


def _cold(root, key_path, files=None):
    vault = MemoryVault(root / "primary", root / "mirror", key_path,
                        allow_same_device=True)
    directory = root / "objects"
    backend = DirectoryObjects(directory) if files is None else _CheckedObjects(directory, files)
    return ColdIndex(vault, backend)


def _generation(root, generation):
    if re.fullmatch(r"g[0-9]{6}", generation) is None:
        raise FixtureError("invalid generation name")
    return root / generation


def _check_manifest(path, *, full=True):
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
        selected = files if full else required
        if any(_digest(path / name) != files[name] for name in selected):
            raise FixtureError("artifact checksum mismatch")
        return files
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
    files = _check_manifest(path, full=False)
    index = _cold(path, key_path, files)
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
    result, bodies = [], {}
    with index.vault._lock():
        metadata = index._load()
        for node_id, source, version, pointer in rows:
            row = metadata.get(pointer)
            if row is None or row["project"] != department or row["source"] != source:
                raise FixtureError("cold reference does not match the catalog")
            object_id = row["object_id"]
            if object_id not in bodies:
                try:
                    bodies[object_id] = index._read(department, object_id).decode()
                except (VaultError, UnicodeError) as exc:
                    raise FixtureError("selected cold object failed verification") from exc
            result.append(dict(id=node_id, source=source, version=version,
                               body=bodies[object_id]))
    return dict(generation=generation, records=result, edges=[list(e) for e in edges])

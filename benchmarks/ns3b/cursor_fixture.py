"""Bounded, process-local cursor for the *synthetic* R09 Router fixture.

The opaque handle contains no IDs or policy state. Re-ranking is deliberate
here: it verifies current authorized data before a continuation and never
replays a cached result across an access-policy change. The caller supplies
an authenticated principal and current policy revision in a real adapter;
this fixture only accepts trusted test inputs. Not a production cursor.
"""
from collections import OrderedDict
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import secrets
import sqlite3

from benchmarks.ns3b.migration_fixture import FixtureError
from benchmarks.ns3b.router_fixture import _current_generation, _retrieve_generation
from noosphere_lite.curation_v3 import size

MAX_HANDLES = 128
PAGE_BYTES = size({"cursor": "0" * 32, "restart_required": False}) - size({}) + 1


@dataclass(frozen=True)
class _Continuation:
    scope: tuple
    generation: str
    receipt: str
    offset: int


def _restart(*, partial=False):
    return {"records": [], "links": [], "cursor": None, "restart_required": True,
            "partial": partial}


class CursorFixture:
    def __init__(self, root, key_path):
        self.root, self.key_path = Path(root), Path(key_path)
        self._handles = OrderedDict()

    def page(self, project, question, *, principal, policy_revision, allowed, current,
             now, page_size, cursor=None, views=None, max_views=3, limit=32, max_bytes=8000):
        """Page over the bounded Router result, not over the entire store.

        Its omission counters retain their existing query-budget meanings.
        Each directed link travels with its returned source record. A process
        restart or FIFO eviction invalidates the process-local handle.
        """
        if (type(page_size) is not int or not 1 <= page_size <= 50
                or type(max_bytes) is not int
                or not isinstance(principal, str) or not 1 <= len(principal) <= 128
                or type(policy_revision) is not int or policy_revision < 0):
            raise FixtureError("invalid cursor fixture scope or budget")
        options = tuple(views) if isinstance(views, (tuple, list)) else views
        scope = (principal, policy_revision, project, question, now, options,
                 max_views, limit, max_bytes, page_size)
        if cursor is None:
            generation, offset = _current_generation(self.root), 0
            saved = None
        else:
            if not isinstance(cursor, str) or len(cursor) != 32:
                return _restart()
            saved = self._handles.get(cursor)
            if saved is None or saved.scope != scope:
                return _restart()
            generation, offset = saved.generation, saved.offset
        try:
            response = _retrieve_generation(
                self.root, generation, self.key_path, project, question, allowed=allowed,
                current=current, now=now, views=options, max_views=max_views, limit=limit,
                max_bytes=max_bytes - PAGE_BYTES,
            )
        except (FixtureError, OSError, sqlite3.Error):
            if saved is None:
                raise
            return _restart()
        receipt = sha256(json.dumps(response, sort_keys=True, ensure_ascii=True,
                                     separators=(",", ":")).encode("ascii")).hexdigest()
        if saved is not None and (response["partial"] or receipt != saved.receipt):
            return _restart(partial=response["partial"])
        records = response["records"]
        page_end = offset + page_size
        page = records[offset:page_end]
        ids = {row["id"] for row in page}
        response["records"] = page
        response["links"] = [edge for edge in response["links"] if edge["from"] in ids]
        response.update(cursor=None, restart_required=False)
        # Partial results are useful but cannot seed stable pagination.
        if page_end < len(records) and not response["partial"]:
            handle = secrets.token_hex(16)
            self._handles[handle] = _Continuation(scope, generation, receipt, page_end)
            while len(self._handles) > MAX_HANDLES:
                self._handles.popitem(last=False)
            response["cursor"] = handle
        return response

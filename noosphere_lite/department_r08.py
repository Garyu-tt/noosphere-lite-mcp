"""Read-only Dreamer planning over a bounded, already authorized snapshot."""
from collections import defaultdict
from dataclasses import asdict
import re

from .consolidation_v3 import MAX_CANDIDATES, MAX_GROUP, MAX_INPUT, _digest, _scope
from .provenance_r08 import SourceRef

DEPARTMENT = re.compile(r"[a-z0-9][a-z0-9_-]{0,47}\Z")


def _records(records, project, department, refs):
    if not isinstance(department, str) or not DEPARTMENT.fullmatch(department):
        raise ValueError("invalid department")

    def scoped():
        for i, row in enumerate(records, 1):
            if i > MAX_INPUT:
                raise ValueError("input exceeds batch budget; paginate upstream")
            if "department:" + department in row.get("tags", ()):
                yield row

    result = {}
    for row in _scope(scoped(), project):
        ref = refs.get(row["id"])
        if not isinstance(ref, SourceRef) or ref.record_id != row["id"] or not ref.version or not ref.policy_version:
            raise ValueError("missing versioned source metadata")
        result[row["id"]] = row, ref
    return result


def _conflicts(rows):
    groups = defaultdict(list)
    for row, ref in rows.values():
        key = row.get("fact_key")
        if isinstance(key, str) and key:
            # Comparison is intentionally literal and scoped to one validity window.
            scope = _digest([key, row.get("valid_from"), row.get("valid_to")])
            groups[scope].append((row, ref))
    return [members for _, members in sorted(groups.items())
            if len({row["body"] for row, _ in members}) > 1]


def plan_department(records, project, department, refs, limit=MAX_CANDIDATES):
    """Expose possible contradictions without selecting a winner or mutating a source."""
    if type(limit) is not int or not 1 <= limit <= MAX_CANDIDATES:
        raise ValueError("invalid candidate limit")
    rows = _records(records, project, department, refs)
    groups = _conflicts(rows)
    candidates = []
    for members in groups:
        if len(members) > MAX_GROUP or len(candidates) >= limit:
            continue
        candidates.append({"kind": "possible_conflict", "fact_key": members[0][0]["fact_key"],
                           "sources": [asdict(ref) for _, ref in members],
                           "requires_review": True})
    return {"project": project, "department": department, "candidates": candidates,
            "omitted_groups": len(groups) - len(candidates), "mutates_vault": False}


def propose_department(records, project, department, refs, source_ids, text):
    """Propose a hypothesis; refuse to reduce a known dispute to one claim."""
    if (not isinstance(source_ids, (list, tuple)) or not 2 <= len(source_ids) <= MAX_GROUP
            or any(not isinstance(i, str) for i in source_ids)
            or len(source_ids) != len(set(source_ids))):
        raise ValueError("provide 2..64 distinct source IDs")
    if not isinstance(text, str) or not text.strip() or len(text.encode("utf-8")) > 4096:
        raise ValueError("invalid hypothesis")
    rows = _records(records, project, department, refs)
    if not set(source_ids) <= rows.keys():
        raise ValueError("source unavailable in department scope")
    selected = set(source_ids)
    if any(selected.intersection(ref.record_id for _, ref in members) for members in _conflicts(rows)):
        raise ValueError("selected source has an unresolved disagreement; review both claims")
    sources = [asdict(rows[i][1]) for i in sorted(source_ids)]
    return {"candidate_id": _digest([project, department, sources, text]),
            "project": project, "department": department, "sources": sources, "text": text,
            "trust": "unreviewed", "requires_review": True, "mutates_vault": False}

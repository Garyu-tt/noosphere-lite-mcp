"""Read-only Dreamer planning over a bounded, already authorized snapshot."""
from collections import defaultdict
from dataclasses import asdict
from datetime import datetime, timezone
import re

from .consolidation_v3 import MAX_CANDIDATES, MAX_GROUP, MAX_INPUT, _digest, _scope, _scope_key
from .provenance_r08 import SourceRef
from .vault import _bounds

MAX_DEPARTMENT_BODY_BYTES = 4 * 1024 * 1024
DEPARTMENT = re.compile(r"[a-z0-9][a-z0-9_-]{0,47}\Z")


def _records(records, project, department, refs):
    if not isinstance(department, str) or not DEPARTMENT.fullmatch(department):
        raise ValueError("invalid department")

    def scoped():
        for i, row in enumerate(records, 1):
            if i > MAX_INPUT:
                raise ValueError("input exceeds batch budget; paginate upstream")
            # Reviewed output stays a projection, not raw department evidence.
            if row.get("kind") != "derived" and "department:" + department in row.get("tags", ()):
                yield row

    result = {}
    remaining = MAX_DEPARTMENT_BODY_BYTES
    for row in _scope(scoped(), project):
        body = row["body"]
        if len(body) > remaining:
            raise ValueError("department body budget exceeded; bound upstream")
        remaining -= len(body.encode("utf-8"))
        if remaining < 0:
            raise ValueError("department body budget exceeded; bound upstream")
        ref = refs.get(row["id"])
        if not isinstance(ref, SourceRef) or ref.record_id != row["id"] or not ref.version or not ref.policy_version:
            raise ValueError("missing versioned source metadata")
        result[row["id"]] = row, ref
    return result


def _overlapping_disagreements(members):
    # For each query interval, consider only sources starting before its end.
    # The two largest end times from distinct bodies suffice to find a witness
    # with a different body. Windows are half-open; touching is not overlap.
    floor = datetime.min.replace(tzinfo=timezone.utc)
    ceiling = datetime.max.replace(tzinfo=timezone.utc)
    intervals = []
    for row, ref in members:
        start, end = _bounds(row.get("valid_from"), row.get("valid_to"))
        intervals.append((datetime.fromisoformat(start) if start else floor,
                          datetime.fromisoformat(end) if end else ceiling,
                          row["body"], row, ref))
    by_start = sorted(intervals, key=lambda x: x[0])
    leaders = []
    pos = 0
    flagged = []
    for start, end, body, row, ref in sorted(intervals, key=lambda x: x[1]):
        while pos < len(by_start) and by_start[pos][0] < end:
            _, stop, text, _, _ = by_start[pos]
            prev = next((e for e, b in leaders if b == text), floor)
            choices = [(e, b) for e, b in leaders if b != text]
            choices.append((max(prev, stop), text))
            leaders = sorted(choices, key=lambda item: item[0], reverse=True)[:2]
            pos += 1
        if any(stop > start and other != body for stop, other in leaders):
            flagged.append((row, ref))
    return sorted(flagged, key=lambda pair: pair[1].record_id)


def _fact_key(row):
    key = row.get("fact_key")
    return key if isinstance(key, str) and key.strip() else None


def _conflicts(rows):
    groups = defaultdict(list)
    for row, ref in rows.values():
        key = _fact_key(row)
        if key is not None:
            groups[key].append((row, ref))
    result = []
    for _, members in sorted(groups.items()):
        disputed = _overlapping_disagreements(members)
        if disputed:
            result.append(disputed)
    return result


def plan_department(records, project, department, refs, limit=MAX_CANDIDATES, *,
                    scope_complete=False):
    """Plan over the authorized scope; partial pages cannot prove no disputes."""
    if type(limit) is not int or not 1 <= limit <= MAX_CANDIDATES:
        raise ValueError("invalid candidate limit")
    if type(scope_complete) is not bool:
        raise ValueError("invalid scope completeness")
    rows = _records(records, project, department, refs)
    groups = _conflicts(rows)
    disputed = {ref.record_id for members in groups for _, ref in members}
    duplicates = defaultdict(list)
    for row, ref in rows.values():
        if ref.record_id not in disputed:
            duplicates[(_scope_key(row), _digest(row["body"]))].append((row, ref))
    cases = [("possible_conflict", members) for members in groups]
    cases.extend(("exact_duplicate", members) for _, members in sorted(duplicates.items())
                 if len(members) > 1)
    candidates = []
    for kind, members in cases:
        if len(members) > MAX_GROUP or len(candidates) >= limit:
            continue
        candidates.append({"kind": kind, "fact_key": members[0][0].get("fact_key"),
                           "sources": [asdict(ref) for _, ref in members],
                           "requires_review": True})
    omitted = len(cases) - len(candidates)
    unclassified = sum(_fact_key(row) is None for row, _ in rows.values())
    coverage_complete = scope_complete and unclassified == 0
    return {"project": project, "department": department, "candidates": candidates,
            "input_complete": scope_complete, "complete": coverage_complete and omitted == 0,
            "conflict_coverage_complete": coverage_complete,
            "unclassified_records": unclassified,
            "omitted_groups": omitted, "mutates_vault": False}


def _review_scope_version(rows, project, department):
    if any(_fact_key(row) is None for row, _ in rows.values()):
        raise ValueError("authorized department has unclassified records; conflict coverage incomplete")
    return _digest(["noosphere.department-review-scope.r08.v1", project, department,
                    [[record_id, ref.version, ref.policy_version, _fact_key(row)]
                     for record_id, (row, ref) in sorted(rows.items())]])


def review_scope_version(records, project, department, refs, *, scope_complete=False):
    """Recompute using only the eligible visible rows on one trusted snapshot."""
    if scope_complete is not True:
        raise ValueError("complete authorized department scope required")
    return _review_scope_version(_records(records, project, department, refs),
                                 project, department)


def propose_department(records, project, department, refs, source_ids, text, *,
                       scope_complete=False):
    """Only a trusted snapshot adapter may attest full authorized scope coverage."""
    if scope_complete is not True:
        raise ValueError("complete authorized department scope required")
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
    scope_version = _review_scope_version(rows, project, department)
    sources = [asdict(rows[i][1]) for i in sorted(source_ids)]
    return {"candidate_id": _digest([project, department, scope_version, sources, text]),
            "review_scope_version": scope_version,
            "project": project, "department": department, "sources": sources, "text": text,
            "trust": "unreviewed", "requires_review": True, "mutates_vault": False}

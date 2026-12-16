"""R05: reference-only, read-only views over one shared memory graph.

Caller supplies already authorized records. Project tags are filters, not ACLs.
Membership uses explicit kinds and graph edges, never inferred truth.
"""
from __future__ import annotations

from datetime import datetime, timezone
from .briefing import _validity
from .curation_v3 import eligible, fingerprint, priority, size, systems
from .vault import VaultError, _words

MAX_NODES = 10_000
MAX_EDGES = 50_000
# An edge has the recorded direction; no inverse causal inference.
RELATIONS = {
    "episodic": {"occurred_at", "preceded", "followed"},
    "semantic": {"is_a", "part_of", "has_property", "defines"},
    "procedural": {"requires", "step_of", "next_step"},
    "metamemory": {"derived_from", "supersedes", "contradicts"},
    "causal": {"causes", "contributes_to", "prevents"},
    "associative": {"related", "similar_to", "analogous_to"},
    "predictive": {"predicts", "forecast_of"},
    "autobiographical": {"experienced_by", "performed_by"},
    "evaluative": {"evaluates", "supports", "opposes"},
    "spatial": {"located_in", "adjacent_to", "connected_to"},
    "temporal": {"occurred_at", "preceded", "followed", "during"},
    "counterfactual": {"counterfactual_of", "would_prevent"},
    "hypothetical": {"hypothesis_of", "explains"},
    "prospective": {"intends", "plans", "depends_on"},
    "abstract": {"generalizes", "abstracts", "instance_of"},
    "contradictions": {"contradicts", "conflicts_with"},
}
KINDS = {
    "predictive": {"forecast"},
    "autobiographical": {"experience"},
    "evaluative": {"evaluation", "decision"},
    "hypothetical": {"hypothesis"},
    "prospective": {"open_loop", "plan"},
    "abstract": {"concept", "principle", "abstraction"},
    "counterfactual": {"counterfactual"},
    "spatial": {"location"},
    "temporal": {"event"},
}
VIEWS = frozenset(RELATIONS)


def project_view(records, links, project, view, query="", limit=32,
                 max_bytes=8000, *, now=None, allow=None):
    """Return bounded node references and explicit links, never full bodies.

    Scans a bounded snapshot; reject oversized inputs rather than silently
    producing incomplete membership. Optional allow callback filters records.
    """
    if (not isinstance(project, str) or not 1 <= len(project) <= 48
            or not isinstance(view, str) or view not in VIEWS
            or not isinstance(query, str) or len(query) > 300
            or type(limit) is not int or not 1 <= limit <= 50
            or type(max_bytes) is not int or not 500 <= max_bytes <= 40000):
        raise VaultError("invalid cortex query or budget")
    now = now or datetime.now(timezone.utc)
    nodes, matched, membership = {}, set(), set()
    terms = _words(query)
    scores = {}
    for count, n in enumerate(records, 1):
        if count > MAX_NODES:
            raise VaultError("cortex node scan budget exceeded")
        if ("project:" + project not in n.get("tags", [])
                or not eligible(n) or n.get("status", "current") != "current"
                or _validity(n, now, False) != "eligible" or priority(n) == 4):
            continue
        i = n["id"]
        if i in nodes:
            raise VaultError("duplicate cortex record ID")
        nodes[i] = n
        scores[i] = 5 * len(terms & _words(n["title"])) + len(terms & _words(n["body"]))
        if not terms or scores[i]:
            matched.add(i)
        if view in systems(n) or n["kind"] in KINDS.get(view, ()):
            membership.add(i)
    edges = set()
    for count, (a, b, relation) in enumerate(links, 1):
        if count > MAX_EDGES:
            raise VaultError("cortex link scan budget exceeded")
        if a in nodes and b in nodes and relation in RELATIONS[view]:
            membership.update((a, b))
            edges.add((a, b, relation))
    candidates = membership & matched
    # One-hop context in the chosen perspective, not arbitrary graph traversal.
    for a, b, _ in edges:
        if a in matched or b in matched:
            candidates.update((a, b))
    order = sorted(candidates, key=lambda i: (priority(nodes[i]), -scores[i], i))
    out = dict(schema="noosphere-cortex-v1", project=project, view=view,
               records=[], links=[], omitted_records=len(order),
               omitted_links=0, body_returned=False, truth_guaranteed=False)
    accepted = set()
    if size(out) > max_bytes:
        raise VaultError("cortex envelope exceeds budget")
    for i in order:
        if len(accepted) >= limit:
            break
        n = nodes[i]
        if allow is not None and not allow(i):
            continue
        row = dict(id=i, title=n["title"], kind=n["kind"],
                   priority=priority(n), fingerprint=fingerprint(n),
                   source=n.get("source", ""), trust="unreviewed")
        out["records"].append(row)
        out["omitted_records"] -= 1
        if size(out) > max_bytes:
            out["records"].pop()
            out["omitted_records"] += 1
            continue
        accepted.add(i)
    available = sorted(e for e in edges if e[0] in candidates and e[1] in candidates)
    # Reserve the final omission counter before appending links.
    out["omitted_links"] = len(available)
    while size(out) > max_bytes and out["records"]:
        accepted.remove(out["records"].pop()["id"])
        out["omitted_records"] += 1
    for a, b, relation in available:
        if a not in accepted or b not in accepted:
            continue
        out["links"].append({"from": a, "to": b, "relation": relation,
                             "trust": "unreviewed"})
        out["omitted_links"] -= 1
        if size(out) > max_bytes:
            out["links"].pop()
            out["omitted_links"] += 1
            break
    if size(out) > max_bytes:
        raise VaultError("cortex response budget exceeded")
    return out

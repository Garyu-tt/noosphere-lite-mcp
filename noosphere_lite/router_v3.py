"""R06: bounded, explainable routing across memory perspectives.

No writes, automatic trust upgrades, or LLM calls. Caller owns authorization.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from .cortex_v3 import MAX_NODES, MAX_EDGES, VIEWS, project_view
from .curation_v3 import size
from .vault import VaultError

MAX_VIEWS = 4
CUES = {
    "causal": ("why", "cause", "root cause", "почему", "причина", "причины"),
    "procedural": ("how", "steps", "procedure", "как", "инструкция", "шаги"),
    "episodic": ("what happened", "incident", "что произошло", "событие"),
    "temporal": ("when", "timeline", "когда", "хронология"),
    "predictive": ("forecast", "prediction", "прогноз", "вероятность"),
    "associative": ("similar", "related", "похожие", "аналоги", "связано"),
    "autobiographical": ("our experience", "own experience", "наш опыт", "мой опыт"),
    "evaluative": ("evaluate", "importance", "оценка", "важность"),
    "spatial": ("where", "location", "где", "расположение"),
    "counterfactual": ("what if", "if only", "что если", "что было бы"),
    "hypothetical": ("hypothesis", "hypotheses", "гипотеза", "гипотезы"),
    "prospective": ("plan", "next steps", "план", "дальше", "намерения"),
    "abstract": ("generalize", "principle", "обобщение", "принцип"),
    "contradictions": ("contradiction", "conflict", "противоречие", "противоречия"),
    "metamemory": ("knowledge gaps", "provenance", "пробелы", "происхождение"),
}


def route(question, views=None, max_views=3):
    if not isinstance(question, str) or not 1 <= len(question.strip()) <= 300:
        raise VaultError("invalid routing question")
    if type(max_views) is not int or not 1 <= max_views <= MAX_VIEWS:
        raise VaultError("invalid perspective budget")
    if views is not None:
        if (not isinstance(views, (list, tuple)) or not 1 <= len(views) <= max_views
                or any(not isinstance(v, str) or v not in VIEWS for v in views)
                or len(set(views)) != len(views)):
            raise VaultError("invalid explicit perspectives")
        return [{"view": v, "reason": "explicit", "cues": []} for v in views]
    normalized = " ".join(re.findall(r"\w+", question.casefold()))
    padded = " " + normalized + " "
    hits = []
    for v, cues in CUES.items():
        found = [cue for cue in cues if " " + cue + " " in padded]
        if found:
            hits.append((sum(len(c.split()) for c in found), v, found))
    hits.sort(key=lambda x: (-x[0], x[1]))
    plan = [{"view": v, "reason": "lexical_cue", "cues": found}
            for _, v, found in hits[:max_views]]
    if not plan:
        plan.append({"view": "semantic", "reason": "fallback", "cues": []})
    elif len(plan) < max_views:
        plan.append({"view": "semantic", "reason": "supporting_facts", "cues": []})
    return plan


def _bounded(items, cap):
    out = []
    for item in items:
        if len(out) >= cap:
            raise VaultError("router snapshot budget exceeded")
        out.append(item)
    return out


def retrieve(records, links, project, question, *, query=None, views=None,
             max_views=3, limit=32, max_bytes=8000, now=None, allow=None):
    """Combine ranked views round-robin, with one ID and one edge per response.

    The question chooses perspectives; query optionally narrows the topic.
    No claim of complete recall: per-view and aggregate truncation are reported.
    """
    if (not isinstance(project, str) or not 1 <= len(project) <= 48
            or type(limit) is not int or not 1 <= limit <= 50
            or type(max_bytes) is not int or not 1000 <= max_bytes <= 40000
            or (query is not None and (not isinstance(query, str) or len(query) > 300))):
        raise VaultError("invalid router query or budget")
    plan = route(question, views, max_views)
    rows, edges = _bounded(records, MAX_NODES), _bounded(links, MAX_EDGES)
    now = now or datetime.now(timezone.utc)
    cache = {}

    def permitted(i):
        if i not in cache:
            cache[i] = allow(i) if allow is not None else True
        return cache[i]

    projections = [project_view(rows, edges, project, p["view"],
                    question if query is None else query, 50, 40000,
                    now=now, allow=permitted) for p in plan]
    out = dict(schema="noosphere-router-v1", project=project, routes=plan,
               records=[], links=[], omitted_records=0, omitted_links=0,
               projection_truncated=any(p["omitted_records"] or p["omitted_links"]
                                        for p in projections),
               body_returned=False, truth_guaranteed=False)
    by_id, order, by_edge = {}, [], {}
    # Each selected view contributes its highest-ranked remaining reference.
    for rank in range(50):
        for p in projections:
            if rank >= len(p["records"]):
                continue
            row = p["records"][rank]
            i = row["id"]
            if i not in by_id:
                by_id[i] = {**row, "views": []}
                order.append(i)
            by_id[i]["views"].append(p["view"])
    for p in projections:
        for edge in p["links"]:
            k = (edge["from"], edge["to"], edge["relation"])
            if k not in by_edge:
                by_edge[k] = {**edge, "views": []}
            by_edge[k]["views"].append(p["view"])
    out["omitted_records"], out["omitted_links"] = len(order), len(by_edge)
    if size(out) > max_bytes:
        raise VaultError("router envelope exceeds budget")
    accepted = set()
    for i in order:
        if len(accepted) >= limit:
            break
        out["records"].append(by_id[i])
        out["omitted_records"] -= 1
        if size(out) > max_bytes:
            out["records"].pop()
            out["omitted_records"] += 1
            continue
        accepted.add(i)
    for k, edge in sorted(by_edge.items()):
        if k[0] not in accepted or k[1] not in accepted:
            continue
        out["links"].append(edge)
        out["omitted_links"] -= 1
        if size(out) > max_bytes:
            out["links"].pop()
            out["omitted_links"] += 1
            continue
    return out

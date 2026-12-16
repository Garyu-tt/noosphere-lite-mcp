# Noosphere Lite 3.0 — R01 foundation (not a released 3.0)
 
## Model
- Short-term: RAM-only per-passport rolling buffer, 32 entries, 4 KiB each, TTL.
- Working: at most 8 references into that buffer; clear on task completion.
- Episodic: original durable records, history and provenance.
- Semantic: facts, decisions, observations and negative results.
- Procedural: skills and invariants.
- Metamemory: priorities, constraints, open loops and retrieval policy.
 
Long-term views reuse record IDs and explicit graph links; they do not copy source bodies.
Agent passports are random process-local bearer capabilities, not durable identity, not an ACL for the shared vault, and not a substitute for OS/process isolation. Expiry or restart loses transient content. No automatic transfer to durable memory.
 
## Rite of Dry Mind
1. Inspect record fingerprint and assigned/heuristic priority.
2. Explicitly mark P0..P4 with a reason; invariants, negative results and decisions are protected P0.
3. Only explicitly marked P3/P4 can receive a shorter exact excerpt; original remains intact. Revision clears curation.
4. Curated project context omits P4, stale/out-of-validity records, reserved evidence and known Git drift. Exact duplicate records are omitted from this view only. Serialized UTF-8 output is bounded.
5. Evidence remains on the existing separate evidence lane; source matching is not truth.
 
## Acceptance gates before release
- Authenticate durable agent identities, isolate namespaces and add revocation/recovery; avoid bearer values in logs.
- Introduce fact-key/version-aware dedup with conflict detection, human review of semantic merge candidates, and provenance aggregation.
- Build explicit consolidation from ephemeral to durable memory, with idempotent writes and review.
- Use encrypted segmented journals/checkpoints, bounded startup/replay and mirror crash/fork tests; do not rewrite legacy history until verified restoration.
- Separate simulation telemetry and its retention from knowledge; private SQLite migration is not implemented here.
- Migrate default retrieval only after compatibility tests and document rollback. Old NLV1 readers cannot replay new curation events.
- Run full CI and load tests; only then set release metadata to 3.0.0.

## R02 — durable agent desktops
Use local operator CLI: `python -m noosphere_lite agent-provision --agent worker-01`.
Rotation invalidates the old bearer, revocation clears the workspace. Persistent desktops are encrypted atomic snapshots, not journal events; expiry and capacity are enforced on access. MCP offers read/remember/focus/clear and a read-only consolidation proposal. No automatic publication. Shared stdio vault is still owner-trusted; a separate per-agent server/ACL is required for adversarial tenants.

## R03 — hot index / cold objects
Optional `NSL_COLD_DIR` (private directory or mounted storage) or `NSL_COLD_S3_BUCKET` with `pip install -e '.[cloud]'`; standard SDK credentials configured by the operator. No default provider or automatic upload. The encrypted local index retains title, project, priority, source label, object ID and bytes, not bodies. Object IDs are keyed content hashes scoped by project; identical content has one encrypted object, with separate provenance records. Upload is confirmed by authenticated readback before publishing its pointer. Search works with the object backend offline. P4 hidden by default; explicit fetch uses bounded byte pages. Objects <=8 MiB; page requests authenticate the whole object currently, so range-efficient chunking is a later gate. S3 conditional PUT compatibility must be verified with the chosen provider.

Cold metadata and desktop state currently live on the primary only; back up their encrypted snapshots and the key. A 16 MiB cold index is a prototype cap, not a scalable segmented index. Whole-index rewrites and remote operations under the vault lock must be replaced with bounded transactional segments and independent locks for production. Legacy journal, full semantic dedup, replication, archive migration and actual remote cloud verification remain open. No existing documents are removed.


## R05 — Memory Cortex
`memory_cortex_views()` lists 16 functional perspectives. `memory_cortex_view(project, view, query, limit, max_bytes)` selects references using explicit record kinds and typed graph relations; e.g. causal uses causes/contributes_to/prevents, associative uses related/similar_to/analogous_to. A record ID may appear in multiple perspectives without duplicating its stored body. Returned links retain their direction and require both endpoints in the response. All content and edges remain unreviewed; no causal inference or forecast validation occurs. The caller is owner-trusted, not isolated by project tags.

Query ranking uses existing P0–P4 priorities and lexical matching; one-hop expansion is restricted to the requested perspective. Output has at most 50 references and 40,000 serialized UTF-8 bytes. Scan limits are 10,000 nodes and 50,000 links; larger input fails explicitly. Current implementation still replays the hot snapshot and reads its bodies for lexical matching/fingerprints; it does not load cold objects or return bodies. No persistent per-view index, automatic classification, semantic vector matching, cold index federation, or storage reduction claim yet. Git drift checks filter returned records when configured; the candidate set itself is not an authorization boundary. No change to the journal format or legacy retrieval defaults.

Next gates: real CI and end-to-end MCP tests, indexed pagination, explicit relation vocabulary/version policy, routing across perspectives, and per-task desktop budgets.


## R06 — Memory Router
`memory_route(question, views=None, max_views=3)` explains explicit or heuristic routing without a vault read. English/Russian whole-word cues select up to four perspectives; semantic is the fallback or supporting view if space permits. Explicit views override cues. `memory_routed_context(project, question, query=None, views=None, max_views=3, limit=32, max_bytes=8000)` projects a single snapshot across those perspectives and combines unique node and directed-edge IDs, retaining the contributing view names. Ranked lists are interleaved, not globally reranked. The optional topic query avoids polluting retrieval with intent words. The complete output is bounded by one UTF-8 JSON payload budget (1,000–40,000 bytes) and at most 50 unique references. Omission counters describe the union of returned projection candidates; projection_truncated flags incomplete upstream projections. It is not a guarantee of completeness.

This is a deterministic lexical heuristic, not intent inference, a token counter, or a trust/authorization mechanism. It still scans the hot graph once per selected view, uses the R05 scan limits, and can miss inflections/synonyms or candidates below the per-view cap. Git drift filtering is cached per record for this request only. No durable workspace writes, cold-object reads, external LLM calls or implicit promotion. Next: task-scoped workspace, indexed retrieval, measured token accounting and integration tests.

### R07 task-scoped persistent working memory

The `agent_desktop_*` tools accept an optional `task` ID. Omit it to retain the
legacy agent-wide workspace. A task name is local to the authenticated agent;
it is not a separate credential and cannot be used to address another agent.
Each agent may retain eight nonempty task workspaces. Each task holds at most
32 entries and 64 KiB of UTF-8 text, subject to the existing global encrypted
state limit. Focus acts as a pin in task workspaces: overflow evicts the oldest
unpinned entries, but all entries expire at their TTL, including pinned ones.
Clearing a task does not clear its siblings or the legacy workspace.
Consolidation proposals retain the task in their source reference and remain
unreviewed. R07 does not implement R08 publication or R09 storage migration.

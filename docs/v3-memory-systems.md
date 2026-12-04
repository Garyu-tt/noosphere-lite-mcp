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

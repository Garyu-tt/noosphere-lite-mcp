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

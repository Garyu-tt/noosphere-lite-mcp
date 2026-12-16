# NS3-B / R09: offline prototype plan

R09 owns physical placement. It must not infer permissions from an index
partition or create new logical IDs. Review base: #18. Measurement and
storage-primitives receipt: #19 (not a migration or production restore).

## First slice: fresh-process restore without the hot graph

On synthetic data only, write a separate generation consisting of:

- A compact catalog keyed by original logical ID, with a secondary
  department-and-ID index. Store logical version, provenance, ordered edge
  endpoints, and the cold row reference separately from the body address.
- The authenticated cold-index snapshot and its encrypted objects. Two logical
  records can have distinct sources and cold rows while sharing one object.
- A manifest listing the source revision, catalog format, expected files and
  hashes. Keep the synthetic test key separate. Never package a real vault key.

Build into a new generation directory. Check all references and restore
into a new process before publication. Publish only one current-generation
pointer; the previous generation and original journals remain intact.
For the first local prototype use a directory under the test fixture, one
writer, one host and no garbage collection. Do not edit the existing journal
or wire the prototype to the MCP server.

If the process stops before publication, a new reader sees the previous
generation. After publication it sees the new complete generation or an
explicit verification error, never a partial mixture. A process started
from restored files alone must resolve both original IDs and their separate
sources and reproduce the directed edge. A journal mirror alone is not a
restore package. Test incomplete manifest and missing/mismatched object
separately. No fallback to reconstructed provenance.

## Integration gates

- Router selects one logical snapshot per request. Equivalent-view ordering,
  IDs and directed edges must match pre-move results under the same time and
  budget. Preserve graph versions through physical moves. Use ID for ties;
  bind cursors to the same snapshot and explicitly restart if it is gone.
- Apply trusted access and freshness checks before ranking. A department is an
  index partition, not an ACL. A failure reading a previously authorized
  cold source yields partial; hidden records never affect visible counts.
- R08 owns provenance traversal; publication checks logical source and policy
  revisions atomically. Content fingerprint is audit evidence only, not a
  substitute for a logical source version.
- Compare on the #19 seed and limits: single vs four equal-budget views,
  same plaintext bytes via one vs four cold pages, then separately measure
  catalog/object bytes, RSS, restore time, and publish-time amplification.

The first package is an offline engineering fixture, not a plan to copy or
open operator data. Before any real use, require encrypted metadata and
authenticated manifests, independent replica/key recovery, concurrency,
actual Router ACL verification, hosted CI and reviewed rollback.

## Catalog cost on synthetic WSL fixture

Run `PYTHONPATH=. python benchmarks/ns3b/catalog_measure.py` from the
repository root. The fixture has 320 records, 312 directed edges, eight
departments and 64 encrypted objects. JSON receipts are stored beside the
script as `catalog-measure-wsl.json` (original fixture reader) and
`catalog-measure-wsl-after.json` (scoped reader). Runs used Ubuntu WSL,
system CPython 3.14.4 and SQLite 3.46.1.

At this scale the SQLite catalog is larger than equivalent compact JSON
(73,728 vs 43,525 bytes). The median metadata-only read is faster
(0.032 vs 0.126 ms), and EXPLAIN confirms the department index is used.
These are warm processes and application-level readings, not disk timings.

For the same 40 rows, the original restore reader loaded 80 complete
encrypted payloads (5,245,120 bytes) plus hashed all objects in the
generation (4,196,096 bytes). The scoped reader verifies metadata once,
reads eight selected complete payloads (524,512 bytes), and checks each
payload's manifest hash on that read. Full read medians were 81.581 and
3.289 ms respectively; the comparison is fixture-specific, not Router
throughput. Full inventory verification still runs before publication.
A damaged unrelated object does not affect a healthy department read;
reading that object or trying to publish the damaged generation fails.
The read API still returns all bodies in the department and uses memory
for that result. Do not treat it as a bounded production read API.

## Fresh-reader restore cost (synthetic WSL)

Run `python -m benchmarks.ns3b.restore_measure` from the repository root on
Linux. This copies the compact archive and its independently stored test key
into a fresh local path, then verifies every department in a new interpreter.
A partial unpublished generation is present in the copy and must stay hidden.
The receipt compares all 320 IDs, versions, sources and bodies, plus 312
ordered directed edges. No hot journal or in-memory mapping is passed.

Example on WSL with Python 3.14.4 and SQLite 3.46.1: seven warm-filesystem
trials of the 4,400,246-byte fixture had medians of 4.0 ms for copying,
50.1 ms for reads in the child, and 192.4 ms for copy, interpreter startup,
reading and full receipt validation. Maximum reader RSS was 94,972 KiB.
These are local fixture costs, not a cold-disk measurement, production
recovery objective, or test of encrypted backup/key survival.

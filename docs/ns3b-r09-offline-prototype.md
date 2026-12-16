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

# R08 / R09 integration contract

- R09 provides one backing store. Reads use a snapshot pinned to a principal
  and one logical revision. Publication checks and insertion share one write
  transaction. Compaction changes physical placement, not logical versions.
- Metadata for visible records includes lineage and policy versions even if a
  payload read fails. An invisible or unknown record is indistinguishable.
  No response counter or partial flag depends on concealed records.
- Dreamer can report positive findings from a partial page but cannot treat a
  partial page as evidence of absence. A trusted adapter, not a client tool
  argument, attests scope completeness. The planner flags differing claims whose half-open validity windows overlap.
  It does not infer semantic equivalence.
- Drafts bind source and policy versions and remain unreviewed. A trusted
  review boundary must bind approval to the exact request; a draft or an input
  flag does not grant publication rights. New publication requires current,
  available, authorized lineage. A conflict or a proven pre-commit failure
  writes nothing. An exception after a durable primary write (e.g. while
  updating a mirror) means the outcome is unknown, not rolled back. Resolve
  by checking the primary for the same bound receipt before any retry.
- Retry contract: store the successful receipt in the same transaction
  as the derived record, keyed by the trusted review request ID and bound to
  its principal and canonical approved content. Replay must not recreate a
  record, grant access, or return the derived body. Return only status to
  that same principal, after verifying current access to the result and all
  sources. Revocation looks like a missing receipt and writes nothing; keep
  the receipt for internal audit. A different request targeting the same ID
  cannot overwrite it or disclose an inaccessible record.

- Internal binding format v1: `review_binding_r08.approval_digest()` computes
  SHA-256 over compact UTF-8 JSON with an ordered schema tag, request ID,
  authenticated reviewer, output ID, department, body and ordered
  [source ID, logical version, policy version] triples. Do not normalize or
  reorder approved values. Keep the digest internal; it binds integrity,
  not authentication. Receiving a digest from a client is not approval.
  This helper writes nothing; R09 owns receipt storage and replay semantics.

- Scope completeness and conflict coverage are separate. `fact_key` is an
  explicit, opaque, nonblank string on a visible eligible record. Never infer
  it from titles or tags, or promote `evidence_claim` JSON automatically.
  Legacy records without a key remain unclassified. Positive findings stay
  available, but any in-scope unclassified record makes conflict coverage
  incomplete and prevents proposing a new abstraction for review. Counts
  include only eligible rows supplied by the authorized adapter.

- Scoped approvals use a separate v2 digest. The planner derives a scope
  version from project/department and ID-sorted eligible visible rows with
  logical versions, policy versions and explicit fact keys. The global
  revision is not included. A trusted adapter recomputes this value from
  the complete authorized scope under the same write transaction before
  insertion; changed scope requires a fresh review. Incomplete data never
  authorizes a write. Existing v1 receipt bindings are not reinterpreted.
  Neither reviewed scopes nor digests are MCP client inputs. This change
  provides the comparison inputs, not the write-time enforcement.

## Internal integration acceptance

Independent synthetic preview: R08 #23 `49d3bb2` with journal #24
`f92a414`, tree `d08e23360f4b48de468e004f664d3b7f9679291f`.
Python 3.13: 227 unit tests, 7 department tests, 3 journal receipt tests.
This verifies the hot-journal path with a test policy, not a production ACL.

The preview binds the project at review time, but the published derived
record has only a department tag. Before wiring project-scoped retrieval,
specify durable project membership for reviewed output and test publication
authorization and readback across projects with the same department name.
Do not make a reviewed abstraction eligible as raw evidence implicitly.
Cold-tier reads, multi-user MCP, hosted CI and production migration remain
outside this acceptance.

Second independent preview: R08 `39c9fc1` + journal `07f5aba`, tree
`cc7a1f4382de341d4236249a562c91ce2181295b`. System Python 3.13:
228 unit tests and 20 opt-in checks (10 department, 3 journal receipt,
4 source metadata, 3 publication). The internal projection now retains
project and department and applies the test policy; mirror-failure retry
and revocation passed. R08 now also excludes derived rows from raw evidence
even if a different authorized adapter returns them with raw-scope tags.
This is a planner boundary, not a substitute for access control.

The direct planner also enforces a 4 MiB UTF-8 body budget for eligible
records. This is a final guard, not a vault-memory limit. Upstream must
mark a bounded subset or an authorized unreadable cold body as incomplete;
the planner can show positive findings on that subset but cannot issue a
review scope version. Physical placement does not enter the scope digest.

### Local cold read acceptance

A independently fetched draft #23 `c02b8493481a996651a16b54abb24a50f8da86f3`
and #24 `237b35906040d8f0ad4006466b97a89ffdf8dcd9`, and merged only in a
disposable local branch. Tree: `0213384a287fae2ac86a4a4bbf69c8c2f683b38e`.
Run from that tree (system Python 3.13 with SQLite URI support):

```sh
export PYTHONPATH=.
python -m unittest discover -s tests -q
for suite in department_journal_acceptance journal_review_acceptance \
             source_metadata_acceptance publication_acceptance; do
    python "benchmarks/ns3b/$suite.py" -q || exit
done
```

237 regular and 22 opt-in tests passed (12 department, 3 journal receipt,
4 source metadata, 3 publication). The new local encrypted-object path
keeps the scope version on unchanged placement, retains positive findings on
an interrupted authorized read, and does not read a hidden object. It exercised
the temporary directory backend only. The placement-enabled adapter stays
read-only. Do not evict journal bodies until backup/restore of the placement
map and objects and a tested rollback are in place. No S3, production data,
real ACL or MCP was exercised.

On a disposable preview with R09 #24 `77491c5`, run the A-owned restore
regression with `PYTHONPATH=. python benchmarks/ns3a/dreamer_restore_acceptance.py -q`.
It compares the Dreamer plan, source refs and candidate/scope binding before
placement and on a verified isolated restored copy. It then makes one object
unavailable on the copy only: preflight refuses it, previously visible
disputes remain, and the reader cannot propose. This is not production rollback.

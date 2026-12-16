# NS3-B / R10 integration checklist

Keep the integration on synthetic data and separate from any release decision.
The existing R01–R06 and R07–R09 branches are drafts. No production migration,
release, or merge is implied by a local preview.

## Verified baseline

- R06 [#18](https://github.com/Garyu-tt/noosphere-lite-mcp/pull/18),
  `caeefb39e0a348217a488a74f30e1bc9381c18c4`: 34 memory tests passed on
  CPython 3.11 and 3.13; 171 full tests passed on Ubuntu WSL Python 3.14.
  The two standalone CPython builds each reproduced 11 SQLite URI failures
  already seen on the base before #15. This is not a full three-version PASS.
- R07 [#21](https://github.com/Garyu-tt/noosphere-lite-mcp/pull/21)
  `07bdad29f7e1c6895bc3acf66c4613d179452870` combined locally with R09
  [#22](https://github.com/Garyu-tt/noosphere-lite-mcp/pull/22)
  `742f102c205236920499d108932d4ce3ca7bec65`: clean merge tree
  `4c8853f7e2f2ad183ec548ac968de81ad68e5e7e`. From this exact archived tree,
  13 synthetic R09 tests passed on Python 3.11, 3.13 and 3.14; 189 full tests
  passed on system Python 3.14. This is local evidence only, not hosted CI.

## SQLite runtime cross-check

On the exact R06 and preview trees above, rebuilding only the matching CPython
`_sqlite3` extension against Ubuntu SQLite 3.46.1 with `USE_URI` made the
full suite pass: **R06 171/171** and **R07+R09 189/189** on both CPython 3.11.18
and 3.13.18. Ubuntu Python 3.14 was unchanged and previously passed both.
The stock standalone modules used a different, statically linked SQLite and
remain non-passing. This is a local runtime cross-check, not a claim that the
stock distributions or hosted CI pass.

The build used the published Python source tarball matching each interpreter,
its installed headers, and headers extracted from the Ubuntu
`libsqlite3-dev=3.46.1-9ubuntu0.5` package (matching the host runtime).
The rebuilt module was loaded only for the test invocation with a separate
`PYTHONPATH`; Python and the system package installation were untouched.
Verify the loaded module path, SQLite version and `USE_URI` before rerunning.

## Independent acceptance once an R08 head is available

1. Pin A's R08 head and B's latest R09 head. Record exact base, result tree,
   Python versions, SQLite compile options and executed jobs. Run A alone,
   then test the combined tree in a fresh checkout. Verify no real vault is
   opened. Require a SQLite URI-capable runtime for the full version matrix.
2. Build two sources and two levels of derivation. At fixed time and budget,
   compare the hot and cold records, logical versions, provenance, ordered
   IDs, directed edges and all allowed perspectives on one logical snapshot.
   A department is an index partition, not an access boundary.
3. Between approval and publication: change a source A→B→A, change an
   unrelated record, and move an unchanged source to cold. Require an atomic
   conflict with no partial write only for an affected version mismatch.
   Treat an unreadable authorized source as unavailable, not stale.
4. Revoke a source grant and query as both authorized and denied principals.
   Derived visibility must not exceed the intersection of its sources'
   grants. Hidden rows must not alter visible counts or `partial`. Exercise
   a policy change before publish and between pages. Read against a newer
   current generation with an older cursor: finish the pinned revision if
   valid, and explicitly restart if unavailable, without silently following
   the new generation.
5. Interrupt a publish, damage one synthetic cold object and restore in a
   fresh process with no live map. Check which generation stays visible, and
   verify IDs, versions, provenance and edges after recovery. Keep the
   pre-write copy available; rolling back to it does not preserve newer writes.
6. Rerun the same synthetic seed and budget from #19 and #20. Report artifact
   bytes, authorized reads, RSS, latency and restore time separately. Do not
   infer production timings or space savings from the small fixture.

The prototype does not connect to a real ACL service, publish derived records,
or install the cursor into MCP. Those integration gates are **NOT RUN**.
Do not advance to production without independent restore and authorization
evidence, full hosted checks on the final heads, and operator approval.

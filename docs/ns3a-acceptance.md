# NS3-A: offline acceptance and staging handoff

The draft stack is ready for offline review. This is not approval to merge,
enable multi-user MCP, migrate a vault, or remove hot bodies.

| Area | Verified on the indicated revision | Remaining gate |
| --- | --- | --- |
| R07 bounded workspace | PR #21 `f5c9bb71545d5b776967145a5855a2a849c447e3`: 176/176 locally. Agent/task isolation, overflow, TTL, compatibility, and no desktop rewrite on proposal. | Hosted CI on the review SHA. |
| R08 Dreamer | PR #23 `d2c16d5f6cd2079d1e009d64adc0d8f5e780beea` in joint preview. Conflicting statements stay separate; partial or unclassified data cannot authorize review. The approval binds visible logical versions, not physical placement. | Wire the trusted review boundary to staging identity and policy. |
| R09 integration | PR #24 `5b085fb1984a9542df68d07ae30e58f4cf305a94` in joint preview. Reviewed output and receipt survive mirror failure without double insertion. Cold restore preserves the plan; returning to hot and making edits does not reactivate old bodies. | Validate the actual staging backend, restore and rollback; no production migration. |

System Python 3.13 with SQLite URI support. A freshly fetched #23 + #24
local merge produced tree `8d2fde8d641b53f8b057087adeac8b04dca30cd7`.
241 regular tests, 22 B opt-in tests, and one A opt-in test passed.
The regular suite of #21 was also run separately, not inferred from the merge.

## Repeat the offline checks

```sh
bash benchmarks/ns3a/replay_memory_acceptance.sh /usr/bin/python3
```

The script uses a fresh temporary Git repository, fetches the pinned inputs,
and refuses to run the integration suite if its merge tree differs from the
recorded tree. SQLite must honor URI parameters for `ATTACH`, including
read-only mode. Network access to GitHub is needed for the fetch. The
script does not update GitHub, run hosted CI, or contact staging.

## Staging exit criteria

1. Use disposable copies and two test identities in two projects with the
   same department name. Check read, publish, provenance and receipt paths
   against the same policy. Revoke access and check both fresh and retried
   requests. Hidden rows must not alter visible status counters.
2. Put the journal, placement map and referenced objects through the actual
   staging backup and restore process. Compare visible IDs and versions,
   known conflicts, approval scope and receipt outcomes. Missing allowed
   bodies must make the scope incomplete, not silently authorize a review.
3. Rehearse rollback on a separate copy with writes stopped during cutover.
   Keep original data and document which reader can open each format. After
   rollback and a new hot edit, verify that stale cold placements cannot
   reappear and old receipts cannot be mistaken for the new backup.
4. Record exact input revisions, test results, storage type and rollout
   limits. Do not infer hosted CI, S3 durability, production ACL, real MCP
   authorization or approval to deploy from the local result.

# Roadmap

The [status ledger](STATUS.md) separates default-branch behavior from research
and draft work. The priorities below are acceptance gates, not release dates.

| Direction | Next useful result | Required evidence |
| --- | --- | --- |
| Reproducible main | A clean supported-environment gate for vault, federation and static-code modules | Declared Python/dependency versions, explicit SQLite requirements, fixed test discovery and passing exact-head CI. |
| Source freshness | Consistent provenance checks at retrieval and publication time | Tests for changed, missing, unauthorized and conflicting sources; no silent fallback to unreviewed content. |
| Explicit authority | Real principal identity, policy enforcement and reviewed publication | Host-integrated authentication/authorization, concealed unauthorized dependencies, revocation and race tests. Tags alone do not satisfy this. |
| Retrieval quality | Useful bounded recall across task and memory perspectives | Versioned public fixtures, baselines, omission/budget accounting and measured retrieval quality. Lexical matches must retain their trust class. |
| Durable evolution | Reviewed journal changes with preserved evidence and compatibility | Separate fixtures, format/version fences, documented rollback limits and an explicit migration plan before live data. |
| Scale | Bound replay, search and storage costs beyond small workloads | Repeatable event-count benchmarks, resource measurements, compaction design and backup/recovery drills. |
| Research integration | Bring a useful example into the core only after its contract is clear | Encryption, identity, source terms, failure behavior and independent acceptance tests; no implicit plaintext sidecar promotion. |

## Noosphere 3.0 review map

This is a dependency stack, not a released feature list:

1. [#15 priority-first memory](https://github.com/Garyu-tt/noosphere-lite-mcp/pull/15),
   [#16 consolidation](https://github.com/Garyu-tt/noosphere-lite-mcp/pull/16),
   [#17 Cortex](https://github.com/Garyu-tt/noosphere-lite-mcp/pull/17),
   [#18 Router](https://github.com/Garyu-tt/noosphere-lite-mcp/pull/18).
2. [#21 task memory](https://github.com/Garyu-tt/noosphere-lite-mcp/pull/21) and
   [#23 versioned provenance](https://github.com/Garyu-tt/noosphere-lite-mcp/pull/23).
3. [#19 baseline](https://github.com/Garyu-tt/noosphere-lite-mcp/pull/19),
   [#20 offline database fixture](https://github.com/Garyu-tt/noosphere-lite-mcp/pull/20),
   [#22 Router fixture](https://github.com/Garyu-tt/noosphere-lite-mcp/pull/22),
   [#24 encrypted staging journal](https://github.com/Garyu-tt/noosphere-lite-mcp/pull/24).

Review against the actual parent branch and pinned ABI. A successful isolated
slice does not qualify the combined runtime. Production ACL, Router/MCP hookup,
complete fact-key scanning, cold-tier binding and live migration remain distinct
gates in the latest publication work.

## OpenDot lab

[#25](https://github.com/Garyu-tt/noosphere-lite-mcp/pull/25) explores provider
integration using attributed upstream OpenDot. Its useful next step is a
reproducible accepted task result with explicit model/route identity, bounded
usage and independent evaluation. Provider connectivity alone does not establish
reasoning quality or production readiness. Credentials, operational adapters and
private instance state stay outside public source.

## Relationship to Mikoshi and the wider project family

[Mikoshi](https://github.com/Garyu-tt/mikoshi) studies explicit neural state and
checkpoint continuity. Noosphere studies records, provenance and agent retrieval.
A future bridge should preserve those categories: a simulated neural event, an
experiment log, an observation and a reviewed assertion are different things.

[Exoboot](https://github.com/Garyu-tt/exoboot) and
[Skrillex](https://github.com/Garyu-tt/skrillex) explore boot/runtime systems.
Their inclusion in the same project family does not declare Noosphere an
embedded boot component or an already deployed integration.

## Contributing

Prefer a small reproducible failure, an explicit source/permission boundary or a
measured retrieval baseline. Record the exact revision and environment. Preserve
upstream authorship and dataset terms. Review automation and model-generated
changes as source changes with accountable evidence.

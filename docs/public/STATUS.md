# Current status

Snapshot: **18 December 2026**. Audited default main:
[b0f4b547c76182797ab7138423145e14a6ab77df](https://github.com/Garyu-tt/noosphere-lite-mcp/commit/b0f4b547c76182797ab7138423145e14a6ab77df).
Package metadata remains Lite **0.3.0**. Noosphere 3.0 is a separate open PR stack.

## What main contains

| Area | Source and evidence | Boundary |
| --- | --- | --- |
| Encrypted vault | [vault.py](../../noosphere_lite/vault.py), tests for tampering, mirrors, graph history and staleness | AES-256-GCM NLV1 append journal; single host/writer. The working graph is reconstructed in memory. |
| MCP tools | [mcp_server.py](../../noosphere_lite/mcp_server.py): 22 registered tools | Local stdio interface; no model/GPU required. The audit test count is not a new end-to-end MCP-host acceptance. |
| Trust and evidence | [EvidenceGate](../EVIDENCE_GATE_R01.md), [strict context](../EVIDENCE_CONTEXT_R02.md) | Source-matched observations and conflict checks; a matching source is not independent proof of truth. |
| Git drift | [R03 contract](../GIT_DRIFT_R03.md) | Explicitly allowlisted local worktrees; no remote fetching or execution of project code. |
| Briefings | [R02 briefings](../encrypted-briefings-r02.md) | Project tags and source labels are retrieval filters, not ACLs. |
| Federation and static code | [R04](../FEDERATED_EVIDENCE_R04.md), [CodeContext](../CODE_CONTEXT_R05.md), [CodeTrace](../CODE_TRACE_R06.md) | Separate SQLite sidecars; bounded evidence, not automatically executed/reused code. Static candidates do not prove runtime dispatch. |
| Peer adapters | [Contract](../PEER_NOOSPHERE_INTEROP_R01.md) | Explicit read-only compatibility; no official partnership, automatic Skill installation or execution. |
| Research examples | [Temporal memory](../../examples/memory_synthesis/README.md), [reviewed graph utility](../../examples/reviewed_plasticity/README.md) | Plaintext SQLite and explicit caller authority; not wired into Lite's encrypted journal or LLM parameters. |

Search is lexical. Staleness follows explicit `derived_from` links. Archive is
not secure deletion. The core cap is **150,000 journal events**, not nodes.
Mirrors require different filesystems by default; that check does not prove
physical-drive independence or replace offline/offsite backups.

## Validation observed during the presentation audit

The unmodified source suite passed on local Linux with:

- Python **3.13.5**
- SQLite **3.46.1**, compiled with `USE_URI`
- cryptography **43.0.0**, inside the declared `>=42,<47` range
- An explicit import path for the existing standalone federation test

```bash
PYTHONPATH="$PWD/noosphere_lite" /usr/bin/python3 -m unittest discover -s tests -q
```

Observed result: **137 tests, OK**. Python emitted ResourceWarnings for unclosed
SQLite connections in existing tests/code; they were not suppressed or fixed.

The first attempt under the container's other interpreter (Python 3.12.16,
SQLite 3.55.0 without `USE_URI`, cryptography 50.0.0 outside the project range)
produced 12 errors: a federation import error and read-only SQLite URI attachment
failures. The successful run establishes the stated environment, not compatibility
with every SQLite build. No runtime or test code was changed by this presentation work.

## Hosted CI is a separate result

The exact default-head [Noosphere shared-core evidence checks run](https://github.com/Garyu-tt/noosphere-lite-mcp/actions/runs/42592249053)
**failed**. Both Python 3.11 and 3.13 jobs stopped at the federation tests;
the subsequent CodeContext and CodeTrace steps were skipped. The recorded error
is `ModuleNotFoundError: No module named 'federation'` at
[`tests/test_federation.py:5`](../../tests/test_federation.py). That test imports
the module by its standalone name, while the
[workflow](../../.github/workflows/noosphere-evidence.yml) does not set the
required `PYTHONPATH`. This hosted-CI import failure is separate from the local
SQLite-build conditions described above. The workflow tests a subset and has
source-path filters. A documentation-only PR may not trigger it.

Recent successful NoosphereIII runs refer to draft integration trees. They do
not replace the default-head failure. CI portability and a clean, reproducible
default-branch gate remain work to do; this documentation does not repair them.

## Open work

All linked statuses are the audit snapshot, not promises of current merge state.

| PRs | Scope | Boundary |
| --- | --- | --- |
| [#15](https://github.com/Garyu-tt/noosphere-lite-mcp/pull/15)–[#18](https://github.com/Garyu-tt/noosphere-lite-mcp/pull/18) | Priority-first memory, consolidation, Cortex and Router | Draft stack; heuristic routing and bounded retrieval prototypes. |
| [#21](https://github.com/Garyu-tt/noosphere-lite-mcp/pull/21), [#23](https://github.com/Garyu-tt/noosphere-lite-mcp/pull/23) | Task memory and versioned provenance validation | Drafts; no qualified live ACL or Router deployment. |
| [#19](https://github.com/Garyu-tt/noosphere-lite-mcp/pull/19), [#20](https://github.com/Garyu-tt/noosphere-lite-mcp/pull/20), [#22](https://github.com/Garyu-tt/noosphere-lite-mcp/pull/22), [#24](https://github.com/Garyu-tt/noosphere-lite-mcp/pull/24) | Offline acceptance fixtures, reviewed publication and encrypted receipt staging | Stacked synthetic fixtures. Epoch-2 work is opt-in in separate paths; no live migration. Do not merge a dependent slice alone. |
| [#25](https://github.com/Garyu-tt/noosphere-lite-mcp/pull/25) | Attributed OpenDot provider lab | Draft; isolated instances, bounded calls, disabled-by-default integrations and synthetic tasks. |
| [#9](https://github.com/Garyu-tt/noosphere-lite-mcp/pull/9), [#10](https://github.com/Garyu-tt/noosphere-lite-mcp/pull/10), [#12](https://github.com/Garyu-tt/noosphere-lite-mcp/pull/12), [#13](https://github.com/Garyu-tt/noosphere-lite-mcp/pull/13), [#14](https://github.com/Garyu-tt/noosphere-lite-mcp/pull/14) | Memory hardening, federation savepoints, provenance/graph work and automation | Open review work; #13 is not marked draft, the others are drafts. No merged capability is inferred. |

PR #24 records local combined-preview tests across Python 3.11/3.13/3.14 on
temporary fixtures. Those are the authors' reported branch results, not tests
rerun here. Its rollback compatibility does not include events written in the
new epoch; real ACL, cold-tier binding and complete integration remain gates.

PR #25 reports working provider connectivity for part of its lab and blocked
providers for the rest. A peer exchange did not produce an accepted joint
solution. Connectivity, test counts and code availability are not a model-quality
benchmark. No private provider credentials or deployment addresses are published here.

[Roadmap](ROADMAP.md) · [Local setup](GETTING_STARTED.md)

[**English**](README.md) · [Русский](README.ru.md) · [Українська](README.uk.md)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/brand/noosphere-banner-dark.svg">
  <img alt="Noosphere — memory with provenance" src="docs/assets/brand/noosphere-banner-light.svg" width="100%">
</picture>

[![Stage: experimental](https://img.shields.io/badge/stage-experimental-66519A?style=flat-square)](docs/public/STATUS.md)
[![Interface: MCP](https://img.shields.io/badge/interface-MCP-14678D?style=flat-square)](docs/public/GETTING_STARTED.md)
[![License: GPL-3.0+](https://img.shields.io/badge/license-GPL--3.0%2B-485E76?style=flat-square)](LICENSE)

**Local-first agent memory: a knowledge graph, encrypted history and explicit source provenance.**

[Documentation](docs/README.md) · [Current status](docs/public/STATUS.md) · [Roadmap](docs/public/ROADMAP.md) · [Releases](https://github.com/Garyu-tt/noosphere-lite-mcp/releases) · [Mikoshi](https://github.com/Garyu-tt/mikoshi)

## Why I am building Noosphere

I want work to survive the end of a conversation. Decisions need their reasons;
conclusions need their sources; a changed source should make its dependants
visible. Noosphere keeps that history outside the model and retrieves a bounded
part when an agent needs it. A context window becomes a working surface, while
the records remain available for the next task.

I am **Mirbi (Garyu-tt)**, founder and author of the concept and architectural
direction. I set requirements, trust boundaries and verification criteria.
LLMs and several independent AI agents assist with implementation, research,
optimization, debugging and testing. I invest substantial personal funds,
compute and time in this human-led method. A result earns trust through
reproducible checks and review; [credits preserve the origin of the work](docs/public/CREDITS.md).

## The implemented core

The default branch packages **Lite 0.3.0** for Linux and Python 3.11+.
It exposes **22 stdio MCP tools**; it requires neither a model nor a GPU to store
and retrieve memory. See [the tool reference and setup](docs/public/GETTING_STARTED.md).

| Mechanism | What it does |
| --- | --- |
| Knowledge graph | Notes, decisions, tasks and sources with typed directed links; bounded search, neighborhoods and task context. |
| History and staleness | Append-only revisions; explicit `derived_from` links propagate staleness. Archive hides a record without erasing its history. |
| Encrypted storage | AES-256-GCM event journal, authenticated mirror reconciliation and an in-memory working graph. The core creates no persistent plaintext search index. |
| Evidence context | Source-matched observations, conflict flags and strict retrieval that withholds unsupported candidates. Source equality does not prove a claim true. |
| Git drift | Anchors to operator-approved local repositories; checks changed source without running project code or fetching remotes. |
| Project briefings | Scoped constraints, decisions and open work. Project tags organize retrieval; they are not access controls. |

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/brand/noosphere-architecture-dark.svg">
  <img alt="Noosphere core, mirrored journal and separate research paths" src="docs/assets/brand/noosphere-architecture-light.svg" width="100%">
</picture>

Search is lexical. Dependencies are explicitly linked. “Current” means not
flagged stale, rather than independently verified. The journal is single-host,
single-writer and currently capped at **150,000 events**, not graph nodes.
These limits belong to this implementation, not to the wider research direction.
[Source contracts and limits](docs/public/STATUS.md).

## Run locally

```bash
git clone https://github.com/Garyu-tt/noosphere-lite-mcp.git
cd noosphere-lite-mcp
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e .

export NSL_PRIMARY=/mnt/storage-a/noosphere-lite
export NSL_MIRROR=/mnt/storage-b/noosphere-lite
export NSL_KEY_FILE="$HOME/.config/noosphere-lite/key"
python -m noosphere_lite init
python -m noosphere_lite status
python -m noosphere_lite mcp
```

Use two mounted filesystems for the journal paths; the default check enforces
that separation. Keep an independently secured backup of the encryption key.
Mirrors do not replace offline/offsite backups. For disposable local tests only,
`NSL_DEVELOPMENT_SAME_DEVICE=1` bypasses the filesystem check.
[MCP host configuration and verification](docs/public/GETTING_STARTED.md).

## Current evidence

**18 December 2026:** default main
[`b0f4b547`](https://github.com/Garyu-tt/noosphere-lite-mcp/commit/b0f4b547c76182797ab7138423145e14a6ab77df).
The audit reproduced **137 tests, OK** on Linux/Python 3.13.5 with a URI-capable
SQLite build and the documented import path. The default-head hosted evidence
workflow failed; later green runs on draft branches do not replace that result.
[Exact commands, environment and CI record](docs/public/STATUS.md).

## Research and active branches

| Work | Scope and present boundary |
| --- | --- |
| [Federated evidence](docs/FEDERATED_EVIDENCE_R04.md), [CodeContext](docs/CODE_CONTEXT_R05.md), [CodeTrace](docs/CODE_TRACE_R06.md) | Portable source/version and bounded static-code evidence modules on main. SQLite sidecars are separate from the encrypted vault and may contain plaintext. |
| [Peer adapters](docs/PEER_NOOSPHERE_INTEROP_R01.md) | Read-only compatibility with two independent projects named Noosphere. No shared trust, automatic Skill execution or joint service is implied. |
| [Reviewed graph weights](examples/reviewed_plasticity/README.md), [temporal memory](examples/memory_synthesis/README.md) | Independent examples with explicit provenance and review. Plaintext SQLite; no automatic Lite integration or changes to LLM weights. |
| [Noosphere 3.0 drafts](docs/public/ROADMAP.md) | Priority, Cortex, Router, versioned provenance and reviewed publication work in stacked PRs #15–24. Separate temporary fixtures; no qualified live migration or production ACL integration. |
| [OpenDot lab #25](https://github.com/Garyu-tt/noosphere-lite-mcp/pull/25) | Draft integration experiment using attributed upstream OpenDot, bounded provider calls and synthetic tasks. Connection tests are not a model-quality benchmark or a deployed core feature. |

The [connectomics catalogue](research/connectomics-r01/README.md) preserves
source and dataset distinctions. It does not redistribute a complete biological
brain or establish a conscious system.

## Ecosystem, authorship and direction

Alongside [Mikoshi](https://github.com/Garyu-tt/mikoshi)'s explicit neural-state
research, Noosphere studies persistent knowledge and evidence.
[Exoboot](https://github.com/Garyu-tt/exoboot) and
[Skrillex](https://github.com/Garyu-tt/skrillex) are the systems side of the same
project family. Cross-links express that context; each runtime's integration
status is documented separately.

Next steps are reliable source freshness, reviewed retrieval/publication,
measured scale and explicit permissions. [The roadmap](docs/public/ROADMAP.md)
defines the acceptance gates.

[Credits and acknowledgements](docs/public/CREDITS.md) ·
[Third-party notices](docs/public/THIRD_PARTY_NOTICES.md) · [AUTHORS](AUTHORS.md).
Original contributions are **GPL-3.0-or-later**. Previous MIT grants and the
acknowledgement of **Noosphere Lite MCP contributors** remain intact.

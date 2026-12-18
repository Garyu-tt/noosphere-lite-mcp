# Local installation and MCP

[Documentation](../README.md) · [Status and verification](STATUS.md)

## Install

The Lite package targets Linux and Python 3.11+. Use the dependency ranges in
[pyproject.toml](../../pyproject.toml) inside an isolated environment:

```bash
git clone https://github.com/Garyu-tt/noosphere-lite-mcp.git
cd noosphere-lite-mcp
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e .
```

## Create the encrypted journals

Prepare two mounted filesystems and substitute your own paths:

```bash
export NSL_PRIMARY=/mnt/storage-a/noosphere-lite
export NSL_MIRROR=/mnt/storage-b/noosphere-lite
export NSL_KEY_FILE="$HOME/.config/noosphere-lite/key"

python -m noosphere_lite init
python -m noosphere_lite status
```

Directories require 0700 permissions; journal and key files require 0600.
The vault validates the paths and permissions. Its default filesystem-separation
check is not proof that the devices cannot fail together. Keep an independently
secured key backup and use a separate offline/offsite backup procedure.
Loss of every key copy prevents decryption.

For disposable same-filesystem tests only, set
`NSL_DEVELOPMENT_SAME_DEVICE=1`. This explicitly disables the separation check;
it does not create independent redundancy.

## Connect a stdio MCP host

```json
{
  "mcpServers": {
    "noosphere-lite": {
      "command": "/absolute/path/noosphere-lite-mcp/.venv/bin/python",
      "args": ["-m", "noosphere_lite", "mcp"],
      "env": {
        "NSL_PRIMARY": "/mnt/storage-a/noosphere-lite",
        "NSL_MIRROR": "/mnt/storage-b/noosphere-lite",
        "NSL_KEY_FILE": "/home/you/.config/noosphere-lite/key"
      }
    }
  }
}
```

These are illustrative local paths. Match the configuration format supported by
your MCP host. The server uses stdio and does not create a public HTTP listener.
This configuration does not install a hosted ChatGPT connector or a remote bridge.
The host controls which client may invoke the tools; the core does not provide
per-agent ACL isolation.

## The 22 tools

The authoritative definitions are in [mcp_server.py](../../noosphere_lite/mcp_server.py).
Names grouped on one row remain separate tools.

| Tool | Purpose |
| --- | --- |
| `memory_add` | Add a note, decision, fact or task. |
| `memory_search` | Bounded lexical search returning compact matches. |
| `memory_suggest_links` | Unverified lexical candidates; does not create links. |
| `memory_read` | Retrieve one complete record. |
| `memory_link` / `memory_unlink` | Manage typed directed edges. |
| `memory_neighborhood` | Retrieve bounded graph neighbors. |
| `memory_context` | Assemble bounded task context with explicit trust labels. |
| `memory_source_grounded_context` | Strict source-matched candidates; no fallback to legacy notes. |
| `memory_git_anchor` | Bind a record to an approved local committed source. |
| `memory_git_status` / `memory_git_scan` | Check anchored-source drift; scan can explicitly invalidate stale records. |
| `memory_revise` / `memory_invalidate` | Revise or invalidate while marking derived descendants stale. |
| `memory_archive` | Hide a record while retaining encrypted history. |
| `memory_status` | Verify journals and report counts. |
| `memory_evidence_source_add` / `memory_evidence_propose` | Store source JSON and propose an unreviewed pointer-matched observation. |
| `memory_evidence_reject` / `memory_evidence_context` | Preserve retractions and retrieve source-matched candidates with conflict checks. |
| `memory_briefing` | Project constraints, open work and source-matched observations. |
| `memory_by_source` | Notes matching an exact stored source label. |

Search and source matching do not certify truth. Only explicit `derived_from`
links trigger staleness propagation. A source label alone does not make the
server read that file.

## Optional Git source checks

Configure operator-approved roots through `NSL_GIT_ROOTS_JSON`:

```bash
export NSL_GIT_ROOTS_JSON='{"project":"/absolute/path/to/approved-worktree"}'
```

The MCP client cannot add arbitrary roots. Git anchoring checks clean committed
files and rejects unsafe path forms. Drift checks inspect configured local
worktrees without running their code or fetching remotes.
[Full behavior and limits](../GIT_DRIFT_R03.md).

## Verification

For the full existing test discovery, use the repository root and the explicit
path needed by its standalone federation test:

```bash
PYTHONPATH="$PWD/noosphere_lite" python -m unittest discover -s tests -q
```

The current sidecar tests need a SQLite build that supports the read-only
`file:…?mode=ro` URI used during ATTACH. The audit passed with SQLite 3.46.1
compiled with `USE_URI`; another build failed. See [the complete environment and
hosted CI result](STATUS.md). That local success is not a cross-platform guarantee.

## Separate research data

Federated evidence, peer metadata, temporal memory and reviewed graph-weight
examples can write plaintext SQLite sidecars. They are not encrypted by the
NLV1 vault. Start with disposable public/synthetic inputs and keep their storage
boundary explicit. Dataset and retrieved-content rights remain those of the source.

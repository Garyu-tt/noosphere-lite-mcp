# OpenDot provider lab for Noosphere

This integration reuses **thinkwee/OpenDot** as the agent runtime, its LiteLLM
client, per-agent profiles, SQLite state, personal memory and encrypted vault.
YodaBR remains the infrastructure gateway and Noosphere remains the knowledge
store. This directory contains operator utilities, metadata and a narrow patch
for the upstream runtime; it does not implement another agent platform.

## Deployment gate

Start with **one** private-channel Slack pilot. Do not create the other 16 runtime
instances until a real Slack message has travelled through the intended OpenDot
instance and LiteLLM, and the reply has returned to the same Slack thread.
Catalogue responses, successful key authentication, mock tests and a direct LLM
smoke are separate evidence; none alone establishes that Slack works.

The current patch supports an owner-only text pilot. Peer messages are rejected
until a native runtime path preserves their origin independently of human
instructions and approvals. Collective discussions and 17 deployed bots are
not claimed by this package.

## Pinned upstream and tested dependencies

- Upstream: <https://github.com/thinkwee/OpenDot>
- Revision: `13b15c2378a3dcef1cdc63464f3e92eb347bf8d2`
- License: MIT; preserve upstream licensing when distributing the patch.
- `requirements-tested.txt`: direct dependency versions used for local Python 3.12 testing.
- `requirements-server-py313.txt`: resolved versions from the isolated Debian 13 /
  Python 3.13 text pilot, including LiteLLM, OpenAI SDK, MCP SDK and Slack SDK.

The upstream optional `rapidocr-onnxruntime` requirement rejects Python 3.13.
The text pilot omits it. Image OCR is outside this pilot's tested capabilities.
Install dependencies into the private virtualenv, never the existing host Python.

Apply the patch only to the pinned, isolated source checkout. Check the exact
revision and run `git apply --check` first. Do not update or restart existing Dots,
YodaBR, the Noosphere service, other worktrees, or unrelated systemd units.

## Files and their scope

| File | Purpose |
|---|---|
| `provider_catalog.json` | Static configuration template for 17 providers; all routes disabled until separately verified. Its initial blockers are requirements, not live deployment status. |
| `import_vault.py` | One-time private JSON import into OpenDot's native encrypted operator vault. |
| `probe_catalogs.py` | Bounded GET-only catalogue and key metadata checks; no generation, redirects or retries. |
| `check_mcp.py` | Real OpenDot `MCPHub` handshake, health check and exact synthetic-memory fixture verification. |
| `prepare_pilot.py` | Create one fresh OpenDot agent with its own native database, memory, vault and free-only profile. |
| `pilot_entry.py` | Preflight and native profile smoke, or launch the upstream OpenDot server. |
| `sandbox_pilot.py` | Run that entrypoint as UID 65534 in a transient systemd `RootDirectory`. |
| `attach_slack.py` | Verify a bot identity and attach private Slack credentials to the stopped native instance. |
| `slack-app-manifest.yaml` | One private-channel Slack application with the pilot's minimum scopes. |

## Secret handling

The credentials sheet is an operator input, not a document to insert into model
context. Transfer values programmatically to a `0600` import file in a `0700`
server directory, never through chat, Slack, shell interpolation or Git. Import
uses the native OpenDot Fernet vault and removes the plaintext input after success.
Do not upload vault files or the key file as artifacts.

Keep the operator vault separate from runtime data. The pilot receives only
`LLM_OPENROUTER`; after Slack installation it additionally receives its own
`SLACK_BOT_TOKEN` and `SLACK_APP_TOKEN`. Profiles and channel configuration store
native references such as `{{vault:LLM_OPENROUTER}}`. They never store raw keys in
SQLite. Each later provider instance must receive only its own provider key.

The filesystem sandbox mounts upstream code, dependencies and configuration
read-only, and mounts only the instance's data and the shared budget ledger for
writes. The operator vault, production repositories, host home directories and
Noosphere administrative credentials are not mounted.

## Operator workflow

Use the existing host reached through YodaBR. The root filesystem may remain
read-only; all staging belongs on its existing writable data volume.

1. Create a private staging directory containing `upstream`, `.venv-pilot`,
   `scripts`, `admin-vault`, `instances`, `evidence` and `budget`.
2. Clone and pin upstream, apply the reviewed patch, install the tested text
   dependencies into `.venv-pilot`, and run the relevant upstream regression tests.
3. Import provider keys with `import_vault.py`. The accepted source format is
   documented by that script; use `--help`. All output is metadata only.
4. Run `probe_catalogs.py --opendot-source ... --vault-dir ... --output ...`.
   `--providers` permits a focused follow-up without repeating unrelated checks.
5. Run `check_mcp.py --opendot-source ... --endpoint ... --memory-id ...` with
   the owner's verified gateway and ID of the exact synthetic fixture. It uses a temporary database and only
   the fixed synthetic record. Do not configure this administrative MCP endpoint
   as an unrestricted connector available to a model.
6. Prepare exactly one instance:

   ```bash
   .venv-pilot/bin/python scripts/prepare_pilot.py \
     --opendot-source /private/staging/upstream \
     --vault-dir /private/staging/admin-vault \
     --instance-dir /private/staging/instances/openrouter \
     --catalogue-report /private/staging/evidence/catalog-probes.json \
     --budget-dir /private/staging/budget \
     --slack-team-id YOUR_VERIFIED_TEAM_ID \
     --model liquid/lfm-3-1.7b:free
   ```

7. Run `sandbox_pilot.py --staging-root ... inspect`, then a single explicit
   `smoke --case transport`. Inspect the saved receipt and budget outcome before
   another case. `architecture` and `review` use synthetic engineering tasks.
8. The workspace owner installs the one Slack app from the manifest, creates an
   app token with `connections:write`, and invites the bot only to the private
   test channel. Import those tokens privately and derive bot identities from
   Slack `auth.test`, never by guessing IDs or using an existing Dot's token.
9. After configuring the owner/channel allowlist and both policies, use `serve`.
   The transient unit expires after 30 minutes and is not enabled at boot.
   Confirm an actual owner mention and threaded reply. Only then consider expansion.

Preparation rejects existing instance directories instead of erasing memory or
resetting counters. Smoke receipts are claimed atomically. A failed or uncertain
call is not automatically retried; its reservation remains consumed and blocks
new dispatch until the operator reconciles the outcome. Reconciliation must
preserve the reservation, its token reservation and the stopped/blocked thread.

## Cost and loop controls

The opt-in model guard is enabled by `DOT_LLM_POLICY_FILE` and
`DOT_LLM_BUDGET_DB`. A strict Slack pilot also requires this model guard. Missing,
empty, invalid or expired configuration fails closed, including newly built native
profile clients and jobs resumed after a restart.

The initial active route is an exact OpenRouter `:free` model from current
catalogue evidence. Requests set zero prompt/completion/request/image price
ceilings and disable fallback. The guard checks the serialized HTTP request,
permits at most one POST, disables SDK retries and rejects model changes, tools,
raw DEBUG logging, callbacks and secret-bearing input/output. A `422`, `503`,
timeout, cancellation or runtime streaming fallback cannot silently issue a
second request.

The private SQLite ledger reserves before dispatch with `BEGIN IMMEDIATE` and
enforces limits across processes: requests per minute/day, token reservations,
concurrency, discussion turns, discussion age and shared Slack discussion ID.
Reservations are conservative and never automatically refunded.

The pilot policy caps requests at 1/minute and 20/day, output at 256 tokens,
daily reserved tokens at 100,000, and one in-flight request. Discussion caps are
6 model calls, 50,000 reserved tokens and 15 minutes. Slack additionally limits
each thread to 4 inputs, checks the exact workspace/channel/owner, deduplicates
events and ignores self messages. `/stop` remains available after a cap is reached.
Heartbeat, automations and tools are disabled for this first text-only pilot.

The policy proof expires after six hours. Refresh current metadata before issuing
a new proof; do not extend an old timestamp or infer free access from a key alone.

## Noosphere and expansion limits

The current public Noosphere API and YodaBR catalogue do not establish per-agent
authorization boundaries. Project names, tags and search filters are not ACLs.
The MCP test verifies protocol compatibility only; the agent receives the exact
synthetic reference as context and no production credentials or unrestricted tools.

For subsequent providers, reuse OpenDot's native LiteLLM interface and profile
format. Native Gemini/Cohere/Mistral and OpenAI-compatible routes already belong
to that interface. The free-only guard initially supports verified OpenRouter and
Kilo routes; other providers must remain disabled until their actual billing
conditions and request-level limits can be enforced. Public catalogue reachability
does not validate a key, a billing tier or generation capability.

Each provider must have a separate OpenDot instance/data directory, personality,
memory, provider key and permitted Slack identity. All instances sharing a cost
budget must use the same physical ledger. Do not use multiple processes sharing
one Slack Socket Mode bot token as if events were broadcast to all of them.
Check the workspace's actual app limit before promising 17 distinct Slack apps.

## Verification

The Noosphere-side tests exercise native vault import, actual native pilot
preparation with synthetic credentials, catalogue safety, and the real MCPHub
bootstrap with a fake transport. Upstream patch tests exercise the real
LiteLLM/OpenAI serialization path, durable multi-process limits, native Slack
listeners and secret redaction, using synthetic data and mocked HTTP only.

Keep the live evidence separate: provider metadata, direct LLM result, MCP result,
Slack event/thread receipt and actual billing/quota observation. A final report
must identify which of those gates passed for every provider, and explain each
unavailable or unverified provider instead of treating metadata checks as success.

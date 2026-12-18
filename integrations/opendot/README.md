# OpenDot integration for Noosphere

This integration reuses **thinkwee/OpenDot** as the agent runtime, its LiteLLM
client, native profiles, SQLite state, personal memory and encrypted vault.
Each provider has a separate OpenDot instance. YodaBR remains the infrastructure
gateway, Slack the collaboration space, and Noosphere the shared knowledge store.
The operator utilities and narrow upstream patch extend those components;
native OpenDot remains responsible for model execution and durable agent jobs.

## R04: persistent operation

The current extension is described in [R04_ARCHITECTURE.md](R04_ARCHITECTURE.md).
It adds reviewed boot services, bounded process recovery, metadata-only free-route
maintenance, native mission/task/competence records, agent-initiated consultations
and reviewed publication into the existing Noosphere backend. It preserves each
native instance's identity, vault, memory and history. All model calls continue to
require exact free-route evidence and the existing conservative shared ledger.

The same Slack app can display the fixed agent names and emoji avatars through
`chat:write.customize`; the bot user, mentions and direct-message inbox remain
shared. Source configuration stays opt-in. The sections below are the R02/R03
historical checkpoints; their temporary runtime leases and lack of boot enablement
are superseded only for a deployment that explicitly installs and activates R04.

For a clean native checkout, use the full `patches/noosphere-r04.patch` and its
`patches/series-r04.json` manifest against the pinned upstream commit. Do not apply
the full R04 patch on top of the full R03 patch. Installation alone does not grant
production repository access, revive expired account attestations or enable paid
provider routes.

## Deployment gate and R02 checkpoint

For a new deployment, start with **one** private-channel Slack pilot. Create the
other runtime instances only after an actual Slack message has travelled through
that OpenDot instance and LiteLLM, and a reply has returned to the original Slack
thread. Catalogue retrieval, key authentication, mock tests and a direct API
smoke establish different facts and cannot replace this gate.

At the **R02 verification checkpoint on 2026-12-18**, the operator recorded:

- The OpenRouter pilot passed the real Slack message/model/thread-reply gate;
  the model response used 2,432 total tokens. The exact Slack event, thread
  permalink and provider receipt remain in the private evidence directory.
- All 17 native instance directories exist: 16 were created after the gate and
  the existing OpenRouter instance was preserved. Each new instance started
  disabled, with its own native database, memory, personality, profile and vault.
- Four further providers passed an explicit native API transport smoke through
  their own OpenDot profile and LiteLLM, as shown below.
- Additional Slack app installations, their individual Slack round trips and a
  live collective engineering discussion have **not** passed at this checkpoint.
  Seventeen prepared instances therefore do not mean seventeen working Slack bots.

| Additional provider | Native API transport | Prompt + completion = total tokens | Slack round trip |
|---|---|---|---|
| Kilo | PASS | 15 + 42 = 57 | Not yet verified |
| SEA-LION | PASS | 23 + 7 = 30 | Not yet verified |
| OpenTyphoon | PASS | 21 + 5 = 26 | Not yet verified |
| Routeway | PASS | 27 + 6 = 33 | Not yet verified |

These are individual synthetic transport results. Exact model IDs, current
account evidence, price/entitlement proofs and timestamps belong in the private
reviewed policies and receipts. They do not establish ongoing availability,
unlimited free usage or collective review quality. Kiwi and Agnes identities and
official endpoints are confirmed, but their guard work is pending at this
checkpoint; activation, generation and Slack success are not claimed for them.

## R03 extension and evidence boundaries

The R02 section above is a historical checkpoint. The R03 implementation retains
17 separate native instances and adds a [shared Slack channel transport](SHARED_SLACK_TRANSPORT.md)
to stay within the workspace's Free-plan app capacity. Two real laboratory apps
have been installed: the original OpenDot lab app and a Kilo app. The original
lab app can present multiple native instances using fixed provider headers and
aliases. These headers are not separate Slack bot accounts, mentions, profiles
or direct-message inboxes. The two original Dots remain separate and preserved.

The common transport has no model client, agent scheduler or provider vault. It
passes authenticated owner and peer envelopes to the existing native instances;
native OpenDot still owns each job, memory, model call and reply. `/agents` lists
all 17 configured identities and blocked reasons without making a model call.
An entry in that list does not establish a successful provider or Slack test.

At the later **R03 operator checkpoint on 2026-12-18**, eight providers passed a
native text smoke and a functional shared Slack round trip: OpenRouter, Kilo,
Cloudflare, SEA-LION, OpenTyphoon, Routeway, Requesty and Kiwi. Kiwi's explicit
`auto` route returned a successful 23-input/6-output-token smoke; its upstream
backend was not identified. Its shared marker was present and native provider
binding was verified, but the model printed a `ProviderID:[name]` placeholder,
so response-format compliance did not pass. These eight functional results do
not establish seventeen operational providers or permanent availability.

R03 guard code additionally covers Cloudflare, Requesty, AIHubMix, Kiwi and Agnes,
and native Gemini `generateContent` and Cohere `/v2/chat`. Gemini and Cohere have
passed offline wire/accounting tests; their actual account billing/key-type
evidence is unknown and they remain disabled without live generation. Generic
LiteLLM compatibility is not an approved free route for the remaining providers.

Keep concrete failures separate from protocol support. Kiwi's earlier direct
`minimax-m3` route returned HTTP 403; the authenticated catalogue contains `auto`
but no `hrllm`. The later `auto` test was an explicit operator selection under
valid Free-account proof, not automatic fallback, and does not identify a
particular backend. Agnes remains quarantined after a raw-usage protocol overrun.
AIHubMix requires separate verified per-key mapping/fallback evidence: a `-free`
model can otherwise be replaced by a paid route. Requesty's approved NVIDIA free
route uses current zero-price evidence and an explicit no-BYOK proof; a zero
account balance is not substituted for those controls.

Nine providers remain blocked or unactivated at this checkpoint: Gemini and
Cohere need account/key-type evidence despite offline native support; direct
NVIDIA needs free endpoint entitlement; AIHubMix needs mapping/fallback proof;
Agnes is quarantined; Ollama lacks an approved local endpoint/model; Pollinations'
observed key lacks the required Quest-only restriction; Mistral has no established
free API entitlement; AionLabs needs verified Free-account eligibility. Successful
catalogues and imported keys do not close these gates.

Native and Slack marker results must be reported independently from engineering
quality. In particular, a later Kilo engineering attempt timed out with unknown
actual usage and retained its full conservative reservation; an OpenRouter
engineering answer was contradictory. Routeway and Requesty returned engineering
answers, each exceeding 90 words; the former left an outbox/idempotency gap and
the latter's proposed test confused pending with completed work. These are not
unconditional engineering quality PASS results.

In the later paired engineering check, OpenTyphoon gave a useful synthetic
design combining idempotency keys with a stable key at the external API boundary,
in roughly 80 words. Kiwi did not establish the external API guarantee needed
for its claim and did not provide a sufficient design. These are scoped operator
findings; the independent review of all eight providers is reported separately.

A real bidirectional Cloudflare/SEA-LION exchange did pass the native peer and
Slack provenance gate: four model calls used 11,907 reported tokens, and
Cloudflare's review identified the crash-window flaw in a processed-flag design.
The hop limit ended the relay naturally; owner `/stop` then made no model call.
This verifies a bounded collective discussion and a useful concrete critique,
without promoting every model proposal to a correct or production-ready design.
The final dated evidence report must retain each result's scope and proof expiry;
the historical R02 counts above do not represent this later checkpoint.

## Pinned upstream and execution requirements

- Upstream: <https://github.com/thinkwee/OpenDot>
- Revision: `13b15c2378a3dcef1cdc63464f3e92eb347bf8d2`
- License: MIT; preserve upstream licensing when distributing the patch.
- `requirements-tested.txt`: direct dependency versions used for local Python 3.12 testing.
- `requirements-server-py313.txt`: resolved versions from the isolated Debian 13 /
  Python 3.13 text deployment, including LiteLLM, OpenAI SDK, MCP SDK and Slack SDK.
- Linux and systemd **257 or newer**, with working PID namespaces, are required
  by the supplied launcher. `PrivatePIDs=yes` was introduced in systemd 257;
  systemd may ignore it on a kernel without the required support. The entrypoint
  additionally requires its actual PID to be 1 before opening the native vault.
  See the official [systemd execution documentation](https://www.freedesktop.org/software/systemd/man/latest/systemd.exec.html#PrivatePIDs=).

The upstream optional `rapidocr-onnxruntime` requirement rejects Python 3.13.
The tested text deployment omits it; image OCR is outside this lab's verified
capabilities. Install dependencies into the private virtualenv, never the existing
host Python.

Apply the patch only to the pinned, isolated source checkout. Check the exact
revision and run `git apply --check` first. Do not update or restart existing Dots,
YodaBR, the Noosphere service, other worktrees, or unrelated systemd units.

## Files and their scope

| File | Purpose |
|---|---|
| `provider_catalog.json` | Secret-free metadata for 17 providers; all template routes remain disabled. Initial blockers describe required evidence, not current deployment status. |
| `import_vault.py` | One-time private JSON import into OpenDot's native encrypted operator vault. |
| `probe_catalogs.py` | Bounded GET-only catalogue and key metadata checks; no generation, redirects or retries. |
| `check_mcp.py` | Real OpenDot `MCPHub` handshake, health check and exact synthetic-memory fixture verification. |
| `prepare_pilot.py` | Create the first fresh native OpenRouter instance after verifying current free-model evidence. |
| `prepare_instances.py` | Prepare one selected provider or all missing native instances, disabled and without network requests; preserve existing instances. |
| `activate_instance.py` | Atomically configure one stopped instance from an already reviewed free-only policy, without a model request. |
| `pilot_entry.py` | Validate the selected provider's native profile and guard, perform one explicit smoke, or launch the upstream OpenDot server. |
| `sandbox_pilot.py` | Run that entrypoint as UID 65534 in the provider's own transient systemd root filesystem and PID namespace. |
| `attach_slack.py` | Verify a bot identity and attach that app's private credentials to its stopped native instance. |
| `slack-app-manifest.yaml` | Minimum-scope private-channel Slack app template; install separately for each approved bot identity. |
| `shared_slack_transport.py` | Single Slack listener and bounded authenticated transport for separate native instances; no model client. |
| `sandbox_transport.py` | Run that transport in its own root filesystem without provider vaults or native admin credentials. |
| `SHARED_SLACK_TRANSPORT.md` | Shared identity, owner/peer routing, configuration and verification contract. |

## Secret handling and instance isolation

The credentials sheet is an operator input, not model context. Transfer values
programmatically to a `0600` import file in a `0700` server directory, never through
chat, Slack, shell interpolation or Git. Import uses OpenDot's native Fernet vault
and removes the plaintext input after success. Do not upload vault files or the
key file as artifacts.

Keep the operator vault separate from runtime data. Each instance receives only
its own provider credential, such as `LLM_OPENROUTER` or `LLM_SEA_LION`, and has its
own vault encryption key. Slack credentials are absent during preparation. After
separate app installation, attachment adds only that instance's `SLACK_BOT_TOKEN`
and `SLACK_APP_TOKEN`. Profiles and channel configuration store native references
such as `{{vault:LLM_OPENROUTER}}`, not raw credentials in SQLite.

In shared mode, the gateway holds the shared Slack app's credentials and distinct
limited transport keys. Each native instance receives only its own transport key;
provider credentials and personal memory remain inside that instance. Existing
direct-app credentials are not copied into every participating instance.

| Instance path | Contents |
|---|---|
| `instances/<provider>/data/` | Native `dot.db`, own encrypted vault, agent memory and instance-local receipts |
| `instances/<provider>/config/llm-policy.json` | Disabled policy at preparation; reviewed single-provider policy at activation |
| `instances/<provider>/config/runtime.env` | Explicit data/policy paths and the unchanged shared ledger path |
| `instances/<provider>/config/provider.json` | Catalogue provenance and preparation metadata; not proof of activation |
| `instances/<provider>/receipt.json` | Preparation/activation state and native identity references |
| `budget/budget.sqlite3` | One physical ledger shared by all activated instances |

The sandbox mounts upstream code, dependencies and the instance's configuration
read-only. Only its own data and the shared ledger are writable. Each provider
has a separate root filesystem, unit and loopback port; the native OpenDot API
is bound to `127.0.0.1` and retains its own access-token authentication. Its file
operations see the instance's mounted filesystem. The operator vault, another
instance's vault, production repositories, host home directories and Noosphere
administrative credentials are not mounted.

The runtime uses `PrivatePIDs=yes` and `PrivateIPC=yes` in addition to filesystem
isolation. Because the lab processes share an unprivileged host UID for the shared
ledger, `ProtectProc=invisible` alone is insufficient to separate their processes.
The PID-1 entrypoint check is mandatory. Network access remains available for the
approved provider and Slack connections; no host administrative API is provided.

## First-pilot workflow

Use the existing host reached through YodaBR. The root filesystem may remain
read-only; all staging belongs on its existing writable data volume. These steps
remain the prerequisite for a fresh deployment even though the recorded R02
deployment has already passed them.

1. Create a private staging directory containing `upstream`, `.venv-pilot`,
   `scripts`, `admin-vault`, `instances`, `evidence` and `budget`.
2. Clone and pin upstream, apply the reviewed patch, install the tested text
   dependencies into `.venv-pilot`, and run the relevant upstream regression tests.
3. Import provider keys with `import_vault.py`. The accepted source format is
   documented by that script; use `--help`. Output contains safe metadata only.
4. Run `probe_catalogs.py --opendot-source ... --vault-dir ... --output ...`.
   `--providers` permits a focused follow-up without repeating unrelated checks.
5. Run `check_mcp.py --opendot-source ... --endpoint ... --memory-id ...` with
   the owner's verified gateway and ID of the exact synthetic fixture. It uses
   a temporary native database and reads only that fixed synthetic record after
   protocol discovery and health checks. Do not expose the administrative MCP
   tool catalogue to a model as an unrestricted connector.
6. Prepare exactly one instance with a current, explicitly selected free model:

   ```bash
   .venv-pilot/bin/python scripts/prepare_pilot.py \
     --opendot-source /private/staging/upstream \
     --vault-dir /private/staging/admin-vault \
     --instance-dir /private/staging/instances/openrouter \
     --catalogue-report /private/staging/evidence/catalog-probes.json \
     --budget-dir /private/staging/budget \
     --slack-team-id YOUR_VERIFIED_TEAM_ID \
     --model EXACT_MODEL_ID_FROM_CURRENT_EVIDENCE:free
   ```

7. Run `sandbox_pilot.py --staging-root ... --provider openrouter inspect`, then
   one explicit `smoke --case transport`. Review the receipt and ledger before
   another case. `architecture` and `review` use synthetic engineering tasks.
8. The owner installs the pilot Slack app, creates its app token with
   `connections:write`, and invites the bot only to the private test channel.
   Import tokens privately through `attach_slack.py`; derive bot/user identities
   from `auth.test`, never from an existing Dot's token or a guessed identifier.
   `--app-id` records a separately verified app ID; it does not enable peer mode.
9. Configure the owner/channel allowlist and both policies, then run `serve`.
   The transient unit expires after 30 minutes and is not enabled at boot.
   Verify an actual owner mention and the reply in the same thread, and retain
   the evidence before preparing other instances.

`prepare_pilot.py` rejects an existing instance directory. An operator may choose
a different exact free model from fresh evidence after a failed attempt, but
there is no automatic model substitution or retry.

## Expansion after the Slack gate

### Prepare missing native instances

```bash
.venv-pilot/bin/python scripts/prepare_instances.py \
  --opendot-source /private/staging/upstream \
  --vault-dir /private/staging/admin-vault \
  --instances-dir /private/staging/instances \
  --budget-dir /private/staging/budget \
  --all-missing
```

Use `--provider kilo` instead of `--all-missing` for one selected provider.
Preparation uses native agent/profile APIs in a fresh process, creates a fresh
database and vault key, and copies only that provider's credential. It does not
clone the OpenRouter database or vault across providers. Existing target
directories are skipped without being rewritten; each new instance is published
independently and atomically. One failed preparation does not erase another
instance or reset the shared ledger.

Every newly prepared instance has `enabled=false`, `inference_allowed=false`,
empty model/endpoint selection, no Slack keys, heartbeat disabled, no active
automations and deny decisions for the tools registered during preparation.
Lab runtime enforcement sends an empty tool schema and denies execution before
approval or MCP dispatch. For a valid lab run, it also completes an existing
all-deny policy with missing denials for extensions registered after preflight;
it never silently overwrites explicit or malformed decisions. A missing credential or unresolved route still
permits registration of a blocked native instance. `inspect`, `smoke` and `serve`
refuse a disabled instance; preparation alone is not activation or live testing.

### Activate one reviewed route

First verify the exact model, relevant prices or hosted-free entitlement, account
quota, output-token semantics and credential binding. Keep account evidence and
operator attestations private. All active policies must use the same physical
ledger and the same global limits. Stop only this integration's lab units and
wait for them to be fully stopped; the activation utility checks their state and
does not stop unrelated services.

```bash
.venv-pilot/bin/python scripts/activate_instance.py \
  --staging-root /private/staging \
  --provider kilo \
  --policy /private/staging/evidence/kilo-reviewed-policy.json
```

Activation locks the instances directory, checks the existing ledger binding,
and works on a disposable copy of the selected instance. The native policy parser
must accept exactly one route for that provider, and the native profile must refer
to its own vault label. The transaction preserves the existing agent, memory,
credential and any already attached own Slack configuration. An atomic exchange
publishes the new profile/policy. It makes no API request and never opens or
reinitializes the shared ledger; the R02 expansion preserved its existing history.

Review `committed`, `durability_confirmed` and `old_instance_removed` in the
receipt. A failure before exchange preserves the original instance. A cleanup
failure after exchange leaves the new configuration committed and is reported
accordingly; it must not be interpreted as a rollback.

Run the selected provider's `inspect`, then one explicit native smoke:

```bash
.venv-pilot/bin/python scripts/sandbox_pilot.py \
  --staging-root /private/staging --provider kilo inspect
.venv-pilot/bin/python scripts/sandbox_pilot.py \
  --staging-root /private/staging --provider kilo smoke --case transport
```

Smoke cases are claimed atomically in the instance's data directory. Do not delete
a failed receipt to trigger another attempt or replace the ledger with a fresh
file. Install/attach a separate Slack app only after reviewing the provider result
and workspace capacity, then perform that instance's own Slack round trip before
claiming it is available in Slack.

Alternatively, after that review, register the instance in the existing shared
transport with its own limited transport key. Its API smoke and actual shared
Slack round trip remain required; it does not need another installed Slack app.

## Service lifetime and evidence expiry

Both sandbox launchers create transient `systemd-run --collect` units with
`Restart=no`. For `serve`, their default `RuntimeMaxSec` is **1,800 seconds**.
The operator can explicitly select `--runtime-seconds SECONDS` in the range
1–86,400, only with `serve`. This changes the process lifetime, not a model quota,
proof timestamp, automatic retry rule, boot setting or restart policy. `inspect`
and `smoke` remain limited to 150 seconds; the gateway `check` remains 30 seconds.

At the bounded R03 handoff, the operator verified all eight tested native units
and the gateway actually `Active/Running` with 86,400-second lifetimes, and
unsigned native ingress was rejected with HTTP 401. This is a recorded service
observation, not a continuing uptime promise. Boot enablement, automatic model
jobs and automatic restart were not added.

For example, after the provider's normal preflight and reviewed activation:

```bash
.venv-pilot/bin/python scripts/sandbox_pilot.py \
  --staging-root /private/staging --provider kilo serve --runtime-seconds 3600
.venv-pilot/bin/python scripts/sandbox_transport.py \
  --staging-root /private/staging serve --runtime-seconds 3600
```

This remains a manually operated laboratory session. It does not install a boot
service, cron task, automatic renewal or unattended recovery. A process may stay
alive after its free-access evidence expires and return a fixed blocked notice;
the transport's `/agents` command still needs no model call. Conversely, a
transient unit can stop before its proof expires. Restarting a native unit runs
the existing preflight again and requires fresh valid evidence.

The effective model deadline is the earliest required route, account, pricing
or output-accounting proof. General proof windows are capped at 24 hours;
Requesty, AIHubMix routing evidence and native Gemini/Cohere evidence have tighter
one-hour bounds. Refresh the actual observations and review the exact key/model
binding; changing an old timestamp is not renewal. Preserve the same ledger and
transport state across a reviewed restart, including uncertain reservations and
stopped threads.

## Verified guard routes and cost controls

The five providers verified at the R02 checkpoint use the existing native
OpenDot/LiteLLM client with these explicit request contracts:

| Provider | Required free-access evidence | Serialized output cap |
|---|---|---|
| OpenRouter | Exact `:free` model, zero applicable prices, free quota and no paid fallback | `max_tokens` |
| Kilo | Exact approved `:free` model and zero applicable prices | `max_tokens` |
| Routeway | Exact `:free` model, zero applicable prices and own vault binding | `max_completion_tokens` |
| OpenTyphoon | Official research-showcase route plus current account/key proof of no paid service or fallback | `max_tokens` |
| SEA-LION | Official POC trial route plus current account/key proof of no paid service or fallback | `max_completion_tokens` |

Kiwi/Agnes work and other provider capabilities must be assessed separately;
an endpoint entry or general LiteLLM compatibility is not an activation proof.
Hosted-free evidence is an account entitlement, not an invented zero-price
catalogue entry. Its effective expiry is the earlier of model/service evidence
and account proof, with evidence windows bounded to 24 hours by the guard.
Refresh actual evidence; do not extend an old timestamp or infer free access from
successful authentication alone.

The opt-in guard requires `DOT_LLM_POLICY_FILE` and `DOT_LLM_BUDGET_DB`. A strict
Slack lab also requires the model guard. Missing, empty, invalid or expired
configuration fails closed, including new native profile clients and resumed
jobs. The guard checks the serialized endpoint, model, credential and exact
provider-specific output field, validates raw usage before SDK normalization,
and rejects unsupported tools, model changes, callbacks, raw DEBUG logging and
secret-bearing input/output. OpenRouter additionally sends zero
prompt/completion/request/image price ceilings with fallback disabled.

The reviewed **R02 policy values** are operator limits, not claims about provider
allowances or universal source-code defaults:

| Scope | R02 bound |
|---|---|
| All instances together | 6 requests/minute; 30 requests/day; 400,000 reserved tokens/day; 2 requests in flight |
| Each provider | 2 requests/minute; 20 requests/day; 200,000 reserved tokens/day; 1 request in flight |
| Each model response | At most 1,024 output tokens, with required evidence covering reasoning output |
| Each shared discussion | 8 model calls; 150,000 reserved tokens; 900 seconds |
| OpenTyphoon input | At most 7,168 input tokens, leaving 1,024 output tokens within its reviewed 8,192-token request boundary |

Provider/account limits may be tighter and remain binding. The SQLite ledger
reserves before dispatch under `BEGIN IMMEDIATE`, applies limits across processes
and providers, and uses a shared Slack discussion identity. All instances retain
the same physical ledger, including earlier requests and conservative reservations;
changing a profile or restarting an instance does not reset them.

Each guarded call permits at most one HTTP POST, with SDK/provider retries,
redirects and automatic fallback disabled. Errors, timeouts, cancellation and the
native stream-to-chat fallback cannot issue an unnoticed second request. Fixed,
redacted failure notices reach Slack without masquerading as model answers or
feeding a peer loop. An empty answer with validated usage is accounted for once
and produces a fixed notice rather than a retry.

An uncertain reservation blocks all new dispatch, including another provider's
already reserved request that has not yet reached the wire. Requests already sent
may finish. Pending reservations retain their concurrency slots. Reconciliation
is an explicit operator action and must preserve accounting history and the
blocked/stopped discussion; reservations are never automatically refunded.

## Native peer discussion: disabled by default

This section describes the separate direct Slack app mode. Shared-app transport
uses its own authenticated instance namespace and roster, as specified in
[SHARED_SLACK_TRANSPORT.md](SHARED_SLACK_TRANSPORT.md); it does not fabricate Slack
bot/user/app identity triples.

The patch provides a native peer-message path, separately tested offline. Slack
peers remain disabled unless the operator explicitly sets `allow_peer_messages`
and verified `self_app_id` / `trusted_peers` mappings. Each trusted peer is an
exact `(bot_id, user_id, app_id)` triple matched against Slack event identity;
message text or claimed metadata alone cannot establish that identity.

The owner starts a new root message and mentions each intended participant so
each instance records its own owner-started binding to the same Slack thread.
A peer cannot create that binding, open another discussion, impersonate the owner
or approve tools. Peer messages must address the receiving instance, match the
discussion metadata and pass hop, turn, age and deduplication checks. The adapter
retains `thread_ts`, isolates native bindings by channel/thread and ignores its
own outputs. The owner can send `@Bot /stop` in the same thread even after turn
limits are reached; this is a message to the bot, not an installed slash command.

Accepted peer input follows native `runtime.on_peer_message`, with a durable
`peer_message` job and separate `peer` provenance in storage and context. It does
not enter the human instruction, approval or busy-run human-message path.
Heartbeat, automations, repository access and tools stay disabled. Within those
bounds, agents can choose their own proposals, criticisms and whom to address;
the operator utilities do not prescribe an architectural answer or a fixed debate.

Enable peer mode only after each participating app's own Slack round trip and
identity checks pass. Offline provenance/loop tests do not establish a successful
live collective discussion. That live gate is still open at the R02 checkpoint.

## Noosphere access and Slack capacity

The current public Noosphere API and YodaBR catalogue do not establish per-agent
authorization boundaries. Project names, tags and search filters are not ACLs.
The operator MCP check verifies the real protocol and retrieval of the exact
synthetic reference. Agents receive that reference as context, without production
credentials or unrestricted MCP tools. Repository or infrastructure access needs
separate owner authorization and an enforceable boundary for each specialization.

The verified path is actual OpenDot `MCPHub` through existing YodaBR to the exact
synthetic Noosphere note. Each runtime currently receives its own native copy of
that shared fixture. This does not grant live broad Noosphere access, shared
writable production memory or per-agent production ACLs; those remain off in
the initial lab.

All 17 native instances can be prepared independently of Slack app capacity.
Each distinct Slack bot account requires its own approved app and credentials;
multiple Socket Mode processes using one bot token must not be treated as a
broadcast mechanism. The common transport instead uses one listener and fixed
aliases to reach separate native instances. It can display all their statuses
and route approved participants without claiming 17 distinct bot accounts.
Check installed apps and the workspace's actual plan while preserving the two
original Dots and existing integrations.

Slack documents a [limit of 10 third-party or custom apps on Free](https://slack.com/help/articles/115002422943-Usage-limits-for-free-workspaces).
A [paid-plan trial returns to Free and its limits when it ends](https://slack.com/help/articles/202878523-Try-a-paid-Slack-plan-for-free)
unless the owner separately upgrades. Temporary trial capacity is not permanent
capacity. This integration does not authorize a paid Slack upgrade or removal of
existing applications to make room.

## Verification and evidence

The Noosphere-side tests exercise native encrypted-vault import, fresh native
instance preparation, profile activation, catalogue safety, sandbox boundaries
and real MCPHub bootstrap with a fake transport. Activation tests use synthetic
keys and the actual native database/profile APIs, check ledger bytes and inode,
and cover both failure before exchange and incomplete cleanup after commit.
Upstream patch tests exercise LiteLLM/OpenAI wire serialization, raw usage,
different provider policies sharing one ledger, bounded parallelism, native Slack
listeners, peer provenance and secret redaction using synthetic data and mocked
HTTP. They do not contact providers or install Slack apps.

Keep live evidence distinct: provider metadata, direct native LLM result, MCP
result, Slack event/thread receipt, collective-review transcript and actual
billing/quota observations. Record the exact tested source and policy versions.
A final report must show which gates passed for every provider and give a reason
for each unavailable or unverified one. The R02 checkpoint above records five
verified native provider connections, one verified Slack bot and 17 prepared
instances; it does not close the remaining Slack and collective-review gates.

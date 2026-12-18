# Shared Slack transport for separate native OpenDot instances

This opt-in transport addresses Slack Free's [ten installed apps limit](https://slack.com/help/articles/115002422943-Usage-limits-for-free-workspaces). One existing laboratory Slack app can display the work of multiple native OpenDot instances. Every provider retains its own native database, memory, personality, vault, profile, process and free-only LLM policy. This is a channel transport, not an agent platform.

The gateway imports no OpenDot runtime and contains no model client. It cannot select models, execute tools, read provider vaults, change native policies, or use the native administrative API. YodaBR remains the existing infrastructure control plane and Noosphere knowledge gateway. Its privileged infrastructure tools are not exposed through this transport.

**Implementation is opt-in. Passing the offline suite or receiving an HTTP admission acknowledgement does not prove a live Slack discussion.** Deployment, owner test, real thread replies and collective review must be verified separately. Existing Kilo and the two earlier Dot apps need not be uninstalled. Only one listener may own the shared laboratory app connection when switching from its direct OpenDot channel to this transport.

## Visible identity and commands

Messages use fixed text headers, for example `Forge · Kilo [OpenDot]`. The gateway never supplies `username`, `icon_url` or `icon_emoji`, so it does not depend on new `chat:write.customize` permissions. Different headers remain messages from one Slack app, with one real bot user and one real mention. Separate Slack profiles and separate DMs are not claimed.

The owner uses ordinary mentioned messages in the allowlisted private test channel:

```text
@OpenDot /agents
@OpenDot openrouter: Review this synthetic queue design.
@OpenDot discuss openrouter,kilo: Compare idempotency keys and an outbox.
@OpenDot kilo: Challenge the last proposal.
@OpenDot /stop
```

`@OpenDot` denotes the existing app's real Slack mention. Provider names are literal, fixed aliases. `/agents` is a text command after that mention; the gateway does not register a new Slack slash command or request the `commands` scope. It lists all 17 provider identities and their configured enabled/disabled status and fixed blocked reason, without contacting any model.

The initial owner message must be the root of a new thread and explicitly name all initial participants. A follow-up can address a subset but cannot expand that roster or extend its deadline. Agents may choose a recipient from the owner-approved roster by putting this exact optional line first in their reply:

```text
[to:kilo]
Please challenge the lease-expiry assumption in this proposal.
```

The native channel validates and removes an explicit leading routing line. Multiple targets use commas. Without this line, an answer to an owner message stays in Slack; an answer to an authenticated native peer message returns only to that peer's immutable source instance. This default uses the durable native job's provenance, never names or instructions found in the message text. To finish a peer exchange without another peer call, start the answer with `[done]` followed by whitespace and nonempty text. Inline or quoted routing markers do not select recipients; malformed or empty control markers are rejected. The same participant, hop, turn, time and stop limits apply after destination selection.

Content and reasoning remain the agents' responsibility; the transport does not impose a debate script, reviewer role order, model selection or automatic retry.

## Private operator configuration

Use the existing pinned OpenDot virtualenv, which contains Slack Bolt/SDK and aiohttp. Checking a file is offline and does not create routing state or connect to Slack:

```bash
python /app/shared_slack_transport.py check --config /config/transport.json
python /app/shared_slack_transport.py serve --config /config/transport.json
```

`serve` requires an unprivileged user, no inherited HTTP/HTTPS/ALL proxy variables, and a successful Slack `auth.test` matching the configured workspace, bot ID and user ID. Incoming events must also match the configured app ID. The service binds only `127.0.0.1`. Socket Mode reconnection is transport recovery; event deduplication prevents it from replaying inference.

The following is a **synthetic, fully disabled routing example**, not server configuration. Replace Slack identities with owner-verified values only in private operator files. All 17 rows are required.

```json
{
  "schema_version": 1,
  "enabled": true,
  "team_id": "TEXAMPLE123",
  "channel_ids": ["CEXAMPLE123"],
  "owner_user_ids": ["UOWNER123"],
  "self_user_id": "UBOT123",
  "self_bot_id": "BBOT123",
  "self_app_id": "AAPP123",
  "slack_credentials_file": "/config/slack.json",
  "state_path": "/data/transport.sqlite3",
  "listen_port": 19099,
  "max_dialog_seconds": 900,
  "max_hops": 3,
  "max_turns_per_thread": 8,
  "max_text_chars": 12000,
  "instances": [
    {"instance_id":"gemini","enabled":false,"blocked_reason":"not_configured"},
    {"instance_id":"openrouter","enabled":false,"blocked_reason":"not_configured"},
    {"instance_id":"cloudflare","enabled":false,"blocked_reason":"not_configured"},
    {"instance_id":"nvidia","enabled":false,"blocked_reason":"not_configured"},
    {"instance_id":"kilo","enabled":false,"blocked_reason":"not_configured"},
    {"instance_id":"opentyphoon","enabled":false,"blocked_reason":"not_configured"},
    {"instance_id":"requesty","enabled":false,"blocked_reason":"not_configured"},
    {"instance_id":"sea_lion","enabled":false,"blocked_reason":"not_configured"},
    {"instance_id":"aihubmix","enabled":false,"blocked_reason":"not_configured"},
    {"instance_id":"ollama","enabled":false,"blocked_reason":"not_configured"},
    {"instance_id":"pollinations","enabled":false,"blocked_reason":"not_configured"},
    {"instance_id":"routeway","enabled":false,"blocked_reason":"not_configured"},
    {"instance_id":"kiwi","enabled":false,"blocked_reason":"not_configured"},
    {"instance_id":"agnes","enabled":false,"blocked_reason":"not_configured"},
    {"instance_id":"cohere","enabled":false,"blocked_reason":"not_configured"},
    {"instance_id":"mistral","enabled":false,"blocked_reason":"not_configured"},
    {"instance_id":"aionlabs","enabled":false,"blocked_reason":"not_configured"}
  ]
}
```

An explicitly activated route replaces its corresponding row, using that native instance's existing loopback port:

```json
{
  "instance_id": "openrouter",
  "enabled": true,
  "blocked_reason": null,
  "endpoint": "http://127.0.0.1:21001",
  "credential_file": "/config/openrouter.key"
}
```

The port above is an example, not a discovery mechanism. Only canonical `http://127.0.0.1:PORT` endpoints are accepted; no credentials, paths, query strings, redirects, DNS names, arbitrary hosts or dynamic endpoint selection are allowed. Disabled routes must omit the endpoint and credential file, so their credentials are never loaded.

`/config/slack.json` has exactly `schema_version: 1`, `bot_token`, and `app_token`. It contains only the existing laboratory app's Slack credentials. Each enabled provider has a distinct randomly generated **raw 32-byte transport key**; this is neither its provider API key nor its OpenDot administrative token. The gateway holds one copy and that provider's native instance holds another. Sharing one transport key among providers is rejected.

All configuration and credential files must be mode 0600, with immediate parent directories mode 0700, readable by the service user; no symlinks or hardlinked files. The gateway checks file bytes again before admission and each live dispatch. An operator change or key rotation requires an explicit restart. No live roster or key hot-swap occurs.

Fixed disabled reasons include `not_configured`, `pending_activation`, `native_policy_disabled`, `disabled_pending_evidence`, `credentials_missing`, `catalog_unavailable`, `free_boundary_unverified`, `quota_exhausted`, `rate_limited`, `native_endpoint_unavailable`, `provider_unavailable`, `access_denied`, and `usage_overrun`. Select the reason supported by current evidence. An enabled transport row alone is not evidence that inference is free or available.

## Native policy attachment

The native Slack test policy keeps the real shared app IDs, exact test channel and owner allowlist. It gains an explicit transport section:

```json
{
  "schema_version": 1,
  "namespace": "shared_slack_transport",
  "instance_id": "openrouter",
  "credential_file": "/data/transport/credential.key",
  "outbound_url": "http://127.0.0.1:19099/transport/slack/v1/outbound",
  "peer_instance_ids": ["kilo"]
}
```

This object is the value of the native Slack policy's `transport` field. Direct Slack peer settings remain `allow_peer_messages: false` and `trusted_peers: []`; fake Slack bot/user/app triples are never created. Native `peer_instance_ids` must cover the explicitly permitted discussion participants. Configure the native hop, text, turn and time ceilings consistently with the gateway. The native credential directory is owned by the native runtime UID with mode 0700, and the raw key file has mode 0600.

The native module is `opendot.channels.slack_transport`. Its dedicated inbound endpoint uses the limited transport key and cannot authorize native administrative, vault, profile or generic user-message endpoints. The owner and peer paths remain distinct: peer input creates native `role=peer`, `source=peer_message`, durable jobs and immutable source-instance/native-message provenance. It never uses approval, human-command or busy-human-message semantics.

### Optional compact native lab prompt

For a provider with a small context window, the operator can merge `"compact_prompt": true` into that stopped instance's existing native `noosphere_lab` key-value record. The default is off. This uses `opendot.lab_prompt` only for a currently valid Slack lab binding, its own single-agent direct thread, a native owner or peer source, and a policy denying every registered tool. Other runs keep the original prompt.

Preparation records tool denials before server startup imports every extension. For an authenticated lab run, the native runtime completes an existing all-deny policy with denials for newly registered tools; it adds missing entries only and does not overwrite explicit or malformed decisions. This enforcement is independent of compact mode. Every lab run still sends an empty tool schema and denies tool execution before approval or MCP dispatch, even if a provider returns a tool call.

The compact builder retains native identity, SOUL, responsibility and context, USER/MEMORY notes, journal, peer roster, conversation history and non-tool extension context. It omits guidance for unavailable tools and the unrelated app interface. It makes no model-based compaction request and never trims memory or history to force a request through. The existing conservative UTF-8 input guard still rejects oversized input. Synthetic native tests for the OpenTyphoon fixture measured an initial upper bound of 5,110 and a bounded peer follow-up of 5,880 against its 7,168 input cap; longer conversations can still reach that cap.

## Wire and delivery semantics

Native ingress is `POST /transport/slack/v1/inbound`. Gateway output ingress is `POST /transport/slack/v1/outbound`. Both are loopback-only, bounded JSON endpoints. Headers are `X-OpenDot-Instance`, `X-OpenDot-Timestamp`, `X-OpenDot-Nonce`, and `X-OpenDot-Signature`.

The timestamp is an integer Unix time within 60 seconds. The nonce is 32 lowercase hexadecimal characters and has persistent replay protection. HMAC-SHA256 signs these bytes, followed immediately by the exact HTTP body:

```text
v1\n<inbound|outbound>\n<instance_id>\n<timestamp>\n<nonce>\n
```

Signatures are 64 lowercase hexadecimal characters. JSON duplicate keys, non-finite numbers, unexpected fields, wrong scope or wrong identity are rejected. The shared discussion ID remains the first 24 hexadecimal characters of SHA256 of `team_id|channel_id|thread_ts`, matching the native shared LLM ledger.

Owner ingress records the full immutable roster, original owner and deadline. Peer source is derived from the native sender's authenticated transport identity, not from its text or display name. A peer envelope uses the real Slack timestamp returned after publishing the source reply. Initial outputs wait for every selected native instance to acknowledge its owner-root binding, avoiding a fast-agent race.

HTTP responses contain only `{"status":"accepted"}` or `{"status":"ignored"}`. Gateway `accepted` means durable transport admission, not successful Slack publication. Output delivery runs in a bounded set of at most 32 transport tasks. Full text is redacted before Slack chunking. All chunks must be posted successfully before any peer is invoked. Slack echoes from the shared bot are ignored.

The gateway uses one POST per native delivery, disables redirects and automatic SDK HTTP retries, and never retries inference. If native or Slack delivery becomes ambiguous, it stops that discussion and sends best-effort native stop controls. Pending receipts found after restart are marked uncertain; they are not replayed. A new owner thread is required after an uncertain delivery. Reconnecting Socket Mode is allowed because durable logical event/message deduplication is separate from network nonces.

The small routing database contains only discussion scope, participants, expiry, stopped state, counters, event/message hashes, status and nonce receipts. It contains no conversation text, provider secret, agent memory or token accounting. Its file lock prevents another gateway from owning the same state file. Keep this database across service restarts.

The gateway enforces owner scope, a maximum 900-second lifetime, configured hop limit and at most eight native message deliveries per discussion. Native free-only policies, quotas, uncertainty handling, concurrency and the existing shared physical token ledger remain authoritative. The gateway does not open or reset that ledger. Current native budgets are operator configuration, not constants in this transport.

## Sandbox contract

The operator-owned `sandbox_transport.py` launcher is separate from this module. Reuse the existing host and systemd sandbox approach. Mount only the gateway script/runtime read-only, its private `/config` read-only, and its own `/data` read-write. No native instance database, provider vault, native admin token, production repository or infrastructure credential belongs in this root filesystem.

Use an unprivileged service UID, `NoNewPrivileges`, no capabilities, private devices, private IPC and a PID namespace. The native deployment already requires systemd 257+ for `PrivatePIDs`; retain that separation for the gateway. The network namespace must permit the fixed native loopback ports and Slack's documented SDK connection; configuration must not inherit an HTTP proxy. The Python process contains no model API client. Native instances continue enforcing their own root filesystem, own vault, disabled tools and free-only policy.

The launcher is a transient session, with `Restart=no` and no boot enablement or cron task. Its `serve` duration defaults to 1,800 seconds. An explicit `--runtime-seconds SECONDS` is accepted only with `serve`, for 1–86,400 seconds; `check` retains its 30-second ceiling. The native launcher has the same serve-duration option, while inspect/smoke stay at 150 seconds. This option changes only `RuntimeMaxSec` and does not refresh free-access proofs or alter token budgets. A running gateway can still answer `/agents` while expired native evidence blocks inference. A native restart re-runs preflight and requires valid evidence. Manual handoff must preserve the routing database, physical shared ledger, uncertain reservations and stopped discussions.

## Verification

Run the transport suite using the existing OpenDot environment:

```bash
python -m pytest -q tests/test_opendot_shared_slack_transport.py
```

For a staged layout, set `OPENDOT_SHARED_TRANSPORT_SCRIPT` to the exact staged script path. Tests use synthetic keys and injected native/Slack adapters; they prohibit external socket connections. They cover HMAC interoperability vectors, owner scope, initial binding barrier, peer identity, immutable roster, deduplication across event types and restart, TTL/hops/turn caps, stop after limits, failed-delivery handling, secret redaction, configuration/key revocation, exact native POST behavior and the HTTP admission boundary.

Live acceptance still requires `/agents` in the test channel, a native owner reply, an actual source reply followed by a native peer reply in the same Slack thread, and owner `/stop`. Check real Slack messages and the existing native/ledger evidence. Two synthetic participants are sufficient for the first shared-transport test; expand only after this path succeeds.

At the R03 operator checkpoint on 2026-12-18, eight native instances completed functional shared Slack round trips: OpenRouter, Kilo, Cloudflare, SEA-LION, OpenTyphoon, Routeway, Requesty and Kiwi. Kiwi's marker and authenticated provider binding passed, while its model-generated `ProviderID:[name]` placeholder failed the requested output format. A real Cloudflare/SEA-LION exchange also completed authenticated peer jobs in both directions: four model calls, 11,907 reported tokens, and a review that identified a processed-flag crash-window flaw. The hop cap ended the relay, and subsequent owner `/stop` made no model call. These are scoped observations, not seventeen active providers, separate Slack identities for every header, or a permanent correctness/uptime guarantee. Nine providers remained blocked or unactivated, and all later requests still require current free-access proof and available budget.

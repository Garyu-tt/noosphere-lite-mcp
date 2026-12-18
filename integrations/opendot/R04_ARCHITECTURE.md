# R04: bounded native OpenDot collaboration

This document describes source contracts and offline verification. Current
deployment, provider access, Slack outcomes and engineering quality belong in
the operator's dated evidence report.

## Source package

The upstream base is [thinkwee/OpenDot, commit
13b15c2378a3dcef1cdc63464f3e92eb347bf8d2](https://github.com/thinkwee/OpenDot/commit/13b15c2378a3dcef1cdc63464f3e92eb347bf8d2).
That commit was verified in the local repository before packaging.

[patches/noosphere-r04.patch](patches/noosphere-r04.patch) is the **complete R04
patch against that original revision**. It includes the earlier laboratory
guards and the native Noosphere additions. Apply it to a clean, isolated
checkout of the original revision; applying it over the R03 patch is unsupported.
[patches/series-r04.json](patches/series-r04.json) records the patch digest and
the SHA-256 of all 20 affected files. The earlier `noosphere-pilot.patch` and
`series.json` remain historical R03 artifacts. Preserve
[the upstream MIT license](patches/UPSTREAM_LICENSE).

In an isolated checkout already pinned to the stated commit:

```bash
git apply --check /path/to/noosphere-lite-mcp/integrations/opendot/patches/noosphere-r04.patch
git apply /path/to/noosphere-lite-mcp/integrations/opendot/patches/noosphere-r04.patch
```

Packaging verified clean application, exact bytes for every affected file,
unchanged unrelated upstream files, and source-only reverse application on a
temporary tree. It made no provider or Slack requests and opened no deployed
instance database or budget ledger.

## Existing components and ownership

| Component | R04 responsibility and boundary |
|---|---|
| Native OpenDot instance | Own agent identity, profile, encrypted vault, SQLite database, MEMORY/SOUL/USER, history and durable jobs. Provider credentials remain in that instance. |
| Native `noosphere.py` | Task, claim, lease, evaluation and proposal metadata in the existing authority instance's KV. The configured authority is the existing OpenRouter instance. Actual execution remains a native durable job in the selected recipient. |
| Native control and availability | An explicitly registered loopback HMAC endpoint exposes bounded metadata operations. Other instances expose their own profile/source/availability and admitted mission-job status; the authority additionally exposes MissionStore. Controller keys are distinct from transport and native admin credentials. |
| [Shared Slack transport](shared_slack_transport.py) | One listener, fixed aliases, authenticated per-instance delivery, visible identities and a metadata-only mission outbox. It holds Slack/transport credentials and performs no model calls. |
| [Coordinator](coordination.py) | Connects verified native source receipts, availability, task claims and signed delivery. It supplies no provider implementation and executes no model text as code. |
| [Lifecycle manager](service_manager.py) | Maintains only reviewed laboratory units, with ownership checks and persistent restart backoff. Reviewed installation and boot activation remain separate operations. |
| [Knowledge publisher](publish_knowledge.py) | Publishes independently reviewed synthetic proposals through the existing Noosphere memory API. It creates no alternate knowledge database. |

YodaBR remains the infrastructure gateway. Broad infrastructure tools and broad
Noosphere retrieval are outside the laboratory agent scope. The native runtime
continues sending no tool schema and denies tool execution. Signed mission
markers `[to:alias]`, `[task:...]` and `[share:...]` request only the already
authorized consultation/proposal operations.

## Mission provenance, selection and reservations

The owner authorizes a bounded mission with a participant roster, competencies,
collection grants and limits. Content and reasoning remain free-form. The
operator default is four model attempts per mission, a maximum 24-hour mission
and a 150,000-token reservation ceiling; private policies can impose tighter
limits.

When opening a new mission, the coordinator reads each configured instance's
profile independently. Unavailable peers are recorded in `profile_unavailable`
and omitted from that mission's participants and every collection role; signed
mission grants are installed only for the resulting roster. The OpenRouter
authority must be available: omission never creates an alternative authority
store. A peer that becomes reachable later remains outside the current roster
and cannot receive a qualification or claim merely because its availability
snapshot is ready. It needs inclusion in a later authorized mission. Omission
does not delete the instance's personal database, profile, vault or memory.

Selection uses current profile-bound evaluations plus trusted availability.
An explicit qualification task permits a named participant to produce evidence
without inventing a prior score. Deterministic oracle results identify the actual
verifier; they do not imply human review or general engineering competence.
Owner-scoped verified evaluations can be reused for up to 30 days when their
profile binding and a later mission's reuse grant still match.

Claims permanently reserve the full permitted request envelope before dispatch.
The authority binds deterministic native job/thread IDs before sending the
signed message. Native admission validates the mission grant, profile, complete
roster, lease, depth and initiator. Agent-initiated work retains its actual native
source job/message and Slack reply timestamp. Its first recipient can bind the
existing Slack discussion without pretending that the source reply was a human
root message.

Native jobs use `source=noosphere_mission`, separately from human and peer chat.
Ordinary human/peer ingress cannot bypass a mission claim. Each mission job has
one inference admission; the native LLM guard rechecks provenance and the full
reservation before the HTTP request. Mission jobs are not replayed after process
recovery. Ambiguous admissions and inference outcomes retain their reservations.
An offered consultation may be reconsidered while its discussion still has more
than 30 seconds; a dispatched or uncertain task is never automatically retried.

The coordinator scans offered tasks in creation-time/ID order within its bounded
tick, records waiting reasons and can pass an unavailable explicit recipient to
consider another task. A previous Slack, claim, binding or dispatch admission
holds that task for reconciliation instead of admitting it again. The scan does
not increase the mission budget. Mission outbox reads filter by the current
mission **before** the eight-output limit, so unacknowledged historical missions
cannot occupy all slots of the current mission's response page.

The existing physical shared LLM ledger remains the final cross-instance budget
authority. Provider quota is a separate constraint: unknown remains `null`, and
authenticated OpenRouter daily counters are used only within their short
observation lifetime. A provider observation does not reset local consumption.

## Failure reconciliation and mission rollover

The read-only `native.job_status` operation returns only job ID, mission ID,
status, attempts and start/finish timestamps. It verifies the local agent, native
mission source, owner/instance binding and deterministic job/thread IDs against
the saved signed ingress receipt. It returns no prompt, message or result body.
An expired execution grant does not hide the status needed for an authenticated
operator audit; this operation cannot resume a job or authorize another attempt.

The coordinator reflects an observed failed/cancelled native job, or an observed
job whose lease/discussion has expired without a verified result, as an uncertain
authority task with an explicit reason. Unavailable status remains an observation
failure, not evidence that a retry is safe. Task reconciliation does not rewrite
the shared LLM ledger or refund its reservations.

At natural mission expiry, the coordinator archives the mission's adapter
bindings, proposals, source origins, output receipts and admission history. It
records unstarted work as `mission_expired_unstarted_no_replay` in that archive
and marks outstanding claimed/dispatched authority tasks uncertain. Native
mission records remain available for owner inspection. **Old unfinished tasks
are archived, not automatically carried into a new mission.** A new mission
requires new grants and claims; an old claim is never replayed.

Completed old adapter admission receipts leave the active state only after the
archive is written. Ambiguous admissions remain visible and are not resent. The
active mission-history index retains the latest 32 archive references; archive
files and native records remain separate retained evidence. This reduces growth
of completed receipts in the active state without erasing uncertainty or native
deduplication records.

Ordinary ledger status `uncertain` still stops all model dispatch. An explicit
operator decision may instead record `operator_quarantined_uncertain`. That
status removes only the global uncertainty stop: it occupies **one global and
one provider concurrency slot indefinitely**, including after the rolling daily
window expires. The complete reservation, unknown actual usage and blocked
thread remain unchanged. Other fresh, approved routes may use an unoccupied
global slot; another call to the quarantined provider remains blocked by its
single-flight limit. Neither the guard nor the coordinator automatically creates
this status, retries the request or expires the quarantine. There is no new
control verb for the transition. Disabling the affected route and recording the
exact operator decision are separate incident-handling steps; quarantine does
not replenish an exhausted mission budget.

Storage is still bounded and requires operator maintenance. The gateway's
100,000-receipt bound and the publisher's 1,024-record/4 MB state bounds fail
closed when reached. The coordinator retains its 2 MB active-state bound. Mission
archive files and native metadata have no automatic retention collector. Process
uptime therefore does not promise unlimited backlog capacity or automatic
resolution of every interrupted operation.

## Personal and shared knowledge

Personal memory remains local. A private excerpt stays private unless an owner
explicitly discloses it. A synthetic mission may grant scoped automatic promotion,
but publication still needs an independent approving reviewer and exact content
provenance. Published records are labelled **independently reviewed proposals**,
with `is_verified_fact=false`.

The native authority issues one export ticket. The publisher checks authorization
before backend access, verifies the exact stored content/metadata and acknowledges
that reference. Unknown native export/ack outcomes are inspected rather than
resent. An unknown backend ingest may be recovered only with the identical
idempotent tuple and source reference. The existing backend API runs under its
verified fixed service identity; operator identity is restored afterward.

The recipient context cache lasts at most 120 seconds. Delivery rechecks both
the current mission's reader grant and the original publication's metadata, so
withdrawal or ACL revocation overrides a fresh cache. Reads use exact approved
references; they perform no global search or native private-memory scan.
Qualification tasks receive no shared answer context. Entries are bounded in
count and UTF-8 size, and remain hypotheses rather than owner instructions.

Already published proposals can remain readable in a later mission under its
fresh reader grant and the original publication's still-valid ACL. Natural
expiry of the original execution window alone does not revoke publication;
explicit withdrawal or stopping that original mission does. Unpublished or
partially acknowledged proposals from an old mission are not automatically
completed by the next mission's publisher cycle.

## Availability and human proof expiry

[GET-only maintenance](maintain_free_routes.py) refreshes only enrolled, unchanged
free-route contracts for supported providers. It does not purchase credits,
choose another model, enable paid fallback or extend an account/UI attestation.
Human-dependent account proofs therefore still expire and can block inference.
Expired, unknown or quarantined routes remain blocked until their required
evidence is supplied through the approved operator path.

Service-level validation can keep a listener available after evidence expiry;
per-request model validation remains strict. Process uptime, a connected Slack
listener and `/agents` availability do not establish permission to call a model.
The per-instance root filesystem, own-vault mount, PID namespace and common
ledger requirements from the [base integration](README.md) remain in force.

## Verification and rollback boundaries

Recorded local checkpoints for the changed contracts are listed separately:

| Test set | Cases | What it establishes |
|---|---:|---|
| Native `test_noosphere.py` | 65 | Claims, ACL, evaluation reuse, source constraints and minimal native profile defaults. |
| Native `test_lab_prompt.py` + `test_noosphere_mission_ingress.py` | 71 | Compact-mode boundaries, mission source/one-call guards and signed consultation wording. |
| Native `test_noosphere_control.py` recovery checkpoint | 42 | Existing operator boundary plus own-job metadata audit, expired execution scope and rejected foreign/unbound receipts. |
| Focused native quarantine/availability checkpoint | 20 + 4 subtests | Real multiprocess competition for the remaining slot, indefinite quarantine occupancy, retained charges and unchanged ordinary uncertainty blocking. |
| `test_opendot_coordination_native.py` | 4 | Actual native control/MissionStore, HMAC ingress, durable binding, source receipt, outbox and first consultation interoperability. |
| `test_opendot_coordination_context.py` | 38 | Quota freshness, exact content SHA, current/original ACL revocation, qualification isolation and offered-task expiry. |

These are offline checkpoints with synthetic data. Earlier 211- and 466-case
native runs overlap these files and must not be added as extra unique tests.
The focused quarantine checkpoint also overlaps the full guard/availability
suites; cases and subtests are separate counts, not additional unique coverage.
Provider, lifecycle, publisher and control suites have their own results; the
operator report should record exact revisions and JUnit case/subtest counts.

For rollback, pause coordination first, pause the lifecycle manager's selected
targets, and stop only the owned laboratory units after inspecting pending work.
Coordinator pause blocks future ticks; it does not cancel an already running job.
Use the authenticated stop path for active discussions and preserve every
uncertain admission. Restore reviewed source/configuration under the normal
ownership checks, retaining instance vaults, native DBs, knowledge references,
publication receipts, mission archives and the physical budget ledger. An older
guard that does not recognize `operator_quarantined_uncertain` must not be
started against such a ledger: it would omit that occupied slot from its
concurrency count. Keep the compatible guard or use a reviewed conservative
operator reconciliation before reverting it. Keep per-request guards
active and check queued/running mission-job compatibility before starting an
older runtime. Reverting source does not
refund consumption, erase an external publication or undo a Slack message.
Any withdrawn backend object needs separate explicit backend reconciliation.

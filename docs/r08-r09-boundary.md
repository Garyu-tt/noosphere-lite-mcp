# R08 / R09 integration contract

- R09 provides one backing store. Reads use a snapshot pinned to a principal
  and one logical revision. Publication checks and insertion share one write
  transaction. Compaction changes physical placement, not logical versions.
- Metadata for visible records includes lineage and policy versions even if a
  payload read fails. An invisible or unknown record is indistinguishable.
  No response counter or partial flag depends on concealed records.
- Dreamer can report positive findings from a partial page but cannot treat a
  partial page as evidence of absence. A trusted adapter, not a client tool
  argument, attests scope completeness. The planner flags differing claims whose half-open validity windows overlap.
  It does not infer semantic equivalence.
- Drafts bind source and policy versions and remain unreviewed. A trusted
  review boundary must bind approval to the exact request; a draft or an input
  flag does not grant publication rights. New publication requires current,
  available, authorized lineage. A conflict or failed commit writes nothing.
- Retry contract: store the successful receipt in the same transaction
  as the derived record, keyed by the trusted review request ID and bound to
  its principal and canonical approved content. Replay must not recreate a
  record, grant access, or return the derived body. Return only status to
  that same principal, after verifying current access to the result and all
  sources. Revocation looks like a missing receipt and writes nothing; keep
  the receipt for internal audit. A different request targeting the same ID
  cannot overwrite it or disclose an inaccessible record.

"""Internal R09 adapter for the encrypted journal, not exposed by MCP.

The trusted caller supplies a principal-bound policy view derived solely from
the journal revision it receives. External policies are not serialized by the
vault lock and are not supported by this adapter. Cold placement is not wired.
"""
from dataclasses import asdict
from hmac import compare_digest

from .provenance_r08 import Publication, SourceMetadata, SourceRef, Verdict, validate
from .review_binding_r08 import approval_digest
from .vault import _stamp


class JournalSnapshot:
    def __init__(self, state, principal, policy):
        self._state, self._principal, self._policy = state, principal, policy
        self.revision = state.digest.hex()
        self._sources = {
            r["record_id"]: tuple(SourceRef(**ref) for ref in r.get("sources", ()))
            for r in state.publication_receipts.values()
        }

    def lookup(self, record_id, principal):
        if principal != self._principal:
            return None
        node = self._state.nodes.get(record_id)
        if node is None or (node.get("kind") == "derived" and record_id not in self._sources):
            return None
        stamp = self._policy.access_stamp(node)
        version = self._state.node_versions.get(record_id)
        if not isinstance(stamp, str) or not stamp or not version:
            return None
        return SourceMetadata(
            SourceRef(record_id, version, stamp),
            self._sources.get(record_id, ()),
            payload_available=isinstance(node.get("body"), str),
            retired=bool(node.get("archived") or node.get("status") == "stale"),
        )


class JournalReviewedStore:
    """Trusted staging adapter: no automatic approval and no default policy."""

    def __init__(self, vault, policy_at):
        self._vault, self._policy_at = vault, policy_at

    def _view(self, state, principal):
        return JournalSnapshot(state, principal, self._policy_at(state, principal))

    def snapshot(self, principal):
        return self._view(self._vault._snapshot(), principal)

    @staticmethod
    def _receipt_visible(state, view, request_id, principal, reviewed, binding):
        receipt = state.publication_receipts.get(request_id)
        if (receipt is None or receipt["principal"] != principal
                or not compare_digest(receipt["approval_digest"], binding)):
            return False
        stored = view.lookup(receipt["record_id"], principal)
        if stored is None or stored.retired:
            return False
        # A known stale source is not an ACL denial. Run the entire chain
        # regardless of version or body state before returning status only.
        return validate(reviewed.provenance, view, principal) is not Verdict.CONCEALED

    def receipt_status(self, request_id, principal, reviewed):
        """Return historical status only to the same currently authorized request."""
        binding = approval_digest(request_id, principal, reviewed)
        state = self._vault._snapshot()
        view = self._view(state, principal)
        return Publication.PUBLISHED if self._receipt_visible(
            state, view, request_id, principal, reviewed, binding,
        ) else None

    def publish(self, request_id, principal, reviewed, approved_digest):
        """Require a digest supplied by an authenticated review service, not a client."""
        binding = approval_digest(request_id, principal, reviewed)
        if (not isinstance(approved_digest, str) or not approved_digest.isascii()
                or not compare_digest(approved_digest, binding)):
            return Publication.CONCEALED

        def decide(state):
            view = self._view(state, principal)
            if request_id in state.publication_receipts:
                if self._receipt_visible(state, view, request_id, principal, reviewed, binding):
                    return None, Publication.PUBLISHED
                return None, Publication.CONCEALED
            if not view._policy.allows_publication(reviewed.department):
                return None, Publication.CONCEALED
            verdict = validate(reviewed.provenance, view, principal)
            if verdict is not Verdict.CURRENT:
                return None, {
                    Verdict.CONCEALED: Publication.CONCEALED,
                    Verdict.STALE: Publication.CONFLICT,
                    Verdict.UNAVAILABLE: Publication.UNAVAILABLE,
                }[verdict]
            record_id = reviewed.provenance.record_id
            if record_id in state.nodes:
                visible = view.lookup(record_id, principal)
                return None, Publication.CONFLICT if visible else Publication.CONCEALED
            stamp = _stamp()
            node = dict(id=record_id, title="Reviewed abstraction", body=reviewed.text,
                        tags=["department:" + reviewed.department], source="", kind="derived",
                        created=stamp, updated=stamp, recorded_at=stamp, archived=False,
                        status="current")
            receipt = dict(request_id=request_id, principal=principal, record_id=record_id,
                           approval_digest=binding,
                           sources=[asdict(ref) for ref in reviewed.provenance.sources])
            return {"op": "reviewed_publication", "node": node, "receipt": receipt}, Publication.PUBLISHED

        return self._vault._decide_publication(decide)

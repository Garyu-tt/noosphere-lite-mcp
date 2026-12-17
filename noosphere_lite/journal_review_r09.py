"""Internal R09 adapter for the encrypted journal, not exposed by MCP.

The trusted caller supplies a principal-bound policy view derived solely from
the journal revision it receives. External policies are not serialized by the
vault lock and are not supported by this adapter. Optional local cold placement
is read-only; publication using a placed snapshot is not enabled.
"""
from copy import deepcopy
from dataclasses import asdict, dataclass
from hmac import compare_digest

from .consolidation_v3 import EXCLUDED, MAX_INPUT
from .provenance_r08 import DerivedRef, Publication, SourceMetadata, SourceRef, Verdict, validate
from .review_binding_r08 import approval_digest
from .vault import _stamp

MAX_DEPARTMENT_BODY_BYTES = 4 * 1024 * 1024


@dataclass(frozen=True)
class DepartmentInputs:
    records: tuple
    refs: dict
    scope_complete: bool


class JournalSnapshot:
    def __init__(self, state, principal, policy, *, placement=None):
        self._state, self._principal, self._policy = state, principal, policy
        self._placement, self._payloads = placement, {}
        self.revision = state.digest.hex()
        self._sources = {
            r["record_id"]: tuple(SourceRef(**ref) for ref in r.get("sources", ()))
            for r in state.publication_receipts.values()
        }

    def _authorized_body(self, record_id):
        node = self._state.nodes[record_id]
        if self._placement is None:
            return node.get("body")
        if record_id not in self._payloads:
            self._payloads[record_id] = self._placement._authorized_body(record_id).body
        return self._payloads[record_id]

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
            payload_available=isinstance(self._authorized_body(record_id), str),
            retired=bool(node.get("archived") or node.get("status") == "stale"),
        )


    def read_scoped_result(self, project, department, record_id):
        """Internal projection; scope labels select, the pinned policy authorizes."""
        if not all(isinstance(s, str) and 1 <= len(s) <= 48 for s in (project, department)):
            return None
        if not isinstance(record_id, str):
            return None
        node = self._state.nodes.get(record_id)
        if (node is None or node.get("kind") != "derived"
                or node.get("review_project") != project
                or node.get("review_department") != department):
            return None
        allow = getattr(self._policy, "allows_scoped_read", None)
        if not callable(allow) or not allow(project, department):
            return None
        data = self.lookup(record_id, self._principal)
        if data is None or data.retired or not data.payload_available:
            return None
        if validate(DerivedRef(record_id, data.sources), self, self._principal) is not Verdict.CURRENT:
            return None
        return {"id": record_id, "project": project, "department": department, "body": node["body"]}

    def department_inputs(self, project, department, *, limit=256,
                          max_body_bytes=MAX_DEPARTMENT_BODY_BYTES):
        """Materialize one bounded, authorized scope, not a Router result page.

        Only the trusted caller may pass scope_complete to the R08 planner.
        This adapter supports hot journal records only. The caller must not
        assert completeness for departments with other backing stores.
        """
        if not all(isinstance(s, str) and 1 <= len(s) <= 48 for s in (project, department)):
            raise ValueError("invalid project or department")
        if (type(limit) is not int or not 1 <= limit <= MAX_INPUT
                or type(max_body_bytes) is not int or not 1 <= max_body_bytes <= MAX_DEPARTMENT_BODY_BYTES):
            raise ValueError("invalid scoped input limit or body budget")
        tags = ("project:" + project, "department:" + department)
        records, refs, complete = [], {}, True
        used_bytes = 0
        for record_id in sorted(self._state.nodes):
            node = self._state.nodes[record_id]
            kind = node.get("kind", "")
            if (not all(tag in node.get("tags", ()) for tag in tags)
                    or node.get("archived") or node.get("status", "current") != "current"
                    or not isinstance(kind, str) or kind == "derived"
                    or kind in EXCLUDED or kind.startswith("evidence_")):
                continue
            data = self.lookup(record_id, self._principal)
            if data is None:
                continue
            if not data.payload_available or not isinstance(node.get("title"), str):
                complete = False
                continue
            body = self._authorized_body(record_id)
            body_bytes = len(body.encode("utf-8"))
            if len(records) == limit or used_bytes + body_bytes > max_body_bytes:
                complete = False
                break
            used_bytes += body_bytes
            records.append(dict(deepcopy(node), body=body))
            refs[record_id] = data.ref
        return DepartmentInputs(tuple(records), refs, complete)


class JournalReviewedStore:
    """Trusted staging adapter: no automatic approval and no default policy."""

    def __init__(self, vault, policy_at, *, placement=None):
        self._vault, self._policy_at = vault, policy_at
        if placement is not None and placement.vault is not vault:
            raise ValueError("cold placement must use the same vault instance")
        self._placement = placement

    def _view(self, state, principal, *, placement=None):
        return JournalSnapshot(state, principal, self._policy_at(state, principal),
                               placement=placement)

    def snapshot(self, principal):
        if self._placement is not None:
            placement = self._placement.snapshot()
            return self._view(placement._state, principal, placement=placement)
        return self._view(self._vault._snapshot(), principal)

    @staticmethod
    def _receipt_visible(state, view, request_id, principal, reviewed, binding, *, project=None):
        receipt = state.publication_receipts.get(request_id)
        if (receipt is None or receipt["principal"] != principal
                or not compare_digest(receipt["approval_digest"], binding)):
            return False
        stored = view.lookup(receipt["record_id"], principal)
        if stored is None or stored.retired:
            return False
        if project is not None:
            result = state.nodes[receipt["record_id"]]
            allow = getattr(view._policy, "allows_scoped_read", None)
            if (result.get("review_project") != project
                    or result.get("review_department") != reviewed.department
                    or not callable(allow) or not allow(project, reviewed.department)):
                return False
        # A known stale source is not an ACL denial. Run the entire chain
        # regardless of version or body state before returning status only.
        return validate(reviewed.provenance, view, principal) is not Verdict.CONCEALED

    def receipt_status(self, request_id, principal, reviewed):
        """Return historical status only to the same currently authorized request."""
        return self._receipt_status(request_id, principal, reviewed,
                                    approval_digest(request_id, principal, reviewed))

    def scoped_receipt_status(self, request_id, principal, reviewed, *, project, scope_version):
        """Keep v2 lookup bound to the exact original scope, not the current scope."""
        from .review_binding_r08 import scoped_approval_digest
        binding = scoped_approval_digest(request_id, principal, reviewed, project=project,
                                         scope_version=scope_version)
        return self._receipt_status(request_id, principal, reviewed, binding, project=project)

    def _receipt_status(self, request_id, principal, reviewed, binding, *, project=None):
        view = self.snapshot(principal)
        state = view._state
        return Publication.PUBLISHED if self._receipt_visible(
            state, view, request_id, principal, reviewed, binding, project=project,
        ) else None

    def publish(self, request_id, principal, reviewed, approved_digest):
        """Legacy internal v1; use publish_scoped for department planner output."""
        return self._publish(request_id, principal, reviewed, approved_digest,
                             approval_digest(request_id, principal, reviewed))

    def publish_scoped(self, request_id, principal, reviewed, approved_digest, *,
                       project, scope_version):
        """Internal v2: recheck planner coverage at the same locked write revision."""
        from .department_r08 import propose_department
        from .review_binding_r08 import scoped_approval_digest
        binding = scoped_approval_digest(request_id, principal, reviewed, project=project,
                                         scope_version=scope_version)

        def scope_verdict(view):
            scope = view.department_inputs(project, reviewed.department)
            if not scope.scope_complete:
                return Publication.UNAVAILABLE
            try:
                current = propose_department(
                    scope.records, project, reviewed.department, scope.refs,
                    [ref.record_id for ref in reviewed.provenance.sources], reviewed.text,
                    scope_complete=scope.scope_complete,
                )
            except ValueError:
                return Publication.CONFLICT
            if current["review_scope_version"] != scope_version:
                return Publication.CONFLICT
            return None

        return self._publish(request_id, principal, reviewed, approved_digest, binding,
                             scope_verdict=scope_verdict, project=project)

    def _publish(self, request_id, principal, reviewed, approved_digest, binding, *,
                 scope_verdict=None, project=None):
        if (not isinstance(approved_digest, str) or not approved_digest.isascii()
                or not compare_digest(approved_digest, binding)):
            return Publication.CONCEALED
        # A caller with selected cold placement must not silently validate
        # against old retained hot copies. This opt-in path only permits reads.
        if self._placement is not None:
            return Publication.UNAVAILABLE

        def decide(state):
            view = self._view(state, principal)
            if request_id in state.publication_receipts:
                if self._receipt_visible(state, view, request_id, principal, reviewed, binding,
                                         project=project):
                    return None, Publication.PUBLISHED
                return None, Publication.CONCEALED
            if project is None:
                allowed = view._policy.allows_publication(reviewed.department)
            else:
                allow = getattr(view._policy, "allows_scoped_publication", None)
                allowed = callable(allow) and allow(project, reviewed.department)
            if not allowed:
                return None, Publication.CONCEALED
            verdict = validate(reviewed.provenance, view, principal)
            if verdict is not Verdict.CURRENT:
                return None, {
                    Verdict.CONCEALED: Publication.CONCEALED,
                    Verdict.STALE: Publication.CONFLICT,
                    Verdict.UNAVAILABLE: Publication.UNAVAILABLE,
                }[verdict]
            if scope_verdict is not None:
                blocked = scope_verdict(view)
                if blocked is not None:
                    return None, blocked
            record_id = reviewed.provenance.record_id
            if record_id in state.nodes:
                visible = view.lookup(record_id, principal)
                return None, Publication.CONFLICT if visible else Publication.CONCEALED
            stamp = _stamp()
            node = dict(id=record_id, title="Reviewed abstraction", body=reviewed.text,
                        tags=["department:" + reviewed.department], source="", kind="derived",
                        created=stamp, updated=stamp, recorded_at=stamp, archived=False,
                        status="current")
            if project is not None:
                # Not a Router tag: existing owner-only queries do not use
                # scoped_result authorization or transitive read validation.
                node.update(review_project=project, review_department=reviewed.department)
            receipt = dict(request_id=request_id, principal=principal, record_id=record_id,
                           approval_digest=binding,
                           sources=[asdict(ref) for ref in reviewed.provenance.sources])
            return {"op": "reviewed_publication", "node": node, "receipt": receipt}, Publication.PUBLISHED

        return self._vault._decide_publication(decide)

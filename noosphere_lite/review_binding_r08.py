"""Internal approval binding; not an authorization check or a receipt store."""
from __future__ import annotations

from hashlib import sha256
import json

from .provenance_r08 import ReviewedAbstraction

SCHEMA = "noosphere.review-binding.r08.v1"


def approval_digest(request_id: str, principal: str,
                    reviewed: ReviewedAbstraction) -> str:
    """Bind a trusted request and reviewer to the exact approved publication.

    The caller must already have authenticated the request and principal.
    Source sequence, Unicode code points and whitespace are intentionally
    significant. Only the existing R08 content fields participate in v1.
    """
    def encoded(value: str, byte_limit: int) -> str:
        if (type(value) is not str or not value.strip() or len(value) > byte_limit
                or len(value.encode("utf-8", errors="strict")) > byte_limit):
            raise ValueError("invalid review binding field")
        return value

    sources = reviewed.provenance.sources
    if not 1 <= len(sources) <= 4096:
        raise ValueError("invalid review binding sources")
    payload = [
        SCHEMA, encoded(request_id, 256), encoded(principal, 256),
        encoded(reviewed.provenance.record_id, 256),
        encoded(reviewed.department, 192), encoded(reviewed.text, 4096),
        [[encoded(ref.record_id, 256), encoded(ref.version, 256),
          encoded(ref.policy_version, 256)] for ref in sources],
    ]
    return sha256(json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
                  .encode("utf-8")).hexdigest()


def scoped_approval_digest(request_id: str, principal: str,
                           reviewed: ReviewedAbstraction, *, project: str,
                           scope_version: str) -> str:
    """Internal v2 binding, distinct from persisted v1 receipt bindings."""
    if (type(project) is not str or not project.strip() or len(project) > 48
            or type(scope_version) is not str or len(scope_version) != 64
            or any(c not in "0123456789abcdef" for c in scope_version)):
        raise ValueError("invalid reviewed scope")
    payload = ["noosphere.review-binding.r08.v2", project, scope_version,
               approval_digest(request_id, principal, reviewed)]
    return sha256(json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
                  .encode("utf-8")).hexdigest()

"""MCP stdio adapter; no network listener and no private Noosphere dependencies."""
from .vault import MemoryVault
from .evidence import EvidenceGate
from .briefing import MemoryBriefings
from .context_r02 import context as trust_context
from .git_drift_r03 import GitDriftGuard

def run(vault: MemoryVault):
    try:
        try:
            from mcp.server.mcpserver import MCPServer as MCPApp  # MCP SDK 2.x
        except ImportError:
            from mcp.server.fastmcp import FastMCP as MCPApp  # MCP SDK 1.x
    except ImportError as e:
        raise RuntimeError("Install dependencies: pip install -e .") from e
    app = MCPApp("noosphere-lite-mcp")
    git_guard = GitDriftGuard.configured(vault)
    evidence = EvidenceGate(vault, git_guard=git_guard)
    briefings = MemoryBriefings(vault, git_guard=git_guard)

    from .curation_v3 import Curator, AgentDesktops
    curator = Curator(vault, git_guard)
    desktops = AgentDesktops()
    from .desktops_v3 import PersistentDesktops
    persistent = PersistentDesktops(vault)

    @app.tool()
    def agent_desktop_view(passport: str, task: str | None = None) -> dict:
        return persistent.view(passport, task)

    @app.tool()
    def agent_desktop_remember(passport: str, text: str, ttl: int = 600, task: str | None = None) -> dict:
        return persistent.remember(passport, text, ttl, task)

    @app.tool()
    def agent_desktop_focus(passport: str, ids: list[str], task: str | None = None) -> dict:
        return persistent.focus(passport, ids, task)

    @app.tool()
    def agent_desktop_clear(passport: str, task: str | None = None) -> dict:
        return persistent.clear(passport, task)

    @app.tool()
    def agent_desktop_propose(passport: str, entry_id: str, project: str, title: str, kind: str = 'observation', task: str | None = None) -> dict:
        return persistent.proposal(passport, entry_id, project, title, kind, task)

    # Optional, explicit owner configuration. No external storage by default.
    import os
    from .cold_index_v3 import ColdIndex, DirectoryObjects, S3Objects
    cold_dir = os.environ.get("NSL_COLD_DIR")
    cold_bucket = os.environ.get("NSL_COLD_S3_BUCKET")
    if cold_dir and cold_bucket:
        raise RuntimeError("configure exactly one cold storage backend")
    cold = None
    if cold_dir:
        cold = ColdIndex(vault, DirectoryObjects(cold_dir))
    elif cold_bucket:
        import boto3
        cold = ColdIndex(vault, S3Objects(boto3.client("s3"), cold_bucket,
                         os.environ.get("NSL_COLD_S3_PREFIX", "noosphere-v3")))
    if cold is not None:
        @app.tool()
        def cold_store(project: str, title: str, body: str, priority: int = 3, source: str = "") -> dict:
            """Explicitly archive text to configured encrypted object storage."""
            return cold.store(project, title, body, priority, source)

        @app.tool()
        def cold_search(project: str, query: str = "", limit: int = 20, max_bytes: int = 8000) -> dict:
            """Search local metadata only; no remote object reads."""
            return cold.search(project, query, limit, max_bytes)

        @app.tool()
        def cold_fetch(project: str, record_id: str, offset: int = 0, max_bytes: int = 16000) -> dict:
            """Retrieve an authenticated bounded page of an archived object."""
            return cold.fetch(project, record_id, offset, max_bytes)

    @app.tool()
    def memory_priority_inspect(memory_id: str) -> dict:
        return curator.inspect(memory_id)

    @app.tool()
    def memory_priority_mark(memory_id: str, level: int, reason: str, expected_fingerprint: str) -> dict:
        return curator.mark(memory_id, level, reason, expected_fingerprint)

    @app.tool()
    def memory_compress(memory_id: str, extract: str, expected_fingerprint: str) -> dict:
        return curator.compress(memory_id, extract, expected_fingerprint)

    @app.tool()
    def memory_curated_context(query: str, project: str, max_bytes: int = 8000, system: str | None = None) -> dict:
        """Bounded, priority-ranked unreviewed memory; project is a filter, not an ACL."""
        return curator.context(query, project, max_bytes, system)

    @app.tool()
    def memory_cortex_views() -> dict:
        """List explicit memory perspectives without scanning or changing the vault."""
        from .cortex_v3 import VIEWS
        return {"views": sorted(VIEWS)}

    @app.tool()
    def memory_cortex_view(project: str, view: str, query: str = "",
                           limit: int = 32, max_bytes: int = 8000) -> dict:
        """Reference-only unreviewed perspective; project is not an ACL."""
        from .cortex_v3 import project_view
        snapshot = vault._snapshot()
        return project_view(snapshot.nodes.values(), snapshot.links, project,
                            view, query, limit, max_bytes,
                            allow=lambda i: git_guard.status(i)["status"] != "stale_needs_review"
                            if git_guard else True)

    @app.tool()
    def memory_route(question: str, views: list[str] | None = None,
                     max_views: int = 3) -> dict:
        """Explain the heuristic perspective selection without reading the vault."""
        from .router_v3 import route
        return {"routes": route(question, views, max_views)}

    @app.tool()
    def memory_routed_context(project: str, question: str,
                              query: str | None = None,
                              views: list[str] | None = None,
                              max_views: int = 3, limit: int = 32,
                              max_bytes: int = 8000) -> dict:
        """Combine unreviewed references across views with a single budget."""
        from .router_v3 import retrieve
        snapshot = vault._snapshot()
        return retrieve(snapshot.nodes.values(), snapshot.links, project, question,
                        query=query, views=views, max_views=max_views,
                        limit=limit, max_bytes=max_bytes,
                        allow=lambda i: git_guard.status(i)["status"] != "stale_needs_review"
                        if git_guard else True)

    @app.tool()
    def desktop_open(agent: str, ttl: int = 3600) -> dict:
        """Create a process-local desktop and keep the returned passport private."""
        return desktops.open(agent, ttl)

    @app.tool()
    def desktop_remember(passport: str, text: str, ttl: int = 600) -> dict:
        return desktops.remember(passport, text, ttl)

    @app.tool()
    def desktop_focus(passport: str, ids: list[str]) -> dict:
        return desktops.focus(passport, ids)

    @app.tool()
    def desktop_view(passport: str) -> dict:
        return desktops.view(passport)

    @app.tool()
    def desktop_clear(passport: str) -> dict:
        return desktops.clear(passport)

    @app.tool()
    def memory_add(title: str, body: str, tags: list[str] | None = None,
                   kind: str = "note", source: str = "",
                   valid_from: str | None = None,
                   valid_to: str | None = None,
                   observed_at: str | None = None) -> dict:
        """Persist dated memory: recorded_at is automatic; validity is explicitly sourced."""
        return vault.add(title, body, tags, kind, source,
                         valid_from=valid_from, valid_to=valid_to, observed_at=observed_at)

    @app.tool()
    def memory_search(query: str, limit: int = 10,
                      as_of: str | None = None) -> list[dict]:
        """Find memories, optionally filtering by explicitly known validity at an instant."""
        hits = vault.search(query, limit, as_of=as_of)
        for hit in hits:
            hit["evidence_status"] = "unreviewed_legacy_memory"
            hit["truth_guaranteed"] = False
            hit["git_provenance"] = git_guard.status(hit["id"])["status"]
        return hits

    @app.tool()
    def memory_suggest_links(memory_id: str, limit: int = 10) -> list[dict]:
        """Suggest candidate cross-domain links without creating or verifying them."""
        return vault.suggest_links(memory_id, limit)

    @app.tool()
    def memory_read(memory_id: str) -> dict:
        """Retrieve one specific memory's complete content."""
        return vault.read(memory_id)

    @app.tool()
    def memory_link(source_id: str, target_id: str, relation: str = "related") -> dict:
        """Add a typed, directed connection between two memories."""
        return vault.link(source_id, target_id, relation)

    @app.tool()
    def memory_unlink(source_id: str, target_id: str, relation: str = "related") -> dict:
        """Remove a connection without deleting either memory."""
        return vault.unlink(source_id, target_id, relation)

    @app.tool()
    def memory_neighborhood(memory_id: str, depth: int = 1, limit: int = 100) -> dict:
        """Explore nearby nodes and relations to reconstruct task context."""
        return vault.neighbors(memory_id, depth, limit)

    @app.tool()
    def memory_context(query: str, max_chars: int = 10000,
                       source_grounded_only: bool = False,
                       scope: str = "default", as_of: str | None = None) -> dict:
        """Legacy notes are explicitly unreviewed; strict evidence mode is opt-in."""
        return trust_context(vault, evidence, query, max_chars,
                             source_grounded_only=source_grounded_only,
                             scope=scope, as_of=as_of,
                             git_guard=git_guard)

    @app.tool()
    def memory_source_grounded_context(query: str, scope: str = "default",
                                       as_of: str | None = None,
                                       max_chars: int = 10000) -> dict:
        """Strict source-matched context without unreviewed memories or inferred truth."""
        return trust_context(vault, evidence, query, max_chars,
                             source_grounded_only=True, scope=scope, as_of=as_of, git_guard=git_guard)

    @app.tool()
    def memory_git_anchor(memory_id: str, repo_alias: str, relative_path: str) -> dict:
        """Pin a memory to an allowlisted clean committed Git blob; never assert truth."""
        return git_guard.anchor(memory_id, repo_alias, relative_path)

    @app.tool()
    def memory_git_status(memory_id: str) -> dict:
        """Read live Git drift status of a memory's file anchors."""
        return git_guard.status(memory_id)

    @app.tool()
    def memory_git_scan(invalidate_stale: bool = False, limit: int = 100) -> dict:
        """Find drift; optionally mark affected memories and descendants stale."""
        return git_guard.scan(invalidate=invalidate_stale, limit=limit)

    @app.tool()
    def memory_revise(memory_id: str, body: str, title: str | None = None,
                      valid_from: str | None = None,
                      valid_to: str | None = None) -> dict:
        """Revise a source memory, its known validity, and stale its derived descendants."""
        return vault.revise(memory_id, body, title,
                            valid_from=valid_from, valid_to=valid_to)

    @app.tool()
    def memory_invalidate(memory_id: str, reason: str = "Source no longer verified") -> dict:
        """Cascade stale status to downstream conclusions without erasing history."""
        return vault.invalidate(memory_id, reason)

    @app.tool()
    def memory_archive(memory_id: str) -> dict:
        """Hide a memory; encrypted event history retains it."""
        return vault.archive(memory_id)

    @app.tool()
    def memory_status() -> dict:
        """Check dual encrypted journals, record count, and replica separation."""
        return vault.status()

    @app.tool()
    def memory_evidence_source_add(title: str, json_document: str,
                                   scope: str = "default",
                                   observed_at: str | None = None) -> dict:
        """Store structured source JSON in the encrypted journal; NOT proof of truth."""
        return evidence.add_source(title, json_document, scope=scope,
                                   observed_at=observed_at)

    @app.tool()
    def memory_evidence_propose(fact_key: str, source_id: str, pointer: str,
                                scope: str = "default",
                                valid_from: str | None = None,
                                valid_to: str | None = None,
                                stale_after: str | None = None) -> dict:
        """Bind an unreviewed claim to an exact source JSON pointer. No truth promotion."""
        return evidence.propose(fact_key, source_id, pointer, scope=scope,
                                valid_from=valid_from, valid_to=valid_to,
                                stale_after=stale_after)

    @app.tool()
    def memory_evidence_reject(claim_id: str, reason: str) -> dict:
        """Persist a rejection tombstone and invalidate the claim and descendants."""
        return evidence.reject(claim_id, reason)

    @app.tool()
    def memory_evidence_context(query: str = "", scope: str = "default",
                                as_of: str | None = None, limit: int = 20) -> dict:
        """Only source-matched observations; conflicting or stale facts are withheld."""
        return evidence.query(query, scope=scope, as_of=as_of, limit=limit)

    @app.tool()
    def memory_briefing(project: str, at: str | None = None,
                        limit: int = 20, max_chars: int = 12_000,
                        include_evidence: bool = True) -> dict:
        """Scoped current constraints, work and source-matched observations.

        Project tags and evidence scope are organizational filters, NOT ACLs.
        No source match is proof of factual truth. No plaintext index is used.
        """
        return briefings.briefing(project, at=at, limit=limit,
                                  max_chars=max_chars,
                                  include_evidence=include_evidence)

    @app.tool()
    def memory_by_source(project: str, source_ref: str,
                         limit: int = 20, max_chars: int = 12_000) -> dict:
        """Find note cards by an exact stored source label, without filesystem reads.

        Stale records are marked; source labels are NOT Git-verified evidence.
        """
        return briefings.by_source(project, source_ref,
                                   limit=limit, max_chars=max_chars)

    # Explicit opt-in: peer registry is private local cached metadata, never
    # a default network crawler or a trusted source of executable instructions.
    import os
    peer_db = os.environ.get("NSL_PEER_DB")
    if peer_db:
        import sqlite3
        from pathlib import Path
        from .peer_bridge import PeerError, search_skills, read_skill

        @app.tool()
        def peer_skill_search(query: str, limit: int = 10) -> list[dict]:
            """Read cached untrusted reviewed Skill metadata, no execution."""
            with sqlite3.connect(
                "file:" + str(Path(peer_db).resolve()) + "?mode=ro", uri=True
            ) as db:
                return search_skills(db, query, limit)

        @app.tool()
        def peer_skill_get(name: str, version: str | None = None) -> dict:
            """Explicit retrieval with SHA-256 and size check. Never auto-apply."""
            with sqlite3.connect(
                "file:" + str(Path(peer_db).resolve()) + "?mode=ro", uri=True
            ) as db:
                entries = [e for e in search_skills(db, "", 50)
                           if e["name"] == name
                           and (version is None or e["version"] == version)]
            if len(entries) != 1:
                raise PeerError("no active matching Skill in local peer cache")
            return read_skill(entries[0])

    app.run(transport="stdio")


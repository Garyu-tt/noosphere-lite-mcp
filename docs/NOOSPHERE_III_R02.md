# Noosphere III R02 — associative graph workspace

Noosphere III keeps the original encrypted mirrored NLV1 vault and adds a separate GPU-facing memory layer. Current renderer dependency: @cosmos.gl/graph 3.6.0 (upstream MIT; preserve attribution). No upstream renderer source has been forked or modified yet.

## Recall
- memory_activate(seed_id, depth=3, limit=30) searches the complete current vault snapshot rather than its first 10,000 displayed nodes. Archived, stale, evidence-internal and git-anchor records are excluded.
- memory_focus(seed_id, depth=3, limit=30) returns a GPU-ready projection of the ranked nodes and their explanation paths from the same snapshot revision.
- Relation-dependent relevance weights, attenuated reverse traversal, up to five hops, 100,000 traversals and 100 ranked results. A partial flag indicates truncation; relevance is not factual confidence.
- Depth-specific dynamic programming prevents longer stronger paths from suppressing shorter paths with more remaining hops. The adjacency index is rebuilt in memory for each call; it is not a billion-node storage engine.

## Local browser
Run npm install --ignore-scripts and npm run dev in web-v3. Load an owner-exported JSON projection from the MCP tool. Selecting a node computes local activation, changes GPU color buffers without recreating the graph, and exposes ranked neighbors. Search by ID or title, choose relationship and depth, or clear activation. Local recall cannot access nodes outside the loaded projection. Imported server focus graphs carry their original revision; browser recalculation is only local. No live web-to-vault bridge, browser edits, authentication, or multi-tenant sharing is provided.

## Next engineering work
Replace repeated full snapshot/adjacency reconstruction with revision-aware in-memory indexes; introduce hierarchical graph tiles and zoom-dependent cluster expansion; modify an attributed MIT renderer fork for streaming buffers and incremental graph updates; separate owner vaults from intentionally shared memory. Preserve journal compatibility and avoid public exposure until access policy and transport are implemented. No million/billion-node performance claims without measured benchmarks.

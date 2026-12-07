# Noosphere III / R01

A standalone graph memory service, not a shared global plaintext graph. Reuse the
Noosphere Lite encrypted mirrored event journal as the initial canonical backend.
Cosmos.gl (MIT, https://github.com/cosmosgl/graph) is the rendering substrate;
do not copy the CC BY-NC Cosmograph application into this GPLv3 repository.
MOTES communicates via a separate process API; no GPLv3 code is embedded in its GPLv2 core.

R01: local projection CLI and MCP, bounded metadata-only graph, local WebGL
viewer with relation filter and selected-memory inspector. No external data
services. From a trusted owner console, run
`python -m noosphere_lite graph-projection --graph-limit 2000`.
To use the viewer, deliberately save the output to an owner-only temporary file
(umask 077); even titles and relationships are confidential. Delete the export
after use. Run `npm install` and `npm run dev` inside web-v3 on Node 22+,
then open the loopback URL and select that file. Never upload the file to a
third-party site. No production web server or cross-owner ACL yet.

Next: owner-isolated namespaces and per-owner encryption keys; shared space
through explicit reviewed publication, typed edges and validity, weighted
association retrieval with bounded activation, time-aware replay, graph
editing through validated journal commands, searchable graph tiles and incremental
updates. Renderer coordinates do not constitute truth or permanent knowledge.
Personal agent stores and shared colony store are separate; manager does not
implicitly read private memories. Derived indexes are rebuildable, not canonical.
MOTES and GENESIS connectors must use authorized API contracts, not filesystem
access or automatic copy of private memory.

# Third-party notices

[Credits](CREDITS.md) · [Original author notices](../../AUTHORS.md)

## Original repository code

Original project contributions are **GPL-3.0-or-later**; retain the complete
[LICENSE](../../LICENSE), existing source headers and [AUTHORS.md](../../AUTHORS.md).
The earlier MIT release's permissions and acknowledgement of Noosphere Lite MCP
contributors remain intact. The current GPL does not revoke previous grants.

## Software dependencies

| Component | Origin and use | License boundary |
| --- | --- | --- |
| cryptography | [Python Cryptographic Authority and individual contributors](https://github.com/pyca/cryptography); AES-GCM journal encryption | Apache-2.0 OR BSD-3-Clause; [v43 license entry](https://github.com/pyca/cryptography/blob/43.0.0/LICENSE) and its complete Apache/BSD notices. |
| MCP Python SDK | [Model Context Protocol](https://github.com/modelcontextprotocol/python-sdk); local stdio server | [MIT](https://github.com/modelcontextprotocol/python-sdk/blob/main/LICENSE), copyright 2024 Anthropic, PBC; preserve upstream attribution and dependencies' notices. |
| Python | Python Software Foundation and contributors; interpreter/standard library | [Python license and incorporated software](https://docs.python.org/3/license.html). |
| SQLite | [SQLite authors](https://sqlite.org); optional evidence/research sidecars | [SQLite's public-domain dedication](https://sqlite.org/copyright.html). Python bindings and other distributed components retain their own terms. |
| NumPy, Apache Arrow / PyArrow, openpyxl | Optional connectomics scripts; numerical arrays and input formats | Follow [NumPy](https://github.com/numpy/numpy/blob/v2.3.5/LICENSE.txt), [Apache Arrow](https://github.com/apache/arrow/blob/main/LICENSE.txt), and [openpyxl](https://openpyxl.readthedocs.io/en/stable/) distribution notices. Not Lite's core dependency set. |
| GitHub Actions | [actions/checkout](https://github.com/actions/checkout), [actions/setup-python](https://github.com/actions/setup-python) | Upstream action and dependency licenses apply. |

[pyproject.toml](../../pyproject.toml) is the authoritative dependency declaration
for the Lite package. This index does not replace complete notices shipped by
installed packages or their transitive dependencies.

## Peer compatibility

[JinNing6/Noosphere](https://github.com/JinNing6/Noosphere) and
[SweetSophia/noosphere](https://github.com/SweetSophia/noosphere) are independent
Apache-2.0 projects, as recorded in [the adapter contract](../PEER_NOOSPHERE_INTEROP_R01.md).
The adapter implementation does not grant rights to all registry Skills,
wiki articles or authorized exports. Preserve each retrieved item's provenance
and applicable terms. No upstream endorsement or shared trust is implied.

## Research ideas and data

The original [temporal-memory example](../../examples/memory_synthesis/README.md)
states that it copies no donor code. Its pinned research references distinguish:

- **Agents Remember / Readone Mohamed**: MIT, revision
  `81180617aed517835314526b8309d37d5be8b3b7`.
- **Daimon**: Apache-2.0, revision
  `d3d58c26a25229679fe60d47e34e5284e3602120`.
- **Primnox Memory-system**: BSL-1.1 with the recorded non-commercial additional
  grant. No implementation was copied; commercial reuse cannot be inferred
  from this repository's GPL.
- **Engram**: conceptual references only, without source, prose or chart copying.

See the [dated registry and source URLs](../research-memory-candidates-2026-11-08.md).
Do not treat these historical observations as a promise about later upstream revisions.

The [connectomics catalogue](../../research/connectomics-r01/SOURCES.md) records
versioned datasets and their individual terms. Raw connectomes, image volumes
and model checkpoints are not redistributed by this presentation. The catalogue
flags unresolved or differing source terms, including FlyWire release/package
license differences. No blanket GPL grant is made over externally supplied data.

## Draft OpenDot integration

[#25](https://github.com/Garyu-tt/noosphere-lite-mcp/pull/25) attributes
[thinkwee/OpenDot](https://github.com/thinkwee/OpenDot) at
`13b15c2378a3dcef1cdc63464f3e92eb347bf8d2` and preserves its MIT notices.
This acknowledgement covers the separate draft; it does not claim that OpenDot
code is included in the audited main branch.

## Presentation assets

Editable identity assets and their source notices are under
[docs/assets/brand](../assets/brand) and [design/public-identity](../../design/public-identity).
The bundled **Work Sans** fonts are copyright 2019 The Work Sans Project Authors,
under SIL OFL 1.1; the complete [font license](../../design/public-identity/FONT-LICENSE.txt)
is retained. The shared generator also retains attributed Exoboot and EmergMesh
geometry under the [asset-specific notices](../../design/public-identity/ASSET_NOTICES.md).
The diagrams are original presentation work and do not imply runtime integration
or scientific validation beyond their labels.

When adding an external component, record its origin, exact revision, author,
license and required notice. Existing upstream notices always remain applicable.

# Ecosystem identity source

This package reproduces the repository's public vector identity. It follows the approved EmergMesh Companion 0.5.0 / ExoUI Obsidian and Daylight palette: clear type, large margins, compact structure, cyan, mint and restrained secondary accents.

## Rebuild

Use Python 3, fontTools (checked with 4.61.1) and the bundled unmodified Work Sans 400/700 fonts. Inkscape 1.4 produces the optional PNG exports.

    python3 design/public-identity/generate.py --project PROJECT --png

Replace PROJECT with the repository key: exoui, emergmesh, noosphere, frontear, exodus, motes or mirbi. No network request, runtime modification or GitHub setting change is performed by the generator. Editable labels, geometry and palette are in generate.py. SVG text is converted to outlines for stable rendering. Each SVG retains an accessible title, description and semantic labels; README captions provide evidence context.

## Identity

ExoUI uses modular interface columns. EmergMesh retains the approved hex/cube geometry from its 0.5.0 application. Mikoshi uses an enclosing chamber and a separate state core. Noosphere uses a shared hexagonal memory core with distinct approaches. Frontear expresses controlled expansion; Motes shows independent workers around a task core; Exodus uses an open system boundary. Mirbi's mark is a folded M.

The family preserves Exoboot's original double-chevron geometry and Skrillex's instruction ribbons. A common palette does not imply a common runtime or license. Solid and dashed diagram outlines carry written status labels; color is not the sole distinction. Diagrams describe responsibility and qualification boundaries, not measured performance.

Banners are 1600 × 480; Social Preview is 1280 × 640. Each repository carries dark/light SVGs and rendered PNGs. The profile includes linked SVG project cards so navigation works on GitHub without scripts. Standalone ecosystem SVGs also preserve project hyperlinks.

## Provenance and terms

See [ASSET_NOTICES.md](ASSET_NOTICES.md), [FONT-LICENSE.txt](FONT-LICENSE.txt) and the repository's Credits/Third-party notices. Original application images are documented separately. New compositions were prepared with ChatGPT agents under Mirbi's direction. Upstream artwork, code, icons and fonts retain their own attribution.

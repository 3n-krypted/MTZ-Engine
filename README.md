# MTZ-Engine

Shareable starter kit for **vibe-coding Xiaomi / HyperOS `.mtz` themes from scratch** — works on **Antigravity Remote** (phone/web, no PC needed), **Antigravity Desktop**, and **GitHub Actions**.

## What's Inside
- **`scripts/pack_mtz.py`** — Pure-Python `.mtz` packager & verifier (no Windows tools needed). Validates XML in `description.xml` and `transform_config.xml`, and auto-bundles `themes/<slug>/widgets/` into `aether_widgets/`.
- **`scripts/pack_widgets.py`** — Pure-Python Aether Schema v2 widget validator, `.aether` bundler, and standalone `*_widgets.zip` exporter (matches Aether v1.0.13+).
- **`scripts/slice_grid.py`** — Proportional 6×6 grid slicer that cuts restyled AI grids back into named `512x512` RGBA PNGs using `grid_manifest.json` (supports `--trim`, `--glyph-scale`, `--plate`, and `--preview`).
- **`docs/AETHER_WIDGETS.md`** — Compact Schema v2 reference, live tokens, and MTZ pairing rules for Remote/Desktop agents.
- **`samples/icons_raw_bw/`** — 196 starter `512x512` monochrome app icons (package-name mapped).
- **`samples/grids_6x6/`** — 6×6 glyph grids (`grid_001.png`–`grid_006.png`), `grid_manifest.json`, and `Prompt.md` for AI style transfer.
- **`samples/folders_transparent/`** — Default 100% transparent `900x900` folder slots.
- **`templates/`** — `description.xml.tpl`, light & dark `transform_config.xml` templates.
- **`themes/sample-mono-white/`** — Ready-to-build example theme with 2 paired Aether widgets (`mono-clock` 4×2 + `mono-date-battery` 2×1).
- **`.github/workflows/build-mtz.yml`** — Auto-builds changed themes on `push` (or all themes if `scripts/`/`templates/` changed) and uploads `.mtz` (and optional `*_widgets.zip`) Artifacts.

## Quick Start (Local or Cloud Sandbox)
```bash
pip install -r requirements.txt
python scripts/pack_mtz.py themes/sample-mono-white
```
Output is saved to `output/SAMPLE_MONO_WHITE.mtz` (with paired Aether widgets in `aether_widgets/`) and automatically verified.

To also export a standalone widget pack (`output/SAMPLE_MONO_WHITE_widgets.zip`):
```bash
python scripts/pack_mtz.py themes/sample-mono-white --export-widget-pack
# or validate widgets only:
python scripts/pack_widgets.py themes/sample-mono-white/widgets
```

## Vibe-Coding on Antigravity Remote (No PC)
1. Open `https://antigravity.google.com/remote` and connect this GitHub repo.
2. Prompt the agent, for example:
   > Create a new theme in `themes/matte-sage/` using the starter icons in `samples/icons_raw_bw/`, tint them into a matte dark sage style with a matching `1220x2712` gradient wallpaper, and build `output/MATTE_SAGE.mtz`.
3. Download the generated `.mtz` from your remote session, **GitHub → Actions → Artifacts**, or save it to your connected Google Drive.

## Sharing With Others
- **Private repo:** Go to **Settings → Collaborators** and invite your sibling's GitHub username.
- **Public template (later):** Flip the repo to **Public**, enable **Template repository** in Settings, and share the link so anyone can click **Use this template**.

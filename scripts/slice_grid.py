#!/usr/bin/env python3
"""MTZ-Engine: Slice restyled 6x6 AI icon grids back into named 512x512 PNGs.

Usage:
    # Slice a whole folder of restyled grid_001.png..grid_006.png:
    python scripts/slice_grid.py path/to/restyled_grids --out themes/my-theme/icons

    # Slice a single grid file:
    python scripts/slice_grid.py --grid path/to/grid_001.png --out themes/my-theme/icons

    # Trim, recenter, and composite onto a squircle base plate + generate preview:
    python scripts/slice_grid.py path/to/restyled_grids --out themes/my-theme/icons \\
        --trim --plate samples/white_squircle_base.png --glyph-scale 0.62 \\
        --preview themes/my-theme/preview_grid.png
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MANIFEST = REPO_ROOT / "samples" / "grids_6x6" / "grid_manifest.json"


def fit_rgba_into_canvas(
    img: Image.Image,
    canvas_size: int,
    scale: float,
) -> Image.Image:
    """Scale img proportionally to fit within canvas_size * scale and center it."""
    target = max(1, int(round(canvas_size * scale)))
    w, h = img.size
    if w == 0 or h == 0:
        return Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
    ratio = min(target / w, target / h)
    nw = max(1, int(round(w * ratio)))
    nh = max(1, int(round(h * ratio)))
    resized = img.resize((nw, nh), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
    offset_x = (canvas_size - nw) // 2
    offset_y = (canvas_size - nh) // 2
    canvas.alpha_composite(resized, (offset_x, offset_y))
    return canvas


def extract_cell(
    grid_img: Image.Image,
    row: int,
    col: int,
    grid_n: int,
    cell_size: int,
    *,
    trim: bool = False,
    glyph_scale: float | None = None,
    plate_img: Image.Image | None = None,
    margin_pct: float = 0.0,
) -> tuple[Image.Image, bool]:
    """Slice one cell proportionally from grid_img.

    Returns (output_rgba_image, is_empty).
    """
    gw, gh = grid_img.size
    x0 = int(round(col * gw / grid_n))
    x1 = int(round((col + 1) * gw / grid_n))
    y0 = int(round(row * gh / grid_n))
    y1 = int(round((row + 1) * gh / grid_n))

    if margin_pct > 0:
        mx = int(round((x1 - x0) * margin_pct))
        my = int(round((y1 - y0) * margin_pct))
        if x1 - x0 > 2 * mx and y1 - y0 > 2 * my:
            x0 += mx
            x1 -= mx
            y0 += my
            y1 -= my

    cell = grid_img.crop((x0, y0, x1, y1)).convert("RGBA")
    bbox = cell.getchannel("A").getbbox()
    is_empty = bbox is None

    if trim and bbox is not None:
        cropped = cell.crop(bbox)
        scale = glyph_scale if glyph_scale is not None else (0.62 if plate_img is not None else 0.80)
        glyph = fit_rgba_into_canvas(cropped, cell_size, scale)
    elif plate_img is not None:
        scale = glyph_scale if glyph_scale is not None else 0.62
        glyph = fit_rgba_into_canvas(cell, cell_size, scale)
    elif glyph_scale is not None and abs(glyph_scale - 1.0) > 1e-6:
        glyph = fit_rgba_into_canvas(cell, cell_size, glyph_scale)
    else:
        glyph = cell if cell.size == (cell_size, cell_size) else cell.resize(
            (cell_size, cell_size), Image.Resampling.LANCZOS
        )

    if plate_img is not None:
        composed = plate_img.copy()
        composed.alpha_composite(glyph, (0, 0))
        return composed, is_empty

    return glyph, is_empty


def make_contact_sheet(icon_paths: list[Path], out_path: Path, thumb_size: int = 128, cols: int = 8) -> None:
    if not icon_paths:
        return
    pad = 12
    rows = math.ceil(len(icon_paths) / cols)
    sheet_w = cols * thumb_size + (cols + 1) * pad
    sheet_h = rows * thumb_size + (rows + 1) * pad
    sheet = Image.new("RGBA", (sheet_w, sheet_h), (28, 30, 34, 255))
    draw = ImageDraw.Draw(sheet)

    for idx, p in enumerate(icon_paths):
        r = idx // cols
        c = idx % cols
        x = pad + c * (thumb_size + pad)
        y = pad + r * (thumb_size + pad)
        # Subtle cell frame so transparency is easy to eyeball
        draw.rectangle([x, y, x + thumb_size - 1, y + thumb_size - 1], fill=(44, 47, 54, 255))
        with Image.open(p) as im:
            tile = im.convert("RGBA").resize((thumb_size, thumb_size), Image.Resampling.LANCZOS)
            sheet.alpha_composite(tile, (x, y))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.convert("RGB").save(out_path, format="PNG")
    print(f"Preview OK: {out_path} ({len(icon_paths)} icons)")


def load_manifest(manifest_path: Path) -> dict:
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Manifest not found: {manifest_path}")
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    if "grids" not in data:
        raise ValueError(f"Invalid manifest format (missing 'grids'): {manifest_path}")
    return data


def slice_grids(
    *,
    input_dir: Path | None,
    single_grid: Path | None,
    out_dir: Path,
    manifest_path: Path,
    cell_size: int | None = None,
    trim: bool = False,
    glyph_scale: float | None = None,
    plate_path: Path | None = None,
    margin_pct: float = 0.0,
    preview_path: Path | None = None,
) -> list[Path]:
    manifest = load_manifest(manifest_path)
    grid_n = int(manifest.get("grid", 6))
    target_size = int(cell_size or manifest.get("cell_size", 512))

    plate_img: Image.Image | None = None
    if plate_path is not None:
        if not plate_path.is_file():
            raise FileNotFoundError(f"Base plate not found: {plate_path}")
        plate_img = Image.open(plate_path).convert("RGBA")
        if plate_img.size != (target_size, target_size):
            plate_img = plate_img.resize((target_size, target_size), Image.Resampling.LANCZOS)

    entries_by_name = {entry["grid_file"]: entry for entry in manifest["grids"]}
    jobs: list[tuple[Path, dict]] = []

    if single_grid is not None:
        if not single_grid.is_file():
            raise FileNotFoundError(f"Grid file not found: {single_grid}")
        key = single_grid.name
        if key not in entries_by_name:
            raise KeyError(
                f"'{key}' not found in manifest ({manifest_path}). "
                f"Expected one of: {sorted(entries_by_name)}"
            )
        jobs.append((single_grid, entries_by_name[key]))
    elif input_dir is not None:
        if not input_dir.is_dir():
            raise FileNotFoundError(f"Grid directory not found: {input_dir}")
        for entry in manifest["grids"]:
            candidate = input_dir / entry["grid_file"]
            if candidate.is_file():
                jobs.append((candidate, entry))
        if not jobs:
            raise FileNotFoundError(
                f"No manifest grid PNGs found in {input_dir}. "
                f"Expected files like: {', '.join(sorted(entries_by_name)[:3])}"
            )
    else:
        raise ValueError("Provide either an input directory or --grid <file.png>.")

    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    empty_cells: list[str] = []

    for grid_path, entry in jobs:
        with Image.open(grid_path) as raw_img:
            if raw_img.mode != "RGBA":
                print(
                    f"WARN: {grid_path.name} is mode {raw_img.mode} (not RGBA); "
                    "converting to RGBA — background transparency may be missing."
                )
            grid_img = raw_img.convert("RGBA")

        gw, gh = grid_img.size
        if gw != gh:
            print(f"WARN: {grid_path.name} is non-square ({gw}x{gh}); slicing proportionally.")

        for cell in entry["cells"]:
            row = int(cell["row"])
            col = int(cell["col"])
            filename = str(cell["filename"])
            if not (0 <= row < grid_n and 0 <= col < grid_n):
                raise ValueError(f"Invalid cell coords ({row},{col}) for grid={grid_n}: {filename}")

            tile, is_empty = extract_cell(
                grid_img,
                row,
                col,
                grid_n,
                target_size,
                trim=trim,
                glyph_scale=glyph_scale,
                plate_img=plate_img,
                margin_pct=margin_pct,
            )
            if is_empty:
                empty_cells.append(f"{grid_path.name}:({row},{col})->{filename}")

            dest = out_dir / filename
            tile.save(dest, format="PNG")
            written.append(dest)

        print(f"Sliced {grid_path.name} ({gw}x{gh}) -> {len(entry['cells'])} icons")

    if empty_cells:
        print(f"WARN: {len(empty_cells)} empty transparent cell(s) detected:")
        for item in empty_cells[:10]:
            print(f"  - {item}")

    print(f"OK: Wrote {len(written)} icons ({target_size}x{target_size} RGBA) to {out_dir}")

    if preview_path is not None:
        make_contact_sheet(written, preview_path)

    return written


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Slice restyled 6x6 icon grids back into named 512x512 RGBA PNGs."
    )
    parser.add_argument(
        "input_dir",
        nargs="?",
        help="Folder containing restyled grid_001.png..grid_006.png files",
    )
    parser.add_argument(
        "--grid",
        help="Slice a single grid PNG instead of a folder (matched by filename in manifest)",
    )
    parser.add_argument(
        "--out",
        required=True,
        help="Output directory for sliced 512x512 PNG icons",
    )
    parser.add_argument(
        "--manifest",
        default=str(DEFAULT_MANIFEST),
        help=f"Path to grid_manifest.json (default: {DEFAULT_MANIFEST.relative_to(REPO_ROOT)})",
    )
    parser.add_argument(
        "--cell-size",
        type=int,
        default=None,
        help="Output icon size in pixels (default: manifest cell_size, usually 512)",
    )
    parser.add_argument(
        "--trim",
        action="store_true",
        help="Trim transparent padding around each glyph and recenter inside the cell",
    )
    parser.add_argument(
        "--glyph-scale",
        type=float,
        default=None,
        help="Scale factor for glyph relative to cell size (default: 0.80 with --trim, 0.62 with --plate)",
    )
    parser.add_argument(
        "--plate",
        help="Optional 512x512 base plate PNG (e.g. samples/white_squircle_base.png) to composite glyphs onto",
    )
    parser.add_argument(
        "--margin-pct",
        type=float,
        default=0.0,
        help="Optional fraction to shave off each cell edge before cropping (e.g. 0.02)",
    )
    parser.add_argument(
        "--preview",
        help="Optional output path for a contact-sheet preview PNG",
    )
    args = parser.parse_args()

    if bool(args.input_dir) == bool(args.grid):
        parser.error("Provide exactly one of <input_dir> OR --grid <file.png>.")
    if not (0.0 <= args.margin_pct < 0.4):
        parser.error("--margin-pct must be between 0.0 and 0.4.")
    if args.glyph_scale is not None and not (0.1 <= args.glyph_scale <= 1.5):
        parser.error("--glyph-scale must be between 0.1 and 1.5.")

    slice_grids(
        input_dir=Path(args.input_dir) if args.input_dir else None,
        single_grid=Path(args.grid) if args.grid else None,
        out_dir=Path(args.out),
        manifest_path=Path(args.manifest),
        cell_size=args.cell_size,
        trim=args.trim,
        glyph_scale=args.glyph_scale,
        plate_path=Path(args.plate) if args.plate else None,
        margin_pct=args.margin_pct,
        preview_path=Path(args.preview) if args.preview else None,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

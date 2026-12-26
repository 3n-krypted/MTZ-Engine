#!/usr/bin/env python3
"""MTZ-Engine: Cross-platform Xiaomi / HyperOS .mtz builder & verifier.

Usage:
    python scripts/pack_mtz.py themes/sample-mono-white
    python scripts/pack_mtz.py themes/my-theme --out output/MY_THEME.mtz
    python scripts/pack_mtz.py --verify output/MY_THEME.mtz
"""

from __future__ import annotations

import argparse
import io
import json
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

from PIL import Image, ImageDraw, ImageOps

from pack_widgets import (
    PackagedWidget,
    collect_and_pack_widgets,
    verify_bundled_widgets_in_mtz,
    write_standalone_widget_pack,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = REPO_ROOT / "templates"
SAMPLES_DIR = REPO_ROOT / "samples"
DEFAULT_OUTPUT_DIR = REPO_ROOT / "output"

FOLDER_SLOTS = (
    "res/drawable-xxhdpi/icon_folder.png",
    "res/drawable-xxhdpi/icon_folder_light.png",
    "res/drawable-xxhdpi/folder_bg_grid_four_reserved.png",
    "res/drawable-xxhdpi/folder_bg_grid_four_light_reserved.png",
)

FORBIDDEN_TOP_LEVEL = {
    "com.android.systemui",
    "miui.systemui.plugin",
    "framework-res",
    "framework-miui-res",
    "com.miui.home",
    "com.miui.fliphome",
}


def resolve_repo_path(raw: str | None, base_dir: Path) -> Path | None:
    if not raw:
        return None
    p = Path(raw)
    if p.is_absolute():
        return p
    rel_to_theme = (base_dir / p).resolve()
    if rel_to_theme.exists():
        return rel_to_theme
    return (REPO_ROOT / p).resolve()


def parse_hex_rgb(hex_color: str, fallback: tuple[int, int, int]) -> tuple[int, int, int]:
    cleaned = hex_color.strip().lstrip("#")
    if len(cleaned) == 6:
        try:
            return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))
        except ValueError:
            pass
    return fallback


def make_transparent_folder_bytes() -> bytes:
    img = Image.new("RGBA", (900, 900), (0, 0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def make_gradient_wallpaper(
    width: int,
    height: int,
    top_hex: str = "#1C1F24",
    bottom_hex: str = "#0E1013",
) -> Image.Image:
    top = parse_hex_rgb(top_hex, (28, 31, 36))
    bot = parse_hex_rgb(bottom_hex, (14, 16, 19))
    img = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(img)
    denom = max(1, height - 1)
    for y in range(height):
        t = y / denom
        r = int(top[0] + (bot[0] - top[0]) * t)
        g = int(top[1] + (bot[1] - top[1]) * t)
        b = int(top[2] + (bot[2] - top[2]) * t)
        draw.line([(0, y), (width, y)], fill=(r, g, b))
    return img


def make_launcher_preview(wallpaper: Image.Image, icon_paths: list[Path]) -> bytes:
    pw, ph = 1080, 2400
    canvas = wallpaper.resize((pw, ph), Image.Resampling.LANCZOS).convert("RGBA")

    cols = 4
    icon_size = 180
    gap_x = 60
    gap_y = 90
    total_w = cols * icon_size + (cols - 1) * gap_x
    start_x = (pw - total_w) // 2
    start_y = 320

    preferred = [
        "com.android.camera.png",
        "com.android.gallery3d.png",
        "com.android.settings.png",
        "com.android.chrome.png",
        "com.android.contacts.png",
        "com.android.mms.png",
        "com.android.deskclock.png",
        "com.android.music.png",
        "com.android.providers.downloads.png",
        "com.android.soundrecorder.png",
        "com.android.bluetooth.png",
        "android.png",
    ]
    by_name = {p.name: p for p in icon_paths}
    chosen: list[Path] = []
    for name in preferred:
        if name in by_name:
            chosen.append(by_name[name])
    for p in icon_paths:
        if len(chosen) >= 16:
            break
        if p not in chosen:
            chosen.append(p)

    for idx, icon_path in enumerate(chosen[:16]):
        row = idx // cols
        col = idx % cols
        x = start_x + col * (icon_size + gap_x)
        y = start_y + row * (icon_size + gap_y)
        with Image.open(icon_path) as im:
            tile = im.convert("RGBA").resize((icon_size, icon_size), Image.Resampling.LANCZOS)
            canvas.alpha_composite(tile, (x, y))

    buf = io.BytesIO()
    canvas.convert("RGB").save(buf, format="JPEG", quality=92, subsampling=0)
    return buf.getvalue()


INVALID_XML_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _xml_text(field_name: str, value: object) -> str:
    raw = str(value)
    if INVALID_XML_CTRL_RE.search(raw):
        raise ValueError(f"Invalid XML control character found in description field '{field_name}'")
    return xml_escape(raw, {'"': "&quot;", "'": "&apos;"})


def render_description_xml(cfg: dict) -> bytes:
    tpl = (TEMPLATES_DIR / "description.xml.tpl").read_text(encoding="utf-8")
    replacements = {
        "{{TITLE}}": _xml_text("title", cfg.get("title", "Untitled Theme")),
        "{{AUTHOR}}": _xml_text("author", cfg.get("author", "MTZ-Engine")),
        "{{DESIGNER}}": _xml_text("designer", cfg.get("designer", cfg.get("author", "MTZ-Engine"))),
        "{{VERSION}}": _xml_text("version", cfg.get("version", "1.0")),
        "{{UI_VERSION}}": _xml_text("uiVersion", cfg.get("uiVersion", 17)),
        "{{EDITOR_VERSION}}": _xml_text("editorVersion", cfg.get("editorVersion", "2.0.8")),
        "{{MIUI_ADAPTER_VERSION}}": _xml_text("miuiAdapterVersion", cfg.get("miuiAdapterVersion", "3.3")),
    }
    for k, v in replacements.items():
        tpl = tpl.replace(k, v)
    xml_bytes = tpl.encode("utf-8")
    # Fail fast before writing an invalid package
    ET.fromstring(xml_bytes)
    return xml_bytes


def build_mtz(
    theme_dir: Path,
    out_path: Path | None = None,
    export_widget_pack: bool = False,
) -> Path:
    cfg_path = theme_dir / "theme.json"
    if not cfg_path.is_file():
        raise FileNotFoundError(f"Missing theme config: {cfg_path}")

    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    title = str(cfg.get("title", theme_dir.name))
    slug = str(cfg.get("outputName", title.replace(" ", "_")))
    if not slug.lower().endswith(".mtz"):
        slug = f"{slug}.mtz"

    mtz_out = out_path or (DEFAULT_OUTPUT_DIR / slug)
    mtz_out.parent.mkdir(parents=True, exist_ok=True)

    icons_dir = resolve_repo_path(cfg.get("iconsDir"), theme_dir)
    if icons_dir is None or not icons_dir.is_dir():
        raise FileNotFoundError(f"Icons directory not found: {cfg.get('iconsDir')}")
    icon_paths = sorted(p for p in icons_dir.glob("*.png") if p.is_file())
    if not icon_paths:
        raise ValueError(f"No .png icons found in {icons_dir}")

    # Fallback filter config (light or dark plate)
    filter_mode = str(cfg.get("fallbackFilter", "light")).lower()
    custom_transform = resolve_repo_path(cfg.get("transformConfig"), theme_dir)
    if custom_transform and custom_transform.is_file():
        transform_bytes = custom_transform.read_bytes()
    else:
        tpl_name = "transform_config_dark.xml" if filter_mode == "dark" else "transform_config_light.xml"
        transform_bytes = (TEMPLATES_DIR / tpl_name).read_bytes()

    # Optional icon_pattern (fallback base plate)
    pattern_path = resolve_repo_path(cfg.get("iconPattern"), theme_dir)
    # Optional custom icon_mask
    mask_path = resolve_repo_path(cfg.get("iconMask"), theme_dir)
    # Optional custom folder dir (defaults to samples/folders_transparent/, falling back to alpha=0 900x900 PNGs)
    folder_dir = resolve_repo_path(cfg.get("folderDir"), theme_dir)
    default_folder_dir = SAMPLES_DIR / "folders_transparent"
    transparent_folder_bytes = make_transparent_folder_bytes()

    # Build inner `icons` ZIP (DEFLATED)
    icons_buf = io.BytesIO()
    with zipfile.ZipFile(icons_buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as iz:
        iz.writestr("transform_config.xml", transform_bytes)
        if pattern_path and pattern_path.is_file():
            iz.write(pattern_path, arcname="res/drawable-xxhdpi/icon_pattern.png")
        if mask_path and mask_path.is_file():
            iz.write(mask_path, arcname="res/drawable-xxhdpi/icon_mask.png")

        for slot in FOLDER_SLOTS:
            fname = Path(slot).name
            custom_folder = folder_dir / fname if folder_dir else None
            default_folder = default_folder_dir / fname
            if custom_folder and custom_folder.is_file():
                iz.write(custom_folder, arcname=slot)
            elif default_folder.is_file():
                iz.write(default_folder, arcname=slot)
            else:
                iz.writestr(slot, transparent_folder_bytes)

        for pf in icon_paths:
            iz.write(pf, arcname=f"res/drawable-xxhdpi/{pf.name}")

    # Wallpaper (1220x2712 JPEG q=98, subsampling=0)
    wp_path = resolve_repo_path(cfg.get("wallpaper"), theme_dir)
    if wp_path and wp_path.is_file():
        wp_img = Image.open(wp_path).convert("RGB")
        if wp_img.size != (1220, 2712):
            wp_img = ImageOps.fit(wp_img, (1220, 2712), method=Image.Resampling.LANCZOS)
    else:
        wp_colors = cfg.get("wallpaperGradient", ["#1C1F24", "#0E1013"])
        wp_img = make_gradient_wallpaper(1220, 2712, wp_colors[0], wp_colors[1])
    wp_buf = io.BytesIO()
    wp_img.save(wp_buf, format="JPEG", quality=98, subsampling=0)
    wp_bytes = wp_buf.getvalue()

    # Preview launcher (1080x2400 JPEG)
    prev_path = resolve_repo_path(cfg.get("preview"), theme_dir)
    if prev_path and prev_path.is_file():
        prev_bytes = Image.open(prev_path).convert("RGB")
        p_buf = io.BytesIO()
        prev_bytes.save(p_buf, format="JPEG", quality=92, subsampling=0)
        prev_bytes_out = p_buf.getvalue()
    else:
        prev_bytes_out = make_launcher_preview(wp_img, icon_paths)

    desc_bytes = render_description_xml(cfg)

    # Optional Aether Widgets (bundled strictly under aether_widgets/)
    raw_widgets_dir = cfg.get("widgetsDir")
    if raw_widgets_dir:
        widgets_dir = resolve_repo_path(str(raw_widgets_dir), theme_dir)
        if widgets_dir is None or not widgets_dir.is_dir():
            raise FileNotFoundError(f"Widgets directory not found: {raw_widgets_dir}")
    else:
        default_widgets_dir = theme_dir / "widgets"
        widgets_dir = default_widgets_dir if default_widgets_dir.is_dir() else None

    packaged_widgets: list[PackagedWidget] = []
    if widgets_dir is not None:
        packaged_widgets = collect_and_pack_widgets(widgets_dir)
        for pw in packaged_widgets:
            for warn in pw.warnings:
                print(f"WARN [widget {pw.arcname}]: {warn}")

    # Outer .mtz archive (STORED, icons + wallpaper + optional aether_widgets/)
    with zipfile.ZipFile(mtz_out, "w", compression=zipfile.ZIP_STORED) as z:
        z.writestr("description.xml", desc_bytes)
        z.writestr("icons", icons_buf.getvalue())
        z.writestr("wallpaper/default_wallpaper.jpg", wp_bytes)
        z.writestr("wallpaper/default_lock_wallpaper.jpg", wp_bytes)
        z.writestr("preview/preview_launcher_0.jpg", prev_bytes_out)
        for pw in packaged_widgets:
            z.writestr(f"aether_widgets/{pw.arcname}", pw.data)

    size_mb = mtz_out.stat().st_size / (1024 * 1024)
    widget_suffix = f" | {len(packaged_widgets)} aether widget(s)" if packaged_widgets else ""
    print(f"OK: Built {mtz_out} ({size_mb:.2f} MB) | {len(icon_paths)} icons{widget_suffix}")

    should_export_pack = export_widget_pack or bool(cfg.get("exportWidgetPack", False))
    if should_export_pack and packaged_widgets:
        pack_out = mtz_out.with_name(f"{mtz_out.stem}_widgets.zip")
        write_standalone_widget_pack(packaged_widgets, pack_out)
        print(f"OK: Exported standalone widget pack {pack_out} ({len(packaged_widgets)} item(s))")

    return mtz_out


def verify_mtz(mtz_path: Path) -> None:
    if not mtz_path.is_file():
        raise FileNotFoundError(f"MTZ not found: {mtz_path}")

    with zipfile.ZipFile(mtz_path, "r") as z:
        names = z.namelist()
        bad = FORBIDDEN_TOP_LEVEL.intersection(names)
        if bad:
            raise AssertionError(f"Forbidden System/Framework modules found: {sorted(bad)}")
        for required in ("description.xml", "icons", "wallpaper/default_wallpaper.jpg", "preview/preview_launcher_0.jpg"):
            if required not in names:
                raise AssertionError(f"Missing top-level entry: {required}")

        try:
            ET.fromstring(z.read("description.xml"))
        except ET.ParseError as exc:
            raise AssertionError(f"Invalid XML in description.xml: {exc}") from exc

        with zipfile.ZipFile(io.BytesIO(z.read("icons")), "r") as iz:
            inames = iz.namelist()
            if "transform_config.xml" not in inames:
                raise AssertionError("Missing transform_config.xml inside icons archive")
            try:
                ET.fromstring(iz.read("transform_config.xml"))
            except ET.ParseError as exc:
                raise AssertionError(f"Invalid XML in transform_config.xml: {exc}") from exc
            for slot in FOLDER_SLOTS:
                if slot not in inames:
                    raise AssertionError(f"Missing folder slot inside icons archive: {slot}")
            app_icons = [n for n in inames if n.startswith("res/drawable-xxhdpi/") and n.endswith(".png")]
            print(f"Verify OK: {mtz_path.name} | {len(names)} top entries | {len(app_icons)} drawable PNGs")
            print("XML OK: description.xml & transform_config.xml valid")

        wp = Image.open(io.BytesIO(z.read("wallpaper/default_wallpaper.jpg")))
        if wp.size != (1220, 2712):
            raise AssertionError(f"Expected 1220x2712 wallpaper, got {wp.size}")
        print(f"Wallpaper OK: {wp.size} {wp.mode}")

        widget_count, widget_warnings = verify_bundled_widgets_in_mtz(z)
        if widget_count > 0:
            for warn in widget_warnings:
                print(f"WARN [aether_widgets]: {warn}")
            print(f"Aether Widgets OK: {widget_count} item(s) | {len(widget_warnings)} warning(s)")


def main() -> int:
    parser = argparse.ArgumentParser(description="Build & verify Xiaomi/HyperOS .mtz packages.")
    parser.add_argument("theme_dir", nargs="?", help="Path to theme folder containing theme.json")
    parser.add_argument("--out", help="Optional output .mtz path")
    parser.add_argument(
        "--export-widget-pack",
        action="store_true",
        help="Also export standalone output/<THEME>_widgets.zip when widgets are present",
    )
    parser.add_argument("--verify", help="Verify an existing .mtz file only")
    args = parser.parse_args()

    if args.verify:
        verify_mtz(Path(args.verify))
        return 0

    if not args.theme_dir:
        parser.error("Provide a theme directory (e.g. themes/sample-mono-white) or --verify <file.mtz>")

    out_path = Path(args.out) if args.out else None
    built = build_mtz(
        Path(args.theme_dir),
        out_path=out_path,
        export_widget_pack=args.export_widget_pack,
    )
    verify_mtz(built)
    return 0


if __name__ == "__main__":
    sys.exit(main())

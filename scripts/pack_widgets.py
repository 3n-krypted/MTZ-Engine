#!/usr/bin/env python3
"""MTZ-Engine: Aether Widget (Schema v2) validator, .aether bundler & packager.

Matches Aether v1.0.13's `aether_widgets/` contract and zip limits so every
bundled widget imports on the first try and stays editable in Widget Studio.

Usage:
    python scripts/pack_widgets.py themes/sample-mono-white/widgets
    python scripts/pack_widgets.py themes/sample-mono-white/widgets --out output/SAMPLE_MONO_WHITE_widgets.zip
    python scripts/pack_widgets.py --verify output/SAMPLE_MONO_WHITE.mtz
    python scripts/pack_widgets.py --verify path/to/widget.aether
"""

from __future__ import annotations

import argparse
import io
import json
import re
import sys
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

# Matches Aether WidgetRepository.kt limits
MAX_CANDIDATE_JSON_BYTES = 2 * 1024 * 1024       # 2 MB
MAX_FONT_BYTES = 12 * 1024 * 1024                # 12 MB
MAX_BUNDLE_ENTRIES = 300
MAX_BUNDLE_TOTAL_BYTES = 40 * 1024 * 1024        # 40 MB
MAX_BUNDLE_ENTRY_BYTES = 12 * 1024 * 1024        # 12 MB
MAX_PACK_ENTRIES = 1200
MAX_PACK_TOTAL_BYTES = 120 * 1024 * 1024         # 120 MB
MAX_PACK_ENTRY_BYTES = 40 * 1024 * 1024          # 40 MB
MAX_PACK_NESTING_DEPTH = 3

VALID_LAYER_TYPES = {"shape", "text", "path", "image", "group"}
VALID_SHAPES = {
    "rect",
    "pill",
    "circle",
    "triangle",
    "right_triangle",
    "hexagon",
    "slice",
    "arc",
    "bar",
    "line",
}
VALID_FONT_WEIGHTS = {"thin", "light", "normal", "medium", "semibold", "bold", "black", "mono"}
VALID_ALIGN = {"left", "center", "right"}
VALID_VERTICAL_ALIGN = {"top", "center", "bottom"}
VALID_LAYOUT_MODE = {"free", "row", "column"}
VALID_ALIGN_ITEMS = {"start", "center", "end"}
VALID_BLEND_MODES = {"normal", "clear", "cutout", "multiply", "lighten"}
VALID_REMOVE_COLOR = {"none", "black", "white"}
VALID_MASK_MODES = {"none", "clip_next", "clip_all", "invert_next", "invert_all"}
VALID_GRADIENT_TYPES = {"linear", "radial", "sweep"}
VALID_STROKE_CAPS = {"round", "butt", "square"}
VALID_FILL_TYPES = {"nonZero", "evenOdd"}
VALID_SCALE_TYPES = {"crop", "fit"}
VALID_ACTION_TYPES = {
    "launch_app",
    "open_uri",
    "toggle_state",
    "refresh",
    "media_play_pause",
    "media_next",
    "media_prev",
    "open_media_app",
    "volume_up",
    "volume_down",
}
ACTION_REQUIRED_FIELDS = {
    "launch_app": "packageName",
    "open_uri": "uri",
    "toggle_state": "key",
}
FONT_EXTS = {".ttf", ".otf"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
ARCHIVE_EXTS = {".aether", ".zip"}

HEX_COLOR_RE = re.compile(r"^#(?:[0-9A-Fa-f]{6}|[0-9A-Fa-f]{8})$")
DRIVE_LETTER_RE = re.compile(r"^[A-Za-z]:")
URL_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")
SAFE_SLUG_RE = re.compile(r"[^A-Za-z0-9._-]+")
TOKEN_RE = re.compile(r"\{\{.*?\}\}")


@dataclass
class ValidationResult:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    widget_id: str | None = None
    widget_name: str | None = None

    @property
    def ok(self) -> bool:
        return not self.errors


@dataclass
class PackagedWidget:
    arcname: str          # filename inside aether_widgets/, e.g. "mono-clock.aether"
    data: bytes           # packed .aether zip or .json/.zip bytes
    source_path: Path
    widget_names: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def is_junk_name(name: str) -> bool:
    parts = PurePosixPath(name.replace("\\", "/")).parts
    for part in parts:
        low = part.lower()
        if low.startswith("._") or low in {".ds_store", "__macosx", "thumbs.db", "desktop.ini"}:
            return True
    return False


def normalize_safe_zip_path(raw: str) -> str | None:
    if not raw or "\\" in raw:
        return None
    if raw.startswith("/") or DRIVE_LETTER_RE.match(raw):
        return None
    parts: list[str] = []
    for part in raw.split("/"):
        if part in {"", "."}:
            continue
        if part == "..":
            return None
        parts.append(part)
    if not parts:
        return None
    return "/".join(parts)


def sanitize_filename(name: str, fallback: str = "widget") -> str:
    cleaned = SAFE_SLUG_RE.sub("-", name).strip("-.")
    return cleaned or fallback


def unique_filename(desired: str, used_lower: set[str]) -> str:
    p = PurePosixPath(desired)
    stem = sanitize_filename(p.stem, "widget")
    suffix = p.suffix.lower() or ".aether"
    candidate = f"{stem}{suffix}"
    counter = 2
    while candidate.lower() in used_lower:
        candidate = f"{stem}_{counter}{suffix}"
        counter += 1
    used_lower.add(candidate.lower())
    return candidate


def _is_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def _check_color(val: Any, ctx: str, result: ValidationResult) -> None:
    if val is None:
        return
    if not isinstance(val, str):
        result.errors.append(f"{ctx}: color must be a string, got {type(val).__name__}")
        return
    stripped = val.strip()
    if not stripped or "{{" in stripped:
        return
    if not HEX_COLOR_RE.match(stripped):
        result.errors.append(f"{ctx}: invalid hex color '{val}' (use #RRGGBB or #AARRGGBB)")
        return
    if len(stripped) == 9:
        alpha = stripped[1:3].upper()
        tail = stripped[7:9].upper()
        if tail == "00" and alpha not in {"00", "FF"}:
            result.warnings.append(
                f"{ctx}: color '{val}' ends with '00' — confirm Android #AARRGGBB alpha-first order (not CSS #RRGGBBAA)"
            )


def _check_gradient(grad: Any, ctx: str, result: ValidationResult) -> None:
    if grad is None:
        return
    if not isinstance(grad, dict):
        result.errors.append(f"{ctx}: gradient must be an object")
        return
    gtype = grad.get("type")
    if gtype is not None and gtype not in VALID_GRADIENT_TYPES:
        result.errors.append(f"{ctx}.type: invalid gradient type '{gtype}'")
    colors = grad.get("colors")
    if not isinstance(colors, list) or len(colors) < 2:
        result.errors.append(f"{ctx}.colors: must be a list of at least 2 hex colors")
    else:
        for i, c in enumerate(colors):
            _check_color(c, f"{ctx}.colors[{i}]", result)


def _check_shadow(shadow: Any, ctx: str, result: ValidationResult) -> None:
    if shadow is None:
        return
    if not isinstance(shadow, dict):
        result.errors.append(f"{ctx}: shadow must be an object")
        return
    _check_color(shadow.get("color"), f"{ctx}.color", result)


def _check_asset_ref(
    raw_ref: Any,
    ctx: str,
    available_files: set[str] | None,
    allowed_exts: set[str],
    result: ValidationResult,
    is_font: bool = False,
) -> None:
    if raw_ref is None:
        return
    if not isinstance(raw_ref, str):
        result.errors.append(f"{ctx}: asset reference must be a string")
        return
    ref = raw_ref.strip()
    if not ref or "{{" in ref or URL_SCHEME_RE.match(ref):
        return
    if is_font and "/" not in ref and "\\" not in ref and "." not in ref:
        # Named system font fallback (not a bundled file)
        return
    if "\\" in ref or ref.startswith("/") or DRIVE_LETTER_RE.match(ref) or ".." in ref.split("/"):
        result.errors.append(f"{ctx}: unsafe or non-relative asset path '{raw_ref}'")
        return
    norm = normalize_safe_zip_path(ref)
    if not norm:
        result.errors.append(f"{ctx}: invalid asset path '{raw_ref}'")
        return
    ext = PurePosixPath(norm).suffix.lower()
    if allowed_exts and ext not in allowed_exts:
        label = "font" if is_font else "image"
        result.warnings.append(f"{ctx}: unexpected {label} extension for '{norm}'")
    if available_files is not None and norm not in available_files:
        # Check if it only differs by case
        low_map = {f.lower(): f for f in available_files}
        if norm.lower() in low_map:
            result.errors.append(
                f"{ctx}: case mismatch for asset '{norm}' (found '{low_map[norm.lower()]}')"
            )
        else:
            result.errors.append(f"{ctx}: missing bundled asset '{norm}'")


def _check_non_null_fields(obj: dict[str, Any], ctx: str, fields: tuple[str, ...], result: ValidationResult) -> None:
    for f in fields:
        if f in obj and obj[f] is None:
            result.errors.append(f"{ctx}.{f}: must not be null")


def _validate_layer(
    layer: Any,
    ctx: str,
    available_files: set[str] | None,
    result: ValidationResult,
) -> None:
    if not isinstance(layer, dict):
        result.errors.append(f"{ctx}: layer must be an object")
        return

    ltype = layer.get("type")
    if ltype not in VALID_LAYER_TYPES:
        result.errors.append(f"{ctx}.type: invalid layer type '{ltype}' (allowed: {sorted(VALID_LAYER_TYPES)})")
        return

    _check_non_null_fields(
        layer,
        ctx,
        ("x", "y", "width", "height", "alpha", "pivotX", "pivotY", "locked", "flipX", "flipY"),
        result,
    )

    if "rotation" in layer and layer["rotation"] is not None:
        if not isinstance(layer["rotation"], str):
            result.errors.append(
                f"{ctx}.rotation: must be a string (e.g. \"45\" or \"{{{{hour_angle}}}}\"), got {type(layer['rotation']).__name__}"
            )

    if layer.get("locked") is True:
        result.warnings.append(f"{ctx}.locked: true (keep unlocked/false so layer stays editable in Studio)")

    for enum_key, allowed in (
        ("blendMode", VALID_BLEND_MODES),
        ("removeColor", VALID_REMOVE_COLOR),
        ("maskMode", VALID_MASK_MODES),
    ):
        val = layer.get(enum_key)
        if val is not None and (not isinstance(val, str) or val not in allowed):
            result.errors.append(f"{ctx}.{enum_key}: invalid value '{val}' (allowed: {sorted(allowed)})")

    if ltype == "shape":
        shape = layer.get("shape", "rect")
        if shape not in VALID_SHAPES:
            result.errors.append(f"{ctx}.shape: invalid shape '{shape}' (allowed: {sorted(VALID_SHAPES)})")
        _check_non_null_fields(
            layer,
            ctx,
            ("cornerRadius", "strokeWidth", "strokeDash", "strokeDashGap", "startAngle", "sweepAngle", "segments", "segmentGap", "fillImageBlur", "fillImageDim", "fillImageGrayscale"),
            result,
        )
        for ck in ("fillColor", "strokeColor", "trackColor"):
            _check_color(layer.get(ck), f"{ctx}.{ck}", result)
        _check_gradient(layer.get("fillGradient"), f"{ctx}.fillGradient", result)
        _check_gradient(layer.get("strokeGradient"), f"{ctx}.strokeGradient", result)
        _check_shadow(layer.get("shadow"), f"{ctx}.shadow", result)
        if layer.get("strokeCap") is not None and layer.get("strokeCap") not in VALID_STROKE_CAPS:
            result.errors.append(f"{ctx}.strokeCap: invalid value '{layer.get('strokeCap')}'")
        if layer.get("fillImageScaleType") is not None and layer.get("fillImageScaleType") not in VALID_SCALE_TYPES:
            result.errors.append(f"{ctx}.fillImageScaleType: invalid value '{layer.get('fillImageScaleType')}'")
        _check_asset_ref(layer.get("fillImage"), f"{ctx}.fillImage", available_files, IMAGE_EXTS, result)
        if shape == "arc" and layer.get("fillColor") not in (None, "", "#00000000"):
            result.warnings.append(f"{ctx}: arc shapes use strokeColor/strokeWidth (fillColor is usually '#00000000' or omitted)")

    elif ltype == "path":
        if not isinstance(layer.get("pathData"), str) or not layer["pathData"].strip():
            result.errors.append(f"{ctx}.pathData: required non-empty SVG path string")
        for req_num in ("viewportWidth", "viewportHeight"):
            if req_num not in layer or not _is_number(layer[req_num]) or layer[req_num] <= 0:
                result.errors.append(f"{ctx}.{req_num}: required positive number")
        _check_non_null_fields(
            layer,
            ctx,
            ("strokeWidth", "strokeDash", "strokeDashGap"),
            result,
        )
        for ck in ("fillColor", "strokeColor"):
            _check_color(layer.get(ck), f"{ctx}.{ck}", result)
        _check_gradient(layer.get("fillGradient"), f"{ctx}.fillGradient", result)
        _check_gradient(layer.get("strokeGradient"), f"{ctx}.strokeGradient", result)
        _check_shadow(layer.get("shadow"), f"{ctx}.shadow", result)
        if layer.get("fillType") is not None and layer.get("fillType") not in VALID_FILL_TYPES:
            result.errors.append(f"{ctx}.fillType: invalid value '{layer.get('fillType')}'")
        if layer.get("strokeCap") is not None and layer.get("strokeCap") not in VALID_STROKE_CAPS:
            result.errors.append(f"{ctx}.strokeCap: invalid value '{layer.get('strokeCap')}'")

    elif ltype == "text":
        _check_non_null_fields(
            layer,
            ctx,
            ("fontSize", "strokeWidth", "maxLines", "letterSpacing", "lineSpacingMultiplier", "uppercase", "curveRadius"),
            result,
        )
        _check_color(layer.get("color"), f"{ctx}.color", result)
        _check_color(layer.get("strokeColor"), f"{ctx}.strokeColor", result)
        _check_gradient(layer.get("fillGradient"), f"{ctx}.fillGradient", result)
        _check_shadow(layer.get("shadow"), f"{ctx}.shadow", result)
        _check_asset_ref(layer.get("font"), f"{ctx}.font", available_files, FONT_EXTS, result, is_font=True)
        for enum_key, allowed in (
            ("fontWeight", VALID_FONT_WEIGHTS),
            ("align", VALID_ALIGN),
            ("verticalAlign", VALID_VERTICAL_ALIGN),
        ):
            val = layer.get(enum_key)
            if val is not None and val not in allowed:
                result.errors.append(f"{ctx}.{enum_key}: invalid value '{val}' (allowed: {sorted(allowed)})")

        font_size = layer.get("fontSize", 18)
        height = layer.get("height", 40)
        max_lines = layer.get("maxLines", 1)
        if _is_number(font_size) and _is_number(height) and _is_number(max_lines) and font_size > 0 and max_lines > 0:
            min_height = font_size * 1.38 * max_lines
            if height + 0.5 < min_height:
                result.warnings.append(
                    f"{ctx}: text height {height} < recommended {min_height:.1f} (fontSize={font_size} * 1.38 * maxLines={max_lines})"
                )

        raw_text = layer.get("text", "")
        if isinstance(raw_text, str) and not layer.get("uppercase", False):
            static_only = TOKEN_RE.sub("", raw_text).strip()
            alpha_chars = [c for c in static_only if c.isalpha()]
            if len(alpha_chars) >= 5 and " " in static_only and static_only == static_only.upper():
                result.warnings.append(
                    f"{ctx}.text: '{raw_text}' is hardcoded ALL CAPS — prefer natural casing with uppercase: true for Quick Style compatibility"
                )

    elif ltype == "image":
        if not isinstance(layer.get("src"), str) or not layer["src"].strip():
            result.errors.append(f"{ctx}.src: required non-empty string")
        else:
            _check_asset_ref(layer.get("src"), f"{ctx}.src", available_files, IMAGE_EXTS, result)
        _check_asset_ref(layer.get("fallbackSrc"), f"{ctx}.fallbackSrc", available_files, IMAGE_EXTS, result)
        _check_color(layer.get("tint"), f"{ctx}.tint", result)
        _check_non_null_fields(layer, ctx, ("cornerRadius", "blurRadius", "dimAmount", "grayscale"), result)
        if layer.get("scaleType") is not None and layer.get("scaleType") not in VALID_SCALE_TYPES:
            result.errors.append(f"{ctx}.scaleType: invalid value '{layer.get('scaleType')}'")

    elif ltype == "group":
        _check_non_null_fields(layer, ctx, ("spacing",), result)
        _check_color(layer.get("tintColor"), f"{ctx}.tintColor", result)
        _check_color(layer.get("sharedStrokeColor"), f"{ctx}.sharedStrokeColor", result)
        if layer.get("layoutMode") is not None and layer.get("layoutMode") not in VALID_LAYOUT_MODE:
            result.errors.append(f"{ctx}.layoutMode: invalid value '{layer.get('layoutMode')}'")
        if layer.get("alignItems") is not None and layer.get("alignItems") not in VALID_ALIGN_ITEMS:
            result.errors.append(f"{ctx}.alignItems: invalid value '{layer.get('alignItems')}'")
        children = layer.get("children")
        if not isinstance(children, list):
            result.errors.append(f"{ctx}.children: must be a list")
        else:
            for idx, child in enumerate(children):
                _validate_layer(child, f"{ctx}.children[{idx}]", available_files, result)


def validate_preset_bytes(
    raw_bytes: bytes,
    label: str,
    available_files: set[str] | None = None,
) -> ValidationResult:
    result = ValidationResult()

    if len(raw_bytes) <= 0:
        result.errors.append(f"{label}: preset JSON is empty")
        return result
    if len(raw_bytes) > MAX_CANDIDATE_JSON_BYTES:
        result.errors.append(
            f"{label}: preset JSON exceeds 2 MB limit ({len(raw_bytes)} bytes)"
        )
        return result

    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        result.errors.append(f"{label}: not valid UTF-8 ({exc})")
        return result

    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        result.errors.append(f"{label}: invalid JSON ({exc.msg} at line {exc.lineno}, col {exc.colno})")
        return result

    if not isinstance(data, dict):
        result.errors.append(f"{label}: root must be a JSON object")
        return result

    if "globals" in data:
        result.errors.append(f"{label}: root must not contain 'globals' (removed from Aether Studio)")

    if data.get("schemaVersion") != 2:
        result.errors.append(f"{label}: schemaVersion must be integer 2, got {data.get('schemaVersion')!r}")

    for req_str in ("id", "name", "author"):
        val = data.get(req_str)
        if not isinstance(val, str) or not val.strip():
            result.errors.append(f"{label}: root '{req_str}' must be a non-empty string")
    result.widget_id = data.get("id") if isinstance(data.get("id"), str) else None
    result.widget_name = data.get("name") if isinstance(data.get("name"), str) else None

    canvas = data.get("canvas")
    if not isinstance(canvas, dict):
        result.errors.append(f"{label}: 'canvas' must be an object")
    else:
        for dim in ("width", "height"):
            if dim not in canvas or not _is_number(canvas[dim]) or canvas[dim] <= 0:
                result.errors.append(f"{label}: canvas.{dim} must be a positive number")
        _check_non_null_fields(canvas, f"{label}: canvas", ("cornerRadius",), result)
        _check_color(canvas.get("backgroundColor"), f"{label}: canvas.backgroundColor", result)
        _check_gradient(canvas.get("backgroundGradient"), f"{label}: canvas.backgroundGradient", result)

    layers = data.get("layers")
    if not isinstance(layers, list):
        result.errors.append(f"{label}: 'layers' must be a list")
    else:
        for i, layer in enumerate(layers):
            _validate_layer(layer, f"{label}: layers[{i}]", available_files, result)

    touch_zones = data.get("touchZones")
    if touch_zones is None:
        result.errors.append(f"{label}: 'touchZones' must be a list (use [] if none)")
    elif not isinstance(touch_zones, list):
        result.errors.append(f"{label}: 'touchZones' must be a list")
    else:
        seen_ids: set[str] = set()
        for i, tz in enumerate(touch_zones):
            tctx = f"{label}: touchZones[{i}]"
            if not isinstance(tz, dict):
                result.errors.append(f"{tctx}: must be an object")
                continue
            zid = tz.get("id")
            if not isinstance(zid, str) or not zid.strip():
                result.errors.append(f"{tctx}.id: must be a non-empty string")
            elif zid in seen_ids:
                result.errors.append(f"{tctx}.id: duplicate touchZone id '{zid}'")
            else:
                seen_ids.add(zid)

            _check_non_null_fields(tz, tctx, ("x", "y", "width", "height"), result)
            zw, zh = tz.get("width", 0), tz.get("height", 0)
            if _is_number(zw) and _is_number(zh) and (zw < 56 or zh < 56):
                result.warnings.append(f"{tctx}: tap target {zw}x{zh} is smaller than recommended 56x56")

            action = tz.get("action")
            if not isinstance(action, dict):
                result.errors.append(f"{tctx}.action: must be an object")
                continue
            atype = action.get("type")
            if atype not in VALID_ACTION_TYPES:
                result.errors.append(f"{tctx}.action.type: invalid action '{atype}'")
            elif atype in ACTION_REQUIRED_FIELDS:
                rf = ACTION_REQUIRED_FIELDS[atype]
                rval = action.get(rf)
                if not isinstance(rval, str) or not rval.strip():
                    result.errors.append(f"{tctx}.action.{rf}: required non-empty string for '{atype}'")

    return result


def pack_widget_folder(folder: Path) -> tuple[bytes, ValidationResult]:
    preset_path = folder / "preset.json"
    if not preset_path.is_file():
        res = ValidationResult(errors=[f"{folder.name}: missing preset.json"])
        return b"", res

    files: dict[str, Path] = {}
    total_bytes = 0
    for p in sorted(folder.rglob("*")):
        if not p.is_file():
            continue
        rel_posix = p.relative_to(folder).as_posix()
        if is_junk_name(rel_posix):
            continue
        norm = normalize_safe_zip_path(rel_posix)
        if not norm:
            return b"", ValidationResult(errors=[f"{folder.name}: unsafe path '{rel_posix}'"])
        size = p.stat().st_size
        if size > MAX_BUNDLE_ENTRY_BYTES:
            return b"", ValidationResult(
                errors=[f"{folder.name}/{norm}: exceeds 12 MB single-entry limit ({size} bytes)"]
            )
        if norm.lower().startswith("fonts/") and size > MAX_FONT_BYTES:
            return b"", ValidationResult(
                errors=[f"{folder.name}/{norm}: font exceeds 12 MB limit ({size} bytes)"]
            )
        total_bytes += size
        files[norm] = p

    if len(files) > MAX_BUNDLE_ENTRIES:
        return b"", ValidationResult(
            errors=[f"{folder.name}: exceeds {MAX_BUNDLE_ENTRIES} entries limit ({len(files)})"]
        )
    if total_bytes > MAX_BUNDLE_TOTAL_BYTES:
        return b"", ValidationResult(
            errors=[f"{folder.name}: exceeds 40 MB bundle limit ({total_bytes} bytes)"]
        )

    preset_bytes = preset_path.read_bytes()
    val = validate_preset_bytes(
        preset_bytes,
        label=f"{folder.name}/preset.json",
        available_files=set(files.keys()),
    )
    if not val.ok:
        return b"", val

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for arcname, src in files.items():
            zf.write(src, arcname=arcname)
    return buf.getvalue(), val


def validate_archive_bytes(raw_bytes: bytes, label: str, depth: int = 0) -> tuple[list[str], list[str], list[str]]:
    """Validates a .aether or .zip widget bundle or multi-widget pack.

    Returns (widget_names, errors, warnings).
    """
    errors: list[str] = []
    warnings: list[str] = []
    widget_names: list[str] = []

    if depth > MAX_PACK_NESTING_DEPTH:
        return widget_names, [f"{label}: archive nesting exceeds depth {MAX_PACK_NESTING_DEPTH}"], warnings

    try:
        zf = zipfile.ZipFile(io.BytesIO(raw_bytes), "r")
    except zipfile.BadZipFile as exc:
        return widget_names, [f"{label}: invalid zip archive ({exc})"], warnings

    with zf:
        entries: dict[str, zipfile.ZipInfo] = {}
        total_uncompressed = 0
        for info in zf.infolist():
            if info.is_dir() or is_junk_name(info.filename):
                continue
            norm = normalize_safe_zip_path(info.filename)
            if not norm:
                errors.append(f"{label}: unsafe zip entry path '{info.filename}'")
                continue
            if info.file_size > MAX_PACK_ENTRY_BYTES:
                errors.append(f"{label}/{norm}: entry exceeds 40 MB limit ({info.file_size} bytes)")
                continue
            total_uncompressed += info.file_size
            entries[norm] = info

        if len(entries) > MAX_PACK_ENTRIES:
            errors.append(f"{label}: exceeds {MAX_PACK_ENTRIES} entries limit ({len(entries)})")
        if total_uncompressed > MAX_PACK_TOTAL_BYTES:
            errors.append(f"{label}: exceeds 120 MB unpacked limit ({total_uncompressed} bytes)")

        if errors:
            return widget_names, errors, warnings

        # Case 1: Root preset.json => single .aether bundle
        if "preset.json" in entries:
            res = validate_preset_bytes(
                zf.read("preset.json"),
                label=f"{label}/preset.json",
                available_files=set(entries.keys()),
            )
            errors.extend(res.errors)
            warnings.extend(res.warnings)
            if res.widget_name:
                widget_names.append(res.widget_name)
            return widget_names, errors, warnings

        # Case 2: Nested widget archives, subfolder preset.json, or loose .json presets
        nested_archives = [k for k in entries if PurePosixPath(k).suffix.lower() in ARCHIVE_EXTS]
        sub_presets = [k for k in entries if k.lower().endswith("/preset.json")]
        consumed_prefixes: list[str] = []

        for sub_p in sorted(sub_presets):
            prefix = sub_p.rsplit("/", 1)[0] + "/"
            consumed_prefixes.append(prefix)
            scoped = {
                k[len(prefix):]
                for k in entries
                if k.startswith(prefix)
            }
            res = validate_preset_bytes(
                zf.read(sub_p),
                label=f"{label}/{sub_p}",
                available_files=scoped,
            )
            errors.extend(res.errors)
            warnings.extend(res.warnings)
            if res.widget_name:
                widget_names.append(res.widget_name)

        for arch in sorted(nested_archives):
            wn, err, warn = validate_archive_bytes(zf.read(arch), f"{label}/{arch}", depth=depth + 1)
            widget_names.extend(wn)
            errors.extend(err)
            warnings.extend(warn)

        loose_jsons = [
            k for k in sorted(entries)
            if PurePosixPath(k).suffix.lower() == ".json"
            and k not in sub_presets
            and not any(k.startswith(pref) for pref in consumed_prefixes)
        ]
        for lj in loose_jsons:
            raw_j = zf.read(lj)
            # Only validate JSON files that look like widget presets (or single-file pack)
            try:
                probe = json.loads(raw_j.decode("utf-8"))
            except Exception:
                errors.append(f"{label}/{lj}: invalid JSON")
                continue
            if isinstance(probe, dict) and ("layers" in probe or probe.get("schemaVersion") == 2):
                res = validate_preset_bytes(raw_j, label=f"{label}/{lj}", available_files=None)
                errors.extend(res.errors)
                warnings.extend(res.warnings)
                if res.widget_name:
                    widget_names.append(res.widget_name)

        if not widget_names and not errors:
            errors.append(f"{label}: no valid Aether widgets found inside archive")

    return widget_names, errors, warnings


def collect_and_pack_widgets(widgets_dir: Path) -> list[PackagedWidget]:
    """Collects widget folders and loose .aether/.zip/.json files from widgets_dir."""
    if not widgets_dir.is_dir():
        return []

    packaged: list[PackagedWidget] = []
    all_errors: list[str] = []
    used_names: set[str] = set()

    for item in sorted(widgets_dir.iterdir(), key=lambda p: p.name.lower()):
        if is_junk_name(item.name):
            continue

        if item.is_dir():
            data, res = pack_widget_folder(item)
            if not res.ok:
                all_errors.extend(res.errors)
                continue
            arcname = unique_filename(f"{item.name}.aether", used_names)
            packaged.append(
                PackagedWidget(
                    arcname=arcname,
                    data=data,
                    source_path=item,
                    widget_names=[res.widget_name or item.name],
                    warnings=res.warnings,
                )
            )

        elif item.is_file():
            ext = item.suffix.lower()
            if ext == ".json":
                raw = item.read_bytes()
                res = validate_preset_bytes(raw, label=item.name, available_files=None)
                if not res.ok:
                    all_errors.extend(res.errors)
                    continue
                arcname = unique_filename(f"{item.stem}.json", used_names)
                packaged.append(
                    PackagedWidget(
                        arcname=arcname,
                        data=raw,
                        source_path=item,
                        widget_names=[res.widget_name or item.stem],
                        warnings=res.warnings,
                    )
                )
            elif ext in ARCHIVE_EXTS:
                raw = item.read_bytes()
                if len(raw) > MAX_PACK_TOTAL_BYTES:
                    all_errors.append(f"{item.name}: archive exceeds 120 MB limit")
                    continue
                # Support plain JSON text stored with .aether extension
                if ext == ".aether" and raw.lstrip()[:1] == b"{":
                    res = validate_preset_bytes(raw, label=item.name, available_files=None)
                    if not res.ok:
                        all_errors.extend(res.errors)
                        continue
                    arcname = unique_filename(f"{item.stem}.aether", used_names)
                    packaged.append(
                        PackagedWidget(
                            arcname=arcname,
                            data=raw,
                            source_path=item,
                            widget_names=[res.widget_name or item.stem],
                            warnings=res.warnings,
                        )
                    )
                else:
                    wn, errs, warns = validate_archive_bytes(raw, label=item.name)
                    if errs:
                        all_errors.extend(errs)
                        continue
                    arcname = unique_filename(f"{item.stem}{ext}", used_names)
                    packaged.append(
                        PackagedWidget(
                            arcname=arcname,
                            data=raw,
                            source_path=item,
                            widget_names=wn or [item.stem],
                            warnings=warns,
                        )
                    )

    if all_errors:
        joined = "\n  - ".join(all_errors)
        raise ValueError(f"Aether widget validation failed:\n  - {joined}")

    return packaged


def write_standalone_widget_pack(items: list[PackagedWidget], out_zip: Path) -> Path:
    if not items:
        raise ValueError("No widgets to export into standalone pack")
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_STORED) as zf:
        for item in items:
            zf.writestr(item.arcname, item.data)
    return out_zip


def verify_bundled_widgets_in_mtz(mtz_zip: zipfile.ZipFile) -> tuple[int, list[str]]:
    """Validates all entries inside `aether_widgets/` of an open MTZ ZipFile.

    Returns (top_level_item_count, warnings). Raises AssertionError on errors.
    """
    prefix = "aether_widgets/"
    matching: dict[str, zipfile.ZipInfo] = {}
    top_children: set[str] = set()
    total_bytes = 0

    for info in mtz_zip.infolist():
        if info.is_dir():
            continue
        norm = normalize_safe_zip_path(info.filename)
        if not norm or not norm.lower().startswith(prefix):
            continue
        rel = norm[len(prefix):]
        if not rel or is_junk_name(rel):
            continue
        child = rel.split("/", 1)[0]
        top_children.add(child)
        total_bytes += info.file_size
        matching[rel] = info

    if not matching:
        return 0, []

    if len(matching) > MAX_PACK_ENTRIES:
        raise AssertionError(f"aether_widgets/ exceeds {MAX_PACK_ENTRIES} entries limit ({len(matching)})")
    if total_bytes > MAX_PACK_TOTAL_BYTES:
        raise AssertionError(f"aether_widgets/ exceeds 120 MB limit ({total_bytes} bytes)")

    errors: list[str] = []
    warnings: list[str] = []

    sub_presets = [k for k in sorted(matching) if k.lower().endswith("/preset.json")]
    consumed_prefixes = [sp.rsplit("/", 1)[0] + "/" for sp in sub_presets]

    for sp in sub_presets:
        sp_prefix = sp.rsplit("/", 1)[0] + "/"
        scoped = {k[len(sp_prefix):] for k in matching if k.startswith(sp_prefix)}
        res = validate_preset_bytes(
            mtz_zip.read(matching[sp]),
            label=f"aether_widgets/{sp}",
            available_files=scoped,
        )
        errors.extend(res.errors)
        warnings.extend(res.warnings)

    for rel, info in sorted(matching.items()):
        if any(rel.startswith(pref) for pref in consumed_prefixes):
            continue
        ext = PurePosixPath(rel).suffix.lower()
        if ext == ".json":
            res = validate_preset_bytes(
                mtz_zip.read(info),
                label=f"aether_widgets/{rel}",
                available_files=None,
            )
            errors.extend(res.errors)
            warnings.extend(res.warnings)
        elif ext in ARCHIVE_EXTS:
            raw = mtz_zip.read(info)
            if ext == ".aether" and raw.lstrip()[:1] == b"{":
                res = validate_preset_bytes(raw, label=f"aether_widgets/{rel}", available_files=None)
                errors.extend(res.errors)
                warnings.extend(res.warnings)
            else:
                _, errs, warns = validate_archive_bytes(raw, label=f"aether_widgets/{rel}")
                errors.extend(errs)
                warnings.extend(warns)

    if errors:
        joined = "\n  - ".join(errors)
        raise AssertionError(f"Invalid Aether widgets inside MTZ:\n  - {joined}")

    return len(top_children), warnings


def verify_target(target: Path) -> int:
    if not target.exists():
        print(f"ERROR: Not found: {target}", file=sys.stderr)
        return 1

    if target.is_dir():
        items = collect_and_pack_widgets(target)
        if not items:
            print(f"Verify OK: {target} (0 widgets)")
            return 0
        warn_count = 0
        for item in items:
            print(f"  OK: {item.arcname} ({', '.join(item.widget_names)}) [{len(item.data):,} bytes]")
            for w in item.warnings:
                warn_count += 1
                print(f"    WARN: {w}")
        print(f"Verify OK: {len(items)} widget item(s) | {warn_count} warning(s)")
        return 0

    ext = target.suffix.lower()
    if ext == ".mtz":
        with zipfile.ZipFile(target, "r") as zf:
            count, warns = verify_bundled_widgets_in_mtz(zf)
        for w in warns:
            print(f"  WARN: {w}")
        print(f"Verify OK: {target.name} | aether_widgets/: {count} item(s) | {len(warns)} warning(s)")
        return 0

    raw = target.read_bytes()
    if ext == ".json" or (ext == ".aether" and raw.lstrip()[:1] == b"{"):
        res = validate_preset_bytes(raw, label=target.name, available_files=None)
        for w in res.warnings:
            print(f"  WARN: {w}")
        if not res.ok:
            for e in res.errors:
                print(f"  ERROR: {e}", file=sys.stderr)
            return 1
        print(f"Verify OK: {target.name} ({res.widget_name}) | {len(res.warnings)} warning(s)")
        return 0

    if ext in ARCHIVE_EXTS:
        wn, errs, warns = validate_archive_bytes(raw, label=target.name)
        for w in warns:
            print(f"  WARN: {w}")
        if errs:
            for e in errs:
                print(f"  ERROR: {e}", file=sys.stderr)
            return 1
        print(f"Verify OK: {target.name} ({', '.join(wn)}) | {len(warns)} warning(s)")
        return 0

    print(f"ERROR: Unsupported file type: {target.name}", file=sys.stderr)
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Validate & package Aether Schema v2 widgets for MTZ-Engine."
    )
    parser.add_argument("widgets_dir", nargs="?", help="Directory containing widget folders or .aether/.zip/.json files")
    parser.add_argument("--out", help="Optional output standalone widget pack .zip path")
    parser.add_argument("--verify", help="Verify an existing widget folder, .json, .aether, .zip, or .mtz")
    args = parser.parse_args()

    if args.verify:
        try:
            return verify_target(Path(args.verify))
        except (AssertionError, ValueError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1

    if not args.widgets_dir:
        parser.error("Provide a widgets directory (e.g. themes/sample-mono-white/widgets) or --verify <path>")

    widgets_dir = Path(args.widgets_dir)
    if not widgets_dir.is_dir():
        print(f"ERROR: Widgets directory not found: {widgets_dir}", file=sys.stderr)
        return 1

    try:
        items = collect_and_pack_widgets(widgets_dir)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    warn_total = 0
    for item in items:
        print(f"  OK: {item.arcname} ({', '.join(item.widget_names)}) [{len(item.data):,} bytes]")
        for w in item.warnings:
            warn_total += 1
            print(f"    WARN: {w}")

    if args.out:
        out_path = write_standalone_widget_pack(items, Path(args.out))
        print(f"OK: Exported standalone widget pack {out_path} ({len(items)} item(s), {warn_total} warning(s))")
    else:
        print(f"OK: Validated {len(items)} widget item(s) ({warn_total} warning(s))")
    return 0


if __name__ == "__main__":
    sys.exit(main())

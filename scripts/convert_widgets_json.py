#!/usr/bin/env python3
"""Convert Material You widget definitions (widgets.json) to Aether Schema v2 presets.

Usage:
    python scripts/convert_widgets_json.py widgets.json --out themes/sample-mono-white/widgets --theme mono-light --clean
    python scripts/convert_widgets_json.py widgets.json --out themes/my-sage/widgets --theme sage
"""

from __future__ import annotations

import argparse
import json
import math
import shutil
import sys
from pathlib import Path
from typing import Any

BUILT_IN_THEMES: dict[str, dict[str, str]] = {
    "mono-light": {
        "container": "#F1F3F6",
        "primary": "#1B1E24",
        "accent": "#DCE1E8",
        "on": "#14171D",
    },
    "mono-dark": {
        "container": "#181B20",
        "primary": "#F2F4F8",
        "accent": "#2B303A",
        "on": "#ECEFF4",
    },
}

# Source bind name -> live Aether Schema v2 progressToken (0..1)
LIVE_PROGRESS_TOKENS: dict[str, str] = {
    "battery": "{{battery_pct}}",
    "ramPct": "{{ram_pct}}",
    "storage": "{{storage_pct}}",
    "yearPct": "{{year_pct}}",
    "brightPct": "{{brightness_pct}}",
    "volumePct": "{{volume_media_pct}}",
}

# Source rotate name -> live Aether angle token (0..360 deg)
LIVE_ANGLE_TOKENS: dict[str, str] = {
    "hourAngle": "{{hour_angle}}",
    "minuteAngle": "{{minute_angle}}",
}

# Crisp 24x24 Material-style vector SVG paths replacing single-letter placeholder badges
BADGE_VECTOR_ICONS: dict[str, str] = {
    "wifi": "M2.5 9.2 A14.5 14.5 0 0 1 21.5 9.2 M6 13 A9.5 9.5 0 0 1 18 13 M9.4 16.4 A4.5 4.5 0 0 1 14.6 16.4 M12 19.8 L12.01 19.8",
    "bluetooth": "M7 7 L17 17 L12 22 L12 2 L17 7 L7 17",
    "alarm": "M12 7 A7 7 0 1 0 12 21 A7 7 0 1 0 12 7 Z M12 10.5 L12 14 L14.5 15.5 M5.5 4.5 L8.5 2.5 M18.5 4.5 L15.5 2.5",
    "humidity": "M12 3 C12 3 6 10.2 6 14.5 A6 6 0 0 0 18 14.5 C18 10.2 12 3 12 3 Z",
    "rain": "M6.5 14 H17.5 A3.5 3.5 0 0 0 17 7 A5 5 0 0 0 7.2 6.5 A3.7 3.7 0 0 0 6.5 14 Z M8.5 17 L7.5 20 M12.5 17 L11.5 20 M16.5 17 L15.5 20",
    "uv": "M12 8 A4 4 0 1 0 12 16 A4 4 0 1 0 12 8 Z M12 2.5 L12 4.8 M12 19.2 L12 21.5 M2.5 12 L4.8 12 M19.2 12 L21.5 12 M5.3 5.3 L6.9 6.9 M17.1 17.1 L18.7 18.7 M18.7 5.3 L17.1 6.9 M6.9 17.1 L5.3 18.7",
    "sunrise": "M3 18 H21 M7 18 A5 5 0 0 1 17 18 M12 10 L12 3 M8.5 6.5 L12 3 L15.5 6.5",
    "sunset": "M3 18 H21 M7 18 A5 5 0 0 1 17 18 M12 3 L12 10 M8.5 6.5 L12 10 L15.5 6.5",
    "aqi": "M3 9 H15 A2.5 2.5 0 1 0 13 4.8 M3 14 H19 A2.5 2.5 0 1 1 17 18.2 M3 19 H11",
    "feels": "M10 13.8 V5 A2 2 0 0 1 14 5 V13.8 A4 4 0 1 1 10 13.8 Z M12 9 V16.5",
}


# Exact phrase replacements first (avoid double units like "%%" or "°C°")
EXACT_TEXT_MAP: dict[str, str] = {
    "{storage}%": "{{storage_used}}",
    "{temp}°": "{{weather_temp}}",
    "{daysToNY} days": "{{days_left_year}} days",
    "{hour}:{minute}": "{{time:HH:mm}}",
    "{weekday}, {month} {date}": "{{date:EEE}}, {{date:MMM d}}",
}

# Individual placeholder replacements (only genuine live Aether tokens)
# Note: Use {{date:EEEE}}/{{date:MMMM}} instead of {{day_of_week}}/{{month_full}}
# because Aether's TokenResolver.kt uppercases the shorthand tokens.
LIVE_TEXT_TOKENS: dict[str, str] = {
    "{hour}": "{{time:HH}}",
    "{minute}": "{{time:mm}}",
    "{date}": "{{day_num}}",
    "{weekday}": "{{date:EEEE}}",
    "{month}": "{{date:MMMM}}",
    "{year}": "{{year}}",
    "{yyyy}": "{{year}}",
    "{daysToNY}": "{{days_left_year}}",
    "{battery}": "{{battery}}",
    "{ram}": "{{ram_used_gb}}",
    "{bright}": "{{brightness}}",
    "{volume}": "{{volume_media}}",
    "{condition}": "{{weather_cond}}",
    "{city}": "{{weather_city}}",
    "{humidity}": "{{weather_humidity}}",
    "{feels}": "{{weather_feels}}",
    "{wind}": "{{weather_wind}}",
    "{track}": "{{media_title}}",
    "{artist}": "{{media_artist}}",
    "{alarm}": "{{next_alarm_time}}",
    "{wifi}": "{{network_type}}",
    "{nextmeet}": "{{cal_title}}",
    "{nextmeetSub}": "{{cal_countdown}}",
    "{events0}": "{{cal_title}}",
    "{events1}": "{{cal_time}}",
    "{events2}": "{{cal_location}}",
}

# Static sample defaults for bindings without native Aether tokens
SAMPLE_PCT_DEFAULTS: dict[str, int] = {
    "battery": 76,
    "storage": 58,
    "stepsPct": 78,
}

# Widget-specific label overrides when a live token already carries its own unit
UNIT_LABEL_OVERRIDES: dict[tuple[str, str], str] = {
    ("wind", "km/h"): "Wind",
    ("wifi", "Mbps"): "Network",
    ("ram", "of 8 GB"): "of {{ram_total_gb}}",
    ("steps", "{steps}"): "6,240",
    ("steps", "of {goal}"): "of 8,000",
    ("phone_hub", "RAM GB"): "RAM used",
    ("phone_hub", "76%"): "{{battery}}%",
    ("phone_hub", "5.2"): "{{ram_used}}",
    ("phone_hub", "58%"): "{{storage_used}}",
    ("phone_hub", "48 Mbps"): "{{wifi_state}}",
    ("phone_hub", "5:30"): "{{next_alarm_time}}",
    ("today", "76%"): "{{battery}}%",
    ("today", "29°"): "{{weather_temp}}",
}


def to_argb(hex_color: str) -> str:
    c = hex_color.strip().lstrip("#")
    if len(c) == 6:
        return f"#FF{c.upper()}"
    if len(c) == 8:
        return f"#{c.upper()}"
    return "#FF1B1E24"


def resolve_color(name_or_hex: str, palette: dict[str, str]) -> str:
    if name_or_hex in palette:
        return to_argb(palette[name_or_hex])
    if name_or_hex.startswith("#"):
        return to_argb(name_or_hex)
    return to_argb(palette["on"])


def map_font_weight(weight: Any) -> str:
    try:
        w = int(weight)
    except (TypeError, ValueError):
        return "normal"
    if w >= 800:
        return "black"
    if w >= 700:
        return "bold"
    if w >= 600:
        return "semibold"
    if w >= 500:
        return "medium"
    if w <= 250:
        return "light"
    return "normal"


def translate_text(widget_id: str, raw: str, sample: dict[str, Any]) -> str:
    if (widget_id, raw) in UNIT_LABEL_OVERRIDES:
        return UNIT_LABEL_OVERRIDES[(widget_id, raw)]
    text = raw
    for src, dst in EXACT_TEXT_MAP.items():
        text = text.replace(src, dst)
    for src, dst in LIVE_TEXT_TOKENS.items():
        text = text.replace(src, dst)
    # Fill remaining sample placeholders (e.g. {steps}, {todo0}, {quote}, etc.)
    for key, val in sample.items():
        ph = "{" + key + "}"
        if ph in text:
            text = text.replace(ph, str(val))
    return text


def get_pct(bind_name: str, sample: dict[str, Any]) -> float:
    val = sample.get(bind_name, SAMPLE_PCT_DEFAULTS.get(bind_name, 65))
    try:
        pct = float(val)
    except (TypeError, ValueError):
        pct = 65.0
    if pct > 1.0:
        pct = pct / 100.0
    return max(0.05, min(1.0, pct))


def convert_text_element(
    elem: dict[str, Any],
    widget_id: str,
    canvas_w: int,
    canvas_h: int,
    palette: dict[str, str],
    sample: dict[str, Any],
) -> dict[str, Any]:
    size = float(elem.get("size", 16))
    align_src = elem.get("align", "start")
    align = {"start": "left", "middle": "center", "end": "right"}.get(align_src, "left")

    box_h = max(int(math.ceil(size * 1.40)), 20)
    # SVG y is baseline; shift up so text visual center sits cleanly in box
    baseline_y = float(elem.get("y", size))
    center_y = baseline_y - size * 0.36
    box_y = int(round(center_y - box_h / 2.0))
    box_y = max(0, min(canvas_h - box_h, box_y))

    anchor_x = float(elem.get("x", 0))
    max_w = elem.get("maxWidth")

    if max_w is not None:
        box_w = int(round(float(max_w)))
    else:
        raw_txt = translate_text(widget_id, str(elem.get("text", "")), sample)
        est_len = max(len(raw_txt), 4)
        if align == "center":
            room = int(min(anchor_x, canvas_w - anchor_x) * 2) - 4
            box_w = max(40, min(max(int(round(est_len * size * 0.68)), 48), max(40, room)))
        elif align == "right":
            box_w = max(40, int(round(anchor_x - 12)))
        else:
            box_w = max(40, int(round(canvas_w - anchor_x - 12)))

    if align == "center":
        box_x = int(round(anchor_x - box_w / 2.0))
    elif align == "right":
        box_x = int(round(anchor_x - box_w))
    else:
        box_x = int(round(anchor_x))

    # Keep inside canvas horizontally
    if box_x < 0:
        box_w = max(20, box_w + box_x)
        box_x = 0
    if box_x + box_w > canvas_w:
        box_w = max(20, canvas_w - box_x)

    final_text = translate_text(widget_id, str(elem.get("text", "")), sample)
    return {
        "type": "text",
        "x": box_x,
        "y": box_y,
        "width": box_w,
        "height": box_h,
        "text": final_text,
        "fontSize": int(round(size)) if size.is_integer() else size,
        "fontWeight": map_font_weight(elem.get("weight", 500)),
        "color": resolve_color(str(elem.get("color", "on")), palette),
        "align": align,
        "verticalAlign": "center",
        "maxLines": 1,
    }


def build_calendar_layers(canvas_w: int, canvas_h: int, palette: dict[str, str]) -> list[dict[str, Any]]:
    """Replace unsupported SVG calendar grid with live Aether Month + Today + Next Event card."""
    primary = resolve_color("primary", palette)
    container = resolve_color("container", palette)
    accent = resolve_color("accent", palette)
    on = resolve_color("on", palette)
    return [
        {
            "type": "shape",
            "shape": "rect",
            "x": 16,
            "y": 16,
            "width": canvas_w - 32,
            "height": 96,
            "cornerRadius": 30,
            "fillColor": primary,
        },
        {
            "type": "text",
            "x": 40,
            "y": 36,
            "width": 230,
            "height": 56,
            "text": "{{date:MMMM}}",
            "fontSize": 36,
            "fontWeight": "bold",
            "color": container,
            "verticalAlign": "center",
            "maxLines": 1,
        },
        {
            "type": "text",
            "x": 274,
            "y": 44,
            "width": 86,
            "height": 42,
            "text": "{{year}}",
            "fontSize": 26,
            "fontWeight": "bold",
            "color": accent,
            "align": "right",
            "verticalAlign": "center",
            "maxLines": 1,
        },
        {
            "type": "shape",
            "shape": "rect",
            "x": 20,
            "y": 132,
            "width": canvas_w - 40,
            "height": 176,
            "cornerRadius": 30,
            "fillColor": accent,
        },
        {
            "type": "text",
            "x": 44,
            "y": 152,
            "width": 200,
            "height": 28,
            "text": "{{date:EEEE}}",
            "fontSize": 18,
            "fontWeight": "semibold",
            "color": primary,
            "verticalAlign": "center",
            "maxLines": 1,
        },
        {
            "type": "text",
            "x": 40,
            "y": 180,
            "width": 200,
            "height": 116,
            "text": "{{day_num}}",
            "fontSize": 80,
            "fontWeight": "bold",
            "color": on,
            "verticalAlign": "center",
            "maxLines": 1,
        },
        {
            "type": "shape",
            "shape": "rect",
            "x": 20,
            "y": 328,
            "width": canvas_w - 40,
            "height": 152,
            "cornerRadius": 30,
            "fillColor": primary,
        },
        {
            "type": "text",
            "x": 44,
            "y": 348,
            "width": 312,
            "height": 24,
            "text": "Next event",
            "fontSize": 14,
            "fontWeight": "semibold",
            "color": accent,
            "letterSpacing": 0.06,
            "uppercase": True,
            "maxLines": 1,
        },
        {
            "type": "text",
            "x": 44,
            "y": 378,
            "width": 312,
            "height": 42,
            "text": "{{cal_title}}",
            "fontSize": 26,
            "fontWeight": "bold",
            "color": container,
            "verticalAlign": "center",
            "maxLines": 1,
        },
        {
            "type": "text",
            "x": 44,
            "y": 424,
            "width": 312,
            "height": 30,
            "text": "{{cal_time}} · {{cal_countdown}}",
            "fontSize": 16,
            "fontWeight": "medium",
            "color": accent,
            "verticalAlign": "center",
            "maxLines": 1,
        },
    ]


def build_touch_zones(widget_id: str, w: int, h: int) -> list[dict[str, Any]]:
    if widget_id in ("clock_stack", "clock_analog", "alarm", "worldclock"):
        return [{"id": "open_clock", "x": 0, "y": 0, "width": w, "height": h, "action": {"type": "launch_app", "packageName": "com.android.deskclock"}}]
    if widget_id in ("date_pill", "month", "calendar", "events", "nextmeet", "today", "countdown"):
        return [{"id": "open_calendar", "x": 0, "y": 0, "width": w, "height": h, "action": {"type": "launch_app", "packageName": "com.google.android.calendar"}}]
    if widget_id == "music":
        return [
            {"id": "open_media", "x": 0, "y": 0, "width": w - 88, "height": h, "action": {"type": "open_media_app"}},
            {"id": "play_pause", "x": w - 88, "y": 0, "width": 88, "height": h, "action": {"type": "media_play_pause"}},
        ]
    if widget_id == "cassette":
        return [{"id": "play_pause", "x": 0, "y": 0, "width": w, "height": h, "action": {"type": "media_play_pause"}}]
    if widget_id == "search":
        return [{"id": "open_search", "x": 0, "y": 0, "width": w, "height": h, "action": {"type": "launch_app", "packageName": "com.google.android.googlequicksearchbox"}}]
    if widget_id in ("phone_hub", "battery", "storage", "ram", "cpu", "wifi", "bluetooth", "data", "bright"):
        return [{"id": "open_settings", "x": 0, "y": 0, "width": w, "height": h, "action": {"type": "launch_app", "packageName": "com.android.settings"}}]
    if widget_id == "volume":
        return [
            {"id": "vol_down", "x": 0, "y": 0, "width": w // 2, "height": h, "action": {"type": "volume_down"}},
            {"id": "vol_up", "x": w // 2, "y": 0, "width": w - w // 2, "height": h, "action": {"type": "volume_up"}},
        ]
    return [{"id": "refresh", "x": 0, "y": 0, "width": w, "height": h, "action": {"type": "refresh"}}]


def convert_widget(
    widget: dict[str, Any],
    palette: dict[str, str],
    sample: dict[str, Any],
    author: str,
) -> dict[str, Any]:
    wid = str(widget["id"])
    name = str(widget["name"])
    w = int(widget["cols"]) * 100
    h = int(widget["rows"]) * 100
    shape = str(widget.get("shape", "rounded"))

    if shape in ("circle", "pill"):
        corner_r = min(w, h) // 2
    elif min(w, h) >= 300:
        corner_r = 32
    elif min(w, h) >= 180:
        corner_r = 28
    else:
        corner_r = 24

    bg = resolve_color(str(widget.get("background", "container")), palette)
    elems = widget.get("elements", [])
    layers: list[dict[str, Any]] = []

    if wid == "calendar":
        layers = build_calendar_layers(w, h, palette)
    else:
        i = 0
        while i < len(elems):
            e = elems[i]
            et = e["type"]

            # Replace single-letter placeholder badges in the 10 pill widgets with real 24x24 vector icons
            if (
                wid in BADGE_VECTOR_ICONS
                and et == "text"
                and len(str(e.get("text", "")).strip()) == 1
                and str(e.get("text", "")).isalpha()
            ):
                icon_col = resolve_color(str(e.get("color", "container")), palette)
                layers.append({
                    "type": "path",
                    "name": f"{wid} icon",
                    "x": 32,
                    "y": 32,
                    "width": 36,
                    "height": 36,
                    "viewportWidth": 24,
                    "viewportHeight": 24,
                    "pathData": BADGE_VECTOR_ICONS[wid],
                    "fillColor": "#00000000",
                    "strokeColor": icon_col,
                    "strokeWidth": 3.0,
                    "strokeCap": "round",
                })
                i += 1
                continue

            # Replace unicode icon glyphs (often tofu boxes on Android/Windows fonts) with crisp vector SVG paths
            if et == "text" and (
                (wid == "search" and e.get("text") == "\u2315")
                or (wid == "worldclock" and e.get("text") == "\u25f7")
                or (wid == "delivery" and e.get("text") == "\u2193")
                or (wid == "nextmeet" and e.get("text") == "\u203a")
            ):
                icon_col = resolve_color(str(e.get("color", "container")), palette)
                path_map = {
                    "search": "M346 37 A11 11 0 1 0 346 59 A11 11 0 1 0 346 37 Z M354 56 L364 66",
                    "worldclock": "M350 36 A14 14 0 1 0 350 64 A14 14 0 1 0 350 36 Z M350 42 L350 50 L356 54",
                    "delivery": "M350 37 L350 61 M341 53 L350 62 L359 53",
                    "nextmeet": "M345 40 L356 50 L345 60",
                }
                layers.append({
                    "type": "path",
                    "x": 0,
                    "y": 0,
                    "width": w,
                    "height": h,
                    "viewportWidth": w,
                    "viewportHeight": h,
                    "pathData": path_map[wid],
                    "fillColor": "#00000000",
                    "strokeColor": icon_col,
                    "strokeWidth": 4.0,
                    "strokeCap": "round",
                })
                i += 1
                continue

            # Polish sizing on live-token elements & tight cards to prevent clipping/overlap
            if wid == "wind" and et == "text" and e.get("text") == "{wind}":
                e = {**e, "size": 21, "maxWidth": 90}
            elif wid == "weather" and et == "text" and e.get("text") == "{temp}°":
                e = {**e, "size": 46, "maxWidth": 156, "y": 112}
            elif wid == "weather" and et == "circle":
                e = {**e, "r": 26, "x": 148, "y": 48}
            elif wid == "today" and et == "text" and e.get("text") == "29°":
                e = {**e, "size": 24, "maxWidth": 72}
            elif wid == "todo" and et == "text" and e.get("text") in ("{todo0}", "{todo1}", "{todo2}"):
                e = {**e, "size": 15, "maxWidth": 142}
            elif wid == "year" and et == "text" and e.get("text") == "Year progress":
                e = {**e, "size": 14, "maxWidth": 108}
            elif wid == "ram" and et == "text" and e.get("text") == "{ram}":
                e = {**e, "size": 28, "maxWidth": 128}
            elif wid == "work_desk" and et == "text" and e.get("text") in ("Follow up client", "Post reel", "Send sample comp"):
                e = {**e, "size": 14, "maxWidth": 156}

            # Merge track rect + overlapping bound rect into one native Aether bar
            if (
                et == "rect"
                and "bind" not in e
                and i + 1 < len(elems)
                and elems[i + 1]["type"] == "rect"
                and "bind" in elems[i + 1]
                and elems[i + 1]["x"] == e["x"]
                and elems[i + 1]["y"] == e["y"]
                and elems[i + 1]["w"] == e["w"]
                and elems[i + 1]["h"] == e["h"]
            ):
                fg = elems[i + 1]
                bind = str(fg["bind"])
                if bind in LIVE_PROGRESS_TOKENS:
                    layers.append({
                        "type": "shape",
                        "shape": "bar",
                        "x": e["x"],
                        "y": e["y"],
                        "width": e["w"],
                        "height": e["h"],
                        "cornerRadius": e.get("radius", e["h"] // 2),
                        "fillColor": resolve_color(fg["color"], palette),
                        "trackColor": resolve_color(e["color"], palette),
                        "progressToken": LIVE_PROGRESS_TOKENS[bind],
                    })
                else:
                    pct = get_pct(bind, sample)
                    layers.append({
                        "type": "shape",
                        "shape": "rect",
                        "x": e["x"],
                        "y": e["y"],
                        "width": e["w"],
                        "height": e["h"],
                        "cornerRadius": e.get("radius", e["h"] // 2),
                        "fillColor": resolve_color(e["color"], palette),
                    })
                    layers.append({
                        "type": "shape",
                        "shape": "rect",
                        "x": fg["x"],
                        "y": fg["y"],
                        "width": max(fg["h"], int(round(fg["w"] * pct))),
                        "height": fg["h"],
                        "cornerRadius": fg.get("radius", fg["h"] // 2),
                        "fillColor": resolve_color(fg["color"], palette),
                    })
                i += 2
                continue

            if et == "rect":
                layers.append({
                    "type": "shape",
                    "shape": "rect",
                    "x": e["x"],
                    "y": e["y"],
                    "width": e["w"],
                    "height": e["h"],
                    "cornerRadius": e.get("radius", 0),
                    "fillColor": resolve_color(e["color"], palette),
                })
            elif et == "circle":
                r = e["r"]
                layers.append({
                    "type": "shape",
                    "shape": "circle",
                    "x": e["x"] - r,
                    "y": e["y"] - r,
                    "width": r * 2,
                    "height": r * 2,
                    "fillColor": resolve_color(e["color"], palette),
                })
                # Add live album art overlay inside music widget's left disc
                if wid == "music" and e["x"] < 100:
                    layers.append({
                        "type": "image",
                        "x": e["x"] - r,
                        "y": e["y"] - r,
                        "width": r * 2,
                        "height": r * 2,
                        "src": "{{media_art}}",
                        "scaleType": "crop",
                        "cornerRadius": r,
                    })
            elif et == "ring":
                r = e["r"]
                bind = str(e.get("bind", ""))
                arc: dict[str, Any] = {
                    "type": "shape",
                    "shape": "arc",
                    "x": e["x"] - r,
                    "y": e["y"] - r,
                    "width": r * 2,
                    "height": r * 2,
                    "strokeColor": resolve_color(e["color"], palette),
                    "trackColor": resolve_color(e.get("track", "accent"), palette),
                    "strokeWidth": e.get("width", 10),
                    "strokeCap": "round",
                    "startAngle": -90,
                }
                if bind in LIVE_PROGRESS_TOKENS:
                    arc["progressToken"] = LIVE_PROGRESS_TOKENS[bind]
                    arc["sweepAngle"] = 360
                else:
                    pct = get_pct(bind, sample)
                    # Draw track ring underneath so static sweep displays cleanly
                    layers.append({
                        "type": "shape",
                        "shape": "arc",
                        "x": e["x"] - r,
                        "y": e["y"] - r,
                        "width": r * 2,
                        "height": r * 2,
                        "strokeColor": resolve_color(e.get("track", "accent"), palette),
                        "strokeWidth": e.get("width", 10),
                        "strokeCap": "round",
                        "startAngle": -90,
                        "sweepAngle": 360,
                    })
                    arc["sweepAngle"] = int(round(360 * pct))
                    arc.pop("trackColor", None)
                layers.append(arc)
            elif et == "line":
                x1, y1, x2, y2 = float(e["x1"]), float(e["y1"]), float(e["x2"]), float(e["y2"])
                lw = float(e.get("width", 8))
                rot_name = e.get("rotate")
                if rot_name in LIVE_ANGLE_TOKENS and abs(x1 - x2) < 1e-3:
                    # Wrap clock hand pill in a full-canvas group so rotation pivots at exact center (x1, y1)
                    hand_top = min(y1, y2)
                    hand_h = abs(y1 - y2) + lw / 2.0
                    layers.append({
                        "type": "group",
                        "name": f"Hand {rot_name}",
                        "x": 0,
                        "y": 0,
                        "width": w,
                        "height": h,
                        "pivotX": x1 / w,
                        "pivotY": y1 / h,
                        "rotation": LIVE_ANGLE_TOKENS[rot_name],
                        "children": [
                            {
                                "type": "shape",
                                "shape": "pill",
                                "x": round(x1 - lw / 2.0, 1),
                                "y": round(hand_top, 1),
                                "width": lw,
                                "height": round(hand_h, 1),
                                "fillColor": resolve_color(e["color"], palette),
                            }
                        ],
                    })
                else:
                    layers.append({
                        "type": "shape",
                        "shape": "line",
                        "x": x1,
                        "y": y1,
                        "width": x2 - x1,
                        "height": y2 - y1,
                        "strokeColor": resolve_color(e["color"], palette),
                        "strokeWidth": lw,
                        "strokeCap": "round",
                    })
            elif et == "path":
                path_layer: dict[str, Any] = {
                    "type": "path",
                    "x": 0,
                    "y": 0,
                    "width": w,
                    "height": h,
                    "viewportWidth": w,
                    "viewportHeight": h,
                    "pathData": e["d"],
                }
                if "width" in e:
                    path_layer["fillColor"] = "#00000000"
                    path_layer["strokeColor"] = resolve_color(e["color"], palette)
                    path_layer["strokeWidth"] = e["width"]
                    path_layer["strokeCap"] = "round"
                else:
                    path_layer["fillColor"] = resolve_color(e["color"], palette)
                layers.append(path_layer)
            elif et == "text":
                layers.append(convert_text_element(e, wid, w, h, palette, sample))

            i += 1

    slug = wid.replace("_", "-")
    return {
        "schemaVersion": 2,
        "id": f"m3-{slug}",
        "name": name,
        "author": author,
        "canvas": {
            "width": w,
            "height": h,
            "cornerRadius": corner_r,
            "backgroundColor": bg,
        },
        "layers": layers,
        "touchZones": build_touch_zones(wid, w, h),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Convert widgets.json to Aether Schema v2 widget folders.")
    parser.add_argument("input_json", help="Path to source widgets.json")
    parser.add_argument("--out", required=True, help="Output widgets directory (e.g. themes/sample-mono-white/widgets)")
    parser.add_argument("--theme", default="mono-light", help="Palette name (mono-light, mono-dark, sage, ocean, plum)")
    parser.add_argument("--author", default="MTZ-Engine", help="Author field written into each preset.json")
    parser.add_argument("--clean", action="store_true", help="Remove existing subdirectories in --out before writing")
    args = parser.parse_args()

    src_path = Path(args.input_json)
    data = json.loads(src_path.read_text(encoding="utf-8"))
    palettes = {**BUILT_IN_THEMES, **data.get("themes", {})}
    if args.theme not in palettes:
        parser.error(f"Unknown theme '{args.theme}'. Available: {sorted(palettes)}")

    palette = palettes[args.theme]
    sample = data.get("sample", {})
    out_dir = Path(args.out)

    if args.clean and out_dir.is_dir():
        for child in out_dir.iterdir():
            if child.is_dir():
                shutil.rmtree(child)
            elif child.suffix.lower() in {".json", ".aether", ".zip"}:
                child.unlink()
    out_dir.mkdir(parents=True, exist_ok=True)

    widgets = data.get("widgets", [])
    for w in widgets:
        preset = convert_widget(w, palette, sample, args.author)
        slug = str(w["id"]).replace("_", "-")
        w_dir = out_dir / slug
        w_dir.mkdir(parents=True, exist_ok=True)
        (w_dir / "preset.json").write_text(
            json.dumps(preset, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    print(f"OK: Converted {len(widgets)} widgets ({args.theme}) -> {out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

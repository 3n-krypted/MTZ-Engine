# Aether Widgets Integration Guide (Schema v2)

Reference for **MTZ-Engine** agents (including **Antigravity Remote** / cloud sandboxes) to build, validate, and bundle **Aether** home screen widgets inside `.mtz` themes (`aether_widgets/`) — matching **Aether v1.0.13+**.

## Folder Convention

Place widgets inside any theme folder under `themes/<slug>/widgets/` (auto-detected by `scripts/pack_mtz.py`, or override with `"widgetsDir"` in `theme.json`):

```text
themes/<slug>/
  theme.json
  widgets/
    <widget-slug>/          # Auto-packed into aether_widgets/<widget-slug>.aether
      preset.json           # Required, Schema v2, UTF-8
      fonts/                # Optional .ttf / .otf (<= 12 MB each)
      assets/               # Optional .png / .jpg / .webp
    loose-widget.json       # Also accepted (validated & copied as-is)
    prebuilt.aether         # Also accepted (.aether / .zip bundle or pack)
```

Optional `theme.json` fields:
- `"widgetsDir": "widgets"` — Override widgets folder path (default: auto-detect `themes/<slug>/widgets/`).
- `"exportWidgetPack": true` — Also emit standalone `output/<THEME>_widgets.zip` next to `<THEME>.mtz` (can also pass `--export-widget-pack` CLI flag).

## CLI Commands

```bash
# Validate widgets folder (strict Schema v2 errors, heuristic warnings)
python scripts/pack_widgets.py themes/sample-mono-white/widgets

# Export a standalone widget pack (.zip)
python scripts/pack_widgets.py themes/sample-mono-white/widgets --out output/SAMPLE_MONO_WHITE_widgets.zip

# Build .mtz (auto-bundles aether_widgets/ if widgets/ exists) and verify both MTZ + widgets
python scripts/pack_mtz.py themes/sample-mono-white

# Build .mtz + standalone *_widgets.zip
python scripts/pack_mtz.py themes/sample-mono-white --export-widget-pack

# Verify an existing .mtz, .aether, .zip, .json, or widgets/ folder
python scripts/pack_widgets.py --verify output/SAMPLE_MONO_WHITE.mtz
```

## MTZ Pairing & Palette Rules

- Reuse the `.mtz` theme's exact neutral/ink/accent hexes, corner radius, stroke weight, and custom `.ttf`/`.otf` font (if present).
- Always keep `aether_widgets/` as the single canonical folder inside `.mtz` — never scatter widget files in MIUI/HyperOS system module folders.
- Keep one primary accent hue so Aether Studio's **Quick Style** recolors cleanly.
- If referencing any `assets/...` or `fonts/...` file, put the real file inside that widget folder so `pack_widgets.py` bundles it into `.aether` with exact case-sensitive relative forward-slash paths.

## Canvas Sizes & Archetypes

- `2×1`: `200×100` (`cornerRadius: 22`)
- `4×1`: `400×100` (`cornerRadius: 22`)
- `2×2`: `200×200` (`cornerRadius: 24`)
- `4×2`: `400×190` (`cornerRadius: 24–28`)
- `4×4`: `400×400` (`cornerRadius: 28–36`)
- Analog Dial: `400×400` (`cornerRadius: 200`, `backgroundColor: "#00000000"`)

## Strict Schema v2 Rules

- **Valid UTF-8 JSON:** Double quotes, no comments, no trailing commas, no `null` on numeric/boolean/enum fields.
- **Root required:** `schemaVersion: 2`, string `id`, string `name`, string `author`, `canvas`, `layers`, `touchZones`. Never output `globals`.
- **Colors:** Android `#AARRGGBB` (alpha first, e.g. `"#26FFFFFF"`, clear `"#00000000"`) or `#RRGGBB`. Never CSS `#RRGGBBAA`.
- **Layer `type`:** `"shape"`, `"text"`, `"path"`, `"image"`, `"group"` only.
- **`rotation`:** Always a string (`"45"`, `"{{hour_angle}}"`), never a raw number.
- **Required fields:** `path` needs `pathData`, `viewportWidth`, `viewportHeight`; `image` needs `src`.
- **Shapes:** `rect`, `pill`, `circle`, `triangle`, `right_triangle`, `hexagon`, `slice`, `arc`, `bar`, `line`. `arc` uses `strokeColor` + `strokeWidth` + `trackColor` + `progressToken`.
- **Text math:** `height >= fontSize * 1.38 * maxLines`. Write natural casing with `"uppercase": true` instead of hardcoded ALL CAPS.
- **Touch zones:** Unique string `id`, `x`, `y`, `width`, `height`, `action: { "type": "..." }`. Interactive buttons `>= 56×56`.
  - Actions: `launch_app` (`packageName`), `open_uri` (`uri`), `toggle_state` (`key`), `refresh`, `media_play_pause`, `media_next`, `media_prev`, `open_media_app`, `volume_up`, `volume_down`.
- **Studio editability:** Omit `locked` (or set `false`). Use full-canvas stroked `rect` (`x: 1, y: 1, width: W-2, height: H-2, fillColor: "#00000000"`) for card borders. Group related parts via `type: "group"` (`layoutMode`: `"free"|"row"|"column"`).
- **Visibility presets (`visibleWhen`):** `"$if(mi(state)=PLAYING, 1, 0)$"`, `"$if(bi(charging)=1, 1, 0)$"`.
- **Limits (matches Aether `WidgetRepository.kt`):**
  - Candidate JSON `<= 2 MB`, font `<= 12 MB`
  - Single `.aether` bundle: `<= 300` entries, `<= 40 MB` total, `<= 12 MB` per entry
  - Multi-widget pack / `aether_widgets/`: `<= 1200` entries, `<= 120 MB` total, `<= 40 MB` per entry

## Common Live Tokens (`{{...}}`)

- **Time/Date:** `time:HH:mm`, `time:h:mm`, `time:h:mm a`, `time:HH`, `time:mm`, `ampm`, `greeting`, `date:EEE, MMM d`, `date:d MMM`, `day_of_week`, `day_short`, `day_num`, `month_full`, `month_short`, `year`, `next_alarm_time`.
- **Battery:** `battery` (no `%` suffix), `battery_full` (has `%`), `battery_state`, `charging_symbol` (`⚡` or empty), `battery_pct` (`0–1`), `battery_angle` (`0–360`).
- **Progress (`0–1`):** `battery_pct`, `ram_pct`, `storage_pct`, `media_pct`, `volume_media_pct`, `brightness_pct`, `day_pct`, `month_pct`, `year_pct`.
- **Angles (`0–360°`):** `hour_angle`, `minute_angle`, `second_angle`, `battery_angle`.
- **Media:** `media_title`, `media_artist`, `media_state`, `media_play_icon`, `media_art` (`image.src` only).
- **Weather / System:** `weather_temp`, `weather_cond`, `weather_city`, `ram_used`, `storage_used`, `network_type`, `wifi_state`.

## Pre-Output 6-Point Audit

1. Valid JSON, no `globals`, `schemaVersion: 2`.
2. Root has string `id`, `name`, `author`; unique `touchZones[].id` and valid `action.type`.
3. Layer `type` in `{shape, text, path, image, group}`; string `rotation`; `pathData` / `src` present.
4. Colors use `#AARRGGBB` (alpha first) or `#RRGGBB`.
5. `text` height `>= fontSize * 1.38 * maxLines`; natural casing + `uppercase: true`; `locked` omitted/`false`.
6. Every referenced `assets/` or `fonts/` file exists with exact relative forward-slash path.

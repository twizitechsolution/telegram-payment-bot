---
name: PhoText Local
description: Swiss Editorial Galley Desk for local raster-image text separation, inpainting cleanup, and direct editing.
colors:
  cobalt: "#0052cc"
  cobalt-hover: "#0043a8"
  cobalt-tint: "#eff6ff"
  ink-navy: "#141b29"
  ink-navy-border: "#0b101b"
  ink-navy-surface: "#1e293b"
  ink-navy-control-border: "#334155"
  ink-navy-hover: "#283548"
  pasteboard: "#e9edf2"
  stage-chrome: "#dfe5ee"
  stage-chrome-border: "#d5dce6"
  proof-white: "#ffffff"
  surface-subtle: "#f8fafc"
  hairline: "#cbd5e1"
  hairline-soft: "#e2e8f0"
  border-hover: "#94a3b8"
  ink: "#111827"
  ink-muted: "#475569"
  green-bg: "#dcfce7"
  green-fg: "#166534"
  amber-bg: "#fef3c7"
  amber-fg: "#92400e"
  crimson-bg: "#fee2e2"
  crimson-fg: "#991b1b"
typography:
  headline:
    fontFamily: "Public Sans, -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif"
    fontSize: "16px"
    fontWeight: 700
    lineHeight: 1.2
    letterSpacing: "-0.02em"
  title:
    fontFamily: "Public Sans, -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif"
    fontSize: "14px"
    fontWeight: 600
    lineHeight: 1.45
    letterSpacing: "-0.015em"
  body:
    fontFamily: "Public Sans, -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif"
    fontSize: "14px"
    fontWeight: 400
    lineHeight: 1.45
    letterSpacing: "0em"
  control:
    fontFamily: "Public Sans, -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif"
    fontSize: "13px"
    fontWeight: 500
    lineHeight: 1.45
    letterSpacing: "0em"
  label:
    fontFamily: "Public Sans, -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif"
    fontSize: "12px"
    fontWeight: 500
    lineHeight: 1.45
    letterSpacing: "0em"
    fontFeature: "tnum"
  mono:
    fontFamily: "JetBrains Mono, ui-monospace, SFMono-Regular, Menlo, monospace"
    fontSize: "11px"
    fontWeight: 400
    lineHeight: 1.45
    letterSpacing: "0em"
    fontFeature: "tnum"
rounded:
  none: "0px"
  xs: "2px"
  chip: "3px"
  sm: "4px"
spacing:
  xxs: "2px"
  xs: "4px"
  sm: "6px"
  md: "8px"
  lg: "12px"
  xl: "16px"
  stage: "24px"
components:
  button-primary:
    backgroundColor: "{colors.cobalt}"
    textColor: "{colors.proof-white}"
    typography: "{typography.control}"
    rounded: "{rounded.sm}"
    padding: "0 12px"
    height: "32px"
  button-primary-hover:
    backgroundColor: "{colors.cobalt-hover}"
  button-dark:
    backgroundColor: "{colors.ink-navy-surface}"
    textColor: "{colors.surface-subtle}"
    typography: "{typography.control}"
    rounded: "{rounded.sm}"
    padding: "0 12px"
    height: "32px"
  button-dark-hover:
    backgroundColor: "{colors.ink-navy-hover}"
  button-light:
    backgroundColor: "{colors.proof-white}"
    textColor: "{colors.ink}"
    typography: "{typography.control}"
    rounded: "{rounded.sm}"
    padding: "0 12px"
    height: "32px"
  button-light-active:
    backgroundColor: "{colors.cobalt-tint}"
    textColor: "{colors.cobalt}"
  icon-button:
    backgroundColor: "{colors.proof-white}"
    textColor: "{colors.ink}"
    typography: "{typography.label}"
    rounded: "{rounded.sm}"
    padding: "0 8px"
    height: "30px"
  status-pill-ready:
    backgroundColor: "{colors.green-bg}"
    textColor: "{colors.green-fg}"
    typography: "{typography.label}"
    rounded: "{rounded.sm}"
    padding: "3px 10px"
  status-pill-busy:
    backgroundColor: "{colors.amber-bg}"
    textColor: "{colors.amber-fg}"
    typography: "{typography.label}"
    rounded: "{rounded.sm}"
    padding: "3px 10px"
  status-pill-error:
    backgroundColor: "{colors.crimson-bg}"
    textColor: "{colors.crimson-fg}"
    typography: "{typography.label}"
    rounded: "{rounded.sm}"
    padding: "3px 10px"
  input-text:
    backgroundColor: "{colors.proof-white}"
    textColor: "{colors.ink}"
    typography: "{typography.control}"
    rounded: "{rounded.sm}"
    padding: "7px 9px"
  swatch-button:
    backgroundColor: "{colors.surface-subtle}"
    textColor: "{colors.ink}"
    typography: "{typography.mono}"
    rounded: "{rounded.sm}"
    padding: "7px 9px"
  swatch-button-active:
    backgroundColor: "{colors.cobalt-tint}"
  cleanup-card:
    backgroundColor: "{colors.surface-subtle}"
    textColor: "{colors.ink}"
    typography: "{typography.label}"
    rounded: "{rounded.sm}"
    padding: "7px"
  cleanup-card-selected:
    backgroundColor: "{colors.cobalt-tint}"
  region-row:
    backgroundColor: "{colors.proof-white}"
    textColor: "{colors.ink}"
    typography: "{typography.label}"
    padding: "8px 10px"
  region-row-active:
    backgroundColor: "{colors.cobalt-tint}"
    textColor: "{colors.cobalt}"
---

# Design System: PhoText Local

## Overview

**Creative North Star: "The Swiss Editorial Galley Desk"**

PhoText Local operates as a pre-press inspection desk rather than a darkroom SaaS editor. Built around the Swiss Editorial Galley Desk direction (seed `2d516e1f0d78b62b`), the interface anchors the top edge with an ink-navy press bar, suspends the active raster specimen on a neutral coated-stone pasteboard, and reserves a high-contrast white proof rail on the right for color separation, cleanup verification, and live typesetting.

Every untouched word on the specimen stays optically faithful to the original pixels until selected. Density is disciplined and utilitarian: structural regions divide cleanly with `1px` hairlines, measurements align in monospaced tabular numerals, and color carries strict operational meaning rather than decorative weight. The design rejects gradient fills, frosted glass overlays, dark-mode neon glows, and unprompted bounding boxes cluttering the artwork.

**Key Characteristics:**
- Daylight editorial contrast pairing an ink-navy topbar (`#141b29`), coated-stone pasteboard (`#e9edf2`), and white proof inspector (`#ffffff`).
- Single-accent discipline reserving Signal Cobalt (`#0052cc`) strictly for primary export, active controls, and selected canvas geometry.
- Invisible-until-touched OCR overlays that leave untouched image pixels completely unobstructed at rest.
- Hairline-structured `0px` architectural panels housing `4px`-radius technical controls and tabular JetBrains Mono telemetry.

## Colors

A disciplined daylight pre-press palette pairing high-contrast neutral inks and cool paper planes with a single saturated blue accent and compact semantic status pills.

### Primary
- **Signal Cobalt** (`#0052cc`): Primary `Export` button fill, active toggle borders and text, active swatch and cleanup card outlines, selected Fabric.js textbox bounds and circular handles, coordinate badge background, text selection, caret, and `:focus-visible` ring.
- **Cobalt Hover** (`#0043a8`): Hover fill state for the primary `Export` button.
- **Cobalt Tint** (`#eff6ff`): Active wash behind selected light stage tools, active ink swatch button, chosen background-cleanup candidate card, active formatting icon buttons, and the selected region row.

### Neutral
- **Ink Navy** (`#141b29`): Topbar background framing the global workspace header.
- **Ink Navy Border** (`#0b101b`): `1px` bottom structural hairline grounding the topbar.
- **Ink Navy Surface** (`#1e293b`): Secondary dark toolbar button surface, active workflow breadcrumb chip, and dark select dropdown option surface.
- **Ink Navy Control Border** (`#334155`): `1px` border on topbar dark controls and active workflow step pill, and text color for unedited region badges.
- **Ink Navy Hover** (`#283548`): Hover fill for dark topbar buttons.
- **Coated Stone Pasteboard** (`#e9edf2`): Full-bleed canvas stage background framing the floating proof plate.
- **Stage Chrome** (`#dfe5ee`): Tonal neutral surface for the stage sub-toolbar and stage telemetry footer.
- **Stage Chrome Border** (`#d5dce6`): `1px` top and bottom hairlines isolating the stage subbar and footer from the pasteboard.
- **Proof White** (`#ffffff`): Inspector rail canvas, proof plate mat, light button resting surface, text input surface, and coordinate badge ink.
- **Proof Subtle** (`#f8fafc`): Topbar off-white text, light button hover, resting swatch and cleanup card surface, region row hover, and BYO OCR configuration drawer.
- **Structural Hairline** (`#cbd5e1`): Primary `1px` divider separating the inspector rail from the pasteboard, proof plate border, light button/input/cleanup card stroke, and inactive topbar crumb text.
- **Soft Hairline** (`#e2e8f0`): Internal `1px` inspector section dividers, region row separators, swatch resting borders, cleanup thumbnail borders, and skeleton shimmer base.
- **Border Hover** (`#94a3b8`): Subtle slate shift on hovered light buttons, icon buttons, swatch buttons, and inactive breadcrumb separators.
- **Galley Ink** (`#111827`): Primary copy ink, inspector section titles, control labels, and default extracted textbox fallback color.
- **Slate Muted** (`#475569`): Stage footer telemetry, section metadata (`WCAG`, `4 local modes`, region count), region coordinates, and empty-inspector instructions.

### Semantic Status
- **Ready Emerald** (`#dcfce7` / `#166534`): Soft tint and high-contrast foreground text exclusively for the `Local Ready` and export confirmation status pills.
- **Processing Amber** (`#fef3c7` / `#92400e`): Warm alert tint and foreground text exclusively for busy OCR detection and Otsu/inpainting analysis pills.
- **Error Crimson** (`#fee2e2` / `#991b1b`): Alert tint and foreground text reserved for error status pills and the dismissible top error banner.

### Named Rules
**The Rare Cobalt Rule.** Signal Cobalt (`#0052cc`) is reserved exclusively for the primary Export CTA, active tool/selection states, and live canvas bounding geometry. Never spend it on passive headers, decorative icons, or resting chrome.

**The Invisible Until Touched Rule.** Untouched OCR text overlays remain completely transparent over the raster plate at rest so the specimen never looks like a wireframe. Guides appear only on pointer hover, explicit `Show Guides` toggle, or region activation.

## Typography

**Headline & Body Font:** Public Sans (with `-apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif` fallback; self-hosted WOFF2 weights `400`–`700`)
**Label/Mono Font:** JetBrains Mono (with `ui-monospace, SFMono-Regular, Menlo, monospace` fallback; self-hosted WOFF2 weights `400`–`700`)

**Character:** Crisp neo-grotesque clarity from Public Sans balances high-density utility controls without marketing display clutter, while JetBrains Mono anchors coordinates, Otsu thresholds, contrast ratios, and zoom percentages with mechanical precision.

### Hierarchy
- **Headline** (`700`, `16px`, `1.2` line-height, `-0.02em` tracking): Application brand title (`PhoText Local`) inside the `52px` topbar.
- **Title** (`600`, `14px`, `1.45` line-height, `-0.015em` tracking): Inspector rail section headers (`Color Separation (Otsu)`, `Background Cleanup`, `Live Textbox`, `Detected Regions`), leading directly without eyebrow tags.
- **Body** (`400`, `14px`, `1.45` line-height): Base document rhythm and empty-inspector guidance (`13px` within `.empty-inspector`).
- **Control** (`500` buttons / `400` inputs, `13px`, `1.45` line-height): Toolbar buttons, text area, font family selector, and numeric size field.
- **Label** (`500`, `12px`, `1.45` line-height, `tabular-nums`): Workflow breadcrumbs, status pills, cleanup card names, icon buttons, BYO drawer copy, and detected region list rows.
- **Monospace Telemetry** (`400` UI / `600` canvas badge, `11px`, `1.45` line-height, `tabular-nums`): Stage footer metrics, section metadata (`WCAG`, counts), Otsu swatch hex labels, region `(x, y)` coordinates, zoom percentage readout, and active Fabric coordinate badge.

### Named Rules
**The Tabular Telemetry Rule.** Every numeric readout—coordinates, pixel dimensions, Otsu thresholds, WCAG contrast ratios, zoom percentages, and region counts—uses `font-variant-numeric: tabular-nums`, and technical coordinates/metrics use `JetBrains Mono` at `11px` so values never jitter as regions update.

## Layout

Desktop operates as a locked full-viewport (`100vh`, `min-height: 600px`) two-zone workstation anchored beneath a `52px` topbar (`0 16px` horizontal padding, `12px` item gap). The `.workspace-grid` splits into a fluid canvas column (`1fr`) and a fixed `372px` right inspector rail (`grid-template-columns: 1fr 372px`), collapsing to `1fr` when the inspector is hidden.

The left stage column stacks a `40px` sub-toolbar (`0 16px` padding), a scrollable centered pasteboard viewport (`24px` padding around the floating specimen plate), and a `32px` minimum-height telemetry footer (`5px 16px` padding). The right inspector rail stacks vertical `14px 16px` sections separated by `1px` soft hairlines, with `8px` gaps inside 2-column swatch/cleanup grids and `6px`–`8px` inline control spacing.

At `<= 1120px`, the inspector rail narrows to `312px`. At `<= 860px`, the shell releases `100vh` locking (`height: auto; min-height: 100vh`), `.workspace-grid` stacks into a single column (`minmax(0, 1fr)`) with the inspector moving below the stage behind a top `1px` hairline, and `.workflow-crumb` hides. At `<= 640px`, the topbar and subbar wrap cleanly, secondary `.hide-xs` labels collapse to compact icons, button heights tighten to `30px` (topbar) and `28px` (subbar), and stage viewport padding halves to `12px`.

## Elevation & Depth

Depth is predominantly flat and architectural, established through deliberate tonal stepping (`#141b29` header, `#dfe5ee` stage bars, `#e9edf2` pasteboard, `#ffffff` proof surfaces, `#f8fafc` interactive tiles) and `1px` solid hairlines rather than drop shadows.

### Shadow Vocabulary
- **Plate Float** (`box-shadow: 0 12px 28px rgba(15, 23, 42, 0.08)`): Ambient lift applied exclusively to `.proof-plate` so the raster artwork reads like a physical press sheet resting on the pasteboard.
- **Selection Inset** (`box-shadow: inset 0 0 0 1px #0052cc`): Crisp inner boundary reinforcement on `.cleanup-card.selected` so active selection gains a `2px` perceived edge without layout shift.

### Named Rules
**The Flat-By-Default Rule.** Chrome, toolbars, inspector sections, buttons, and list rows are strictly flat with `1px` structural borders; only the raster proof plate casts an ambient shadow.

## Shapes

PhoText Local pairs `0px` architectural framing on structural containers (`topbar`, `stage-subbar`, `stage-footer`, `proof-plate`, `inspector-rail`, `region-row`, Fabric coordinate pill) with crisp `4px` corner radii across every interactive control, button, text field, status pill, and cleanup card. Color swatch chips and `Edited` badges step down to `3px` micro-radii, while cleanup preview crops use `2px` corners. Active Fabric.js textboxes use `8px` circular corner handles (`#0052cc` fill, `#ffffff` stroke) to distinguish live movable typography from rigid chrome.

### Named Rules
**The Architectural Square-and-4px Rule.** Keep layout pans, toolbars, and plate edges strictly square (`0px`) and restrict interactive rounding to `4px` (`3px` chips, `2px` crop thumbnails), avoiding pill buttons or soft rounded cards.

## Components

Controls feel crisp, immediate, and tactile: hover and state changes resolve in `150ms` using exponential ease-out (`cubic-bezier(0.16, 1, 0.3, 1)` on toolbar buttons and workflow steps) or `150ms ease` on inspector tiles, while respecting `prefers-reduced-motion`.

### Buttons
- **Shape:** Tight technical rectangle (`4px` radius), `32px` height (`30px` for compact `.icon-btn`), `0 12px` horizontal padding (`0 8px` on `.icon-btn`).
- **Primary (`.btn-primary`):** Signal Cobalt (`#0052cc`) fill with `#ffffff` ink (`13px`, weight `500`), shifting to `#0043a8` on hover; disabled drops to `0.48` opacity.
- **Dark Toolbar (`.btn-dark`):** Ink Navy Surface (`#1e293b`) fill, `1px solid #334155` border, `#f8fafc` text, warming to `#283548` on hover.
- **Light Stage & Icon (`.btn-light`, `.icon-btn`):** Proof White (`#ffffff`) fill, `1px solid #cbd5e1` border, `#111827` text; hover shifts background to `#f8fafc` and border to `#94a3b8`; active state flips to Cobalt Tint (`#eff6ff`) with `#0052cc` border and ink.

### Chips & Status Pills
- **Style:** `4px` radius (`3px` for `.region-badge`), `3px 10px` padding (`1px 6px` on `.region-badge`), `12px` weight `500` with `tabular-nums`, borderless pastel tint with high-contrast foreground text.
- **States:** Ready (`#dcfce7` / `#166534`), Busy (`#fef3c7` / `#92400e`), Error (`#fee2e2` / `#991b1b`), Edited region badge (`#0052cc` / `#ffffff`, `10px`).

### Cards / Containers
- **Proof Plate (`.proof-plate`):** `0px` radius, `#ffffff` mat, `1px solid #cbd5e1` border, ambient `0 12px 28px rgba(15, 23, 42, 0.08)` shadow.
- **Background Cleanup Card (`.cleanup-card`):** `4px` radius, `#f8fafc` resting background, `1px solid #cbd5e1` border, `7px` padding, `5px` vertical gap holding a `36px`-high `2px`-radius preview crop and `12px` mode label + `Auto` meta; selected state uses `#eff6ff`, `#0052cc` border, and `inset 0 0 0 1px #0052cc`.

### Inputs / Fields
- **Style:** `1px solid #cbd5e1`, `4px` radius, `7px 9px` padding, `#ffffff` background, `13px` Public Sans, `#0052cc` text caret.
- **Focus:** Border shifts to `#0052cc` on focus; keyboard `:focus-visible` adds a `2px solid #0052cc` outline with `2px` offset globally.

### Navigation
- **Topbar & Workflow Breadcrumb:** `52px` `#141b29` header holding the `ScanText` mark (`18px`) + `PhoText Local` (`16px`/700) and slash-separated `Upload / Regions (N) / Cleanup (N) / Export` steps (`12px`, `#cbd5e1` inactive, `#1e293b` + `1px solid #334155` + `#ffffff` active; hidden below `860px`).

### Signature Components
- **Otsu Color Separation Swatches:** 2-column `8px`-gap grid of `4px`-radius monospace (`11px`) buttons on `#f8fafc` pairing `16×16px` (`3px`-radius) Ink and BG swatches (`border: 1px solid rgba(15, 23, 42, 0.2)`) plus optional `20×20px` candidate ink chips outlined `2px solid #0052cc` when selected.
- **Detected Regions Index:** Borderless vertical list of `8px 10px` rows separated by `1px solid #e2e8f0`, displaying zero-padded index + ellipsized text, optional cobalt `Edited` pill, and right-aligned `11px` monospace `(x, y)` coordinates.
- **Active Canvas Coordinate Badge:** Rendered directly above the active Fabric.js textbox as a `0px`-radius `18px`-tall `#0052cc` bar holding `11px` weight `600` JetBrains Mono white coordinates (`x:74 y:204 · 766×67`).

## Do's and Don'ts

### Do:
- **Do** keep untouched OCR regions visually invisible over the specimen image until hovered, revealed via `Show Guides`, or clicked.
- **Do** reserve Signal Cobalt (`#0052cc`) strictly for the primary `Export` button, active tool/mode selections, focus rings, and active Fabric.js bounds.
- **Do** format every coordinate, pixel size, contrast ratio, Otsu threshold, and zoom level with `JetBrains Mono` (`11px`) and `tabular-nums`.
- **Do** separate inspector sections, panels, and region rows using `1px` solid hairlines (`#cbd5e1` / `#e2e8f0`) instead of drop shadows or nested cards.
- **Do** honor `prefers-reduced-motion: reduce` across all button, step, and shimmer transitions.

### Don't:
- **Don't** add drop shadows to toolbar buttons, inspector cards, swatch tiles, or navigation containers; only `.proof-plate` carries an ambient shadow.
- **Don't** insert uppercase eyebrows or kicker labels above inspector section headings; let `.section-title` (`14px` semibold) stand directly.
- **Don't** apply decorative `backdrop-filter` blur, multi-color gradient text, or `4px` hard offset shadows anywhere in the workspace.
- **Don't** replace Lucide SVG icons (`12px`–`18px`) with raw Unicode emojis or glyph characters.
- **Don't** round structural bars or the proof plate beyond `0px`, or expand button/control corners past `4px`.

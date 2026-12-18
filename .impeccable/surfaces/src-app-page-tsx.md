---
version: 1
slug: "src-app-page-tsx"
primary_target: "src/app/page.tsx"
related_targets: []
---

# Surface Brief: PhoText Local Workspace

- **Route**: `src/app/page.tsx`
- **Mode**: Operate
- **Scope**: Single-workspace raster image text editor (upload, OCR detection, click-to-activate Otsu bounds/color split, 4-mode cleanup candidate strip, live Textbox editing, PNG/JPEG export).
- **Signature Interaction**: Clicking any invisible OCR overlay triggers local Otsu bounds tightening + foreground/background color extraction, populates the 4-mode cleanup candidate strip (`Solid Fill`, `Stroke Telea`, `Full Telea`, `Navier-Stokes`) in the right inspector, and reveals a live editable Fabric.js `Textbox` directly over the feathered cleaned patch.
- **Unresolved Decisions**: Exact local OCR package installation (`rapidocr-onnxruntime` vs `easyocr` vs `pytesseract` + OpenCV fallback) pending quick local compatibility check.

## Direction contract

THESIS: Every detected text region stays invisible over the untouched image until clicked, then edits like pre-press galley copy with transparent Otsu color separation and instant 4-mode local cleanup switching instead of opaque stickers or darkroom SaaS clutter.

OWN-WORLD: Deep ink-navy header (`#141b29`), coated stone pasteboard (`#e9edf2`), crisp white proof inspector (`#ffffff`) divided by `1px` structural hairlines (`#cbd5e1`), high-contrast ink black (`#111827`), signal cobalt (`#0052cc`) reserved strictly for primary actions and active bounding boxes, semantic amber/crimson badges solely for processing or error states, and tabular coordinate/contrast telemetry.

STORY: The user opens the app directly into a working sample plate, clicks a printed word on the image, verifies the extracted ink/substrate swatches and 4 cleanup patches side by side, swaps the text copy/font/color in place, or uploads any local image and exports a clean unwatermarked PNG or JPEG.

FIRST VIEWPORT: Top `52px` ink-navy bar holding `PhoText Local`, the operational path (`Upload / Regions / Cleanup / Export`), Upload Image, Re-run OCR, and primary `Export` button; full-height centered pasteboard canvas displaying the sample image with invisible OCR overlays; `372px` right inspector rail stacking Otsu Color Separation swatches with WCAG contrast, 2×2 Background Cleanup candidate strip with live crop previews, Live Textbox controls, and tabular Detected Regions index.

FORM: Swiss Editorial Galley Desk (candidate 3 of 7 ordered grounded directions); seed:2d516e1f0d78b62b.

FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance

# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack

Next.js (App Router) + React + Fabric.js frontend paired with a local Python 3.12 FastAPI CV/OCR backend (OpenCV local processing + local OCR, with an optional BYO API key hook for cloud OCR or AI fill).

## Users

People who need to edit, correct, or replace text directly inside raster images locally without uploading images to third-party servers or needing paid API keys.

## Product Purpose

Turn static text inside uploaded images into interactive, editable text layers that blend cleanly back into the original background and export as crisp PNG or JPEG files.

## Positioning

Instead of destructive brush erasing or flat opaque stickers, every detected text region remains invisible over the original image until clicked, then separates foreground ink from background using Otsu thresholding, tightens glyph bounds, cleans the underlying patch locally, and exposes live editable text with matched color and position.

## Operating Context

Single-workspace desktop and laptop web editor used locally on Windows/macOS/Linux against a localhost FastAPI service (`127.0.0.1`). Users drop or browse for an image, click directly on text regions to reveal and edit them, switch background-cleanup strategies when complex textures leave artifacts, adjust text appearance, and export a clean, unwatermarked image.

## Capabilities and Constraints

- **Confirmed core pipeline:** Image upload -> local OCR polygon/word detection -> transparent Fabric.js `Textbox` overlays -> click-to-activate Otsu bounds tightening and foreground/background color split -> local background inpainting (solid color fill, OpenCV Telea & Navier-Stokes full-box and dilated stroke-mask modes, and feathered edge blending) -> live text editing (content, font, size, color, alignment, rotation/position) -> PNG/JPEG export.
- **Offline-first constraint:** Default OCR and all inpainting run 100% locally with no API keys required.
- **Optional extension hook:** Provide an optional BYO API key hook (e.g., environment/session config) for cloud OCR or AI fill without coupling the default workflow to any external service.
- **Explicitly out of initial scope:** PDF import/export, translation, conversational Kontext re-rendering, Parse/Aliyun cloud storage, and watermarks.
- **Open decisions:** Exact local OCR engine package to install in Python (e.g., RapidOCR ONNX vs. EasyOCR vs. Tesseract) and local font detection behavior beyond browser defaults.

## Evidence on Hand

- Decoded PhoText reference schemas and client algorithms in `C:\Users\gurud\.gemini\antigravity\brain\ad7cc636-443f-4573-ab06-e2fe51964506\scratch\` (`y8uJdkRNup_record.json` OCR payload shape, `fmt_9156_clean.js`, `deobf_92468.js`, `fmt_9397.js`, and sample screenshots `cap2_step2_click_sample_image.png` / `cap3_step1.png`).
- No source code exists in `c:\Phototext` yet.

## Product Principles

- **Invisible until touched:** Keep untouched text regions completely faithful to the original pixels until the user clicks to edit them.
- **Local by default:** Every core action—OCR, color extraction, background restoration, and export—must succeed offline with zero API configuration.
- **Recoverable cleanup:** Expose selectable cleanup candidates (solid fill vs. stroke-masked vs. full-box inpainting) per text box so users can fix artifacts on textured backgrounds without starting over.
- **Clean output, no lock-in:** Export full-resolution PNG/JPEG composites with zero watermarks or overlays.

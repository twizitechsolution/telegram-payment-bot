"""Headless server-side PhoText pipeline: OCR + Date/Time/Amount replacement + Roboto rendering."""

from __future__ import annotations

import base64
from datetime import datetime
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from cv_pipeline import analyze_and_inpaint_region, decode_image_bytes, detect_text_regions
from smart_fields import build_smart_field_plan

ROBOTO_WOFF2_PATH = (
    Path(__file__).resolve().parent.parent
    / "frontend"
    / "public"
    / "fonts"
    / "roboto-latin.woff2"
)


def _decode_data_url_bgr(data_url: str) -> np.ndarray:
    b64 = data_url.split(",", 1)[-1]
    raw = base64.b64decode(b64)
    arr = np.frombuffer(raw, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("Failed to decode patch image")
    return img


def _feather_blend_patch(
    canvas_bgr: np.ndarray, patch_bgr: np.ndarray, patch_rect: dict[str, Any]
) -> None:
    """Blend feathered cleanup patch into canvas_bgr matching frontend featherPatch.ts."""
    px = int(patch_rect["x"])
    py = int(patch_rect["y"])
    pw = int(patch_rect["width"])
    ph = int(patch_rect["height"])
    il = float(patch_rect["innerLeft"])
    it = float(patch_rect["innerTop"])
    iw = float(patch_rect["innerWidth"])
    ih = float(patch_rect["innerHeight"])
    feather = max(1.0, float(patch_rect.get("featherPadding") or 1.0))

    if pw <= 0 or ph <= 0:
        return

    patch_resized = (
        cv2.resize(patch_bgr, (pw, ph), interpolation=cv2.INTER_LINEAR)
        if patch_bgr.shape[1] != pw or patch_bgr.shape[0] != ph
        else patch_bgr
    )

    xs = np.arange(pw, dtype=np.float32)
    ys = np.arange(ph, dtype=np.float32)
    dx = np.maximum(0.0, np.maximum(il - xs, xs - (il + iw - 1.0)))
    dy = np.maximum(0.0, np.maximum(it - ys, ys - (it + ih - 1.0)))
    ramp_x = np.clip(1.0 - dx / feather, 0.0, 1.0)[None, :]
    ramp_y = np.clip(1.0 - dy / feather, 0.0, 1.0)[:, None]
    alpha = (ramp_x * ramp_y)[..., None]

    y0 = max(0, py)
    y1 = min(canvas_bgr.shape[0], py + ph)
    x0 = max(0, px)
    x1 = min(canvas_bgr.shape[1], px + pw)
    if y1 <= y0 or x1 <= x0:
        return

    sy0, sy1 = y0 - py, y1 - py
    sx0, sx1 = x0 - px, x1 - px
    a = alpha[sy0:sy1, sx0:sx1]
    fg = patch_resized[sy0:sy1, sx0:sx1].astype(np.float32)
    bg = canvas_bgr[y0:y1, x0:x1].astype(np.float32)
    canvas_bgr[y0:y1, x0:x1] = np.clip(a * fg + (1.0 - a) * bg, 0, 255).astype(np.uint8)


def _load_roboto_font(size: int, weight: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    font_size = max(8, int(round(size)))
    if ROBOTO_WOFF2_PATH.exists():
        font = ImageFont.truetype(str(ROBOTO_WOFF2_PATH), font_size)
        if hasattr(font, "set_variation_by_axes"):
            try:
                font.set_variation_by_axes([max(100, min(900, int(weight)))])
            except Exception:
                pass
        return font
    fallback = Path("C:/Windows/Fonts/arialbd.ttf" if weight >= 600 else "C:/Windows/Fonts/arial.ttf")
    if fallback.exists():
        return ImageFont.truetype(str(fallback), font_size)
    return ImageFont.load_default()


def _calibrate_pillow_placement(
    orig_text: str,
    ink_bounds: dict[str, Any],
    initial_size: float,
    weight: int,
    cap_height: float | None,
    locked_size: float | None = None,
) -> tuple[ImageFont.FreeTypeFont | ImageFont.ImageFont, float, int, int]:
    """Calibrate variable Roboto size & origin cleanly against original inkBounds."""
    if locked_size is not None and locked_size >= 8.0:
        cur_size = float(locked_size)
        font = _load_roboto_font(int(round(cur_size)), weight)
    else:
        target_h = float(cap_height) if (cap_height and cap_height > 6) else float(ink_bounds["height"])
        ref_text = "H" if (cap_height and cap_height > 6) else (orig_text or "H")

        cur_size = max(8.0, float(initial_size))
        font = _load_roboto_font(int(round(cur_size)), weight)
        for _ in range(2):
            bbox = font.getbbox(ref_text)
            rendered_h = max(1, bbox[3] - bbox[1])
            cur_size = max(8.0, cur_size * (target_h / rendered_h))
            font = _load_roboto_font(int(round(cur_size)), weight)

    orig_bbox = font.getbbox(orig_text or " ")
    draw_x = int(round(float(ink_bounds["x"]) - orig_bbox[0]))
    draw_y = int(round(float(ink_bounds["y"]) - orig_bbox[1]))
    return font, round(cur_size, 1), draw_x, draw_y


def process_image_headless(
    raw_bytes: bytes,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Run full OCR -> Date/Time/Amount update -> clean inpaint + Roboto render headlessly."""
    current_dt = now or datetime.now()
    img_bgr = decode_image_bytes(raw_bytes)
    img_h, img_w = img_bgr.shape[:2]

    regions = detect_text_regions(img_bgr)
    plan = build_smart_field_plan(regions, now=current_dt)
    updates: dict[str, str] = plan["updates"]

    work_bgr = img_bgr.copy()
    region_by_id = {str(r["id"]): r for r in regions}

    # First blend clean patches into a working raster, then draw updated text overlays via Pillow
    draw_ops: list[dict[str, Any]] = []
    size_group_locks: dict[str, float] = {}

    for rid, next_text in updates.items():
        reg = region_by_id.get(rid)
        if not reg:
            continue
        analysis = analyze_and_inpaint_region(
            img_bgr,
            x=float(reg["x"]),
            y=float(reg["y"]),
            width=float(reg["width"]),
            height=float(reg["height"]),
            angle=float(reg.get("angle", 0.0)),
            text=str(reg["text"]),
        )
        mode = str(analysis["recommendedMode"])
        patch_bgr = _decode_data_url_bgr(analysis["candidates"][mode])
        _feather_blend_patch(work_bgr, patch_bgr, analysis["patchRect"])

        ink_bounds = analysis.get("inkBounds") or analysis["tightBounds"]
        weight = int(reg.get("inferredWeightNumeric") or analysis.get("inferredWeightNumeric") or 400)
        sg_id = reg.get("sizeGroupId")
        init_size = float(reg.get("inferredFontSize") or analysis.get("inferredFontSize") or 24.0)
        locked_sz = size_group_locks.get(str(sg_id)) if sg_id else None

        font, calibrated_sz, draw_x, draw_y = _calibrate_pillow_placement(
            orig_text=str(reg["text"]),
            ink_bounds=ink_bounds,
            initial_size=init_size,
            weight=weight,
            cap_height=reg.get("capHeight"),
            locked_size=locked_sz,
        )
        if sg_id and str(sg_id) not in size_group_locks:
            size_group_locks[str(sg_id)] = calibrated_sz

        # Clamp right overflow without clipping text off canvas
        new_bbox = font.getbbox(next_text)
        text_w = new_bbox[2] - new_bbox[0]
        if draw_x + text_w > img_w - 4:
            draw_x = max(4, img_w - 4 - text_w)

        fg_rgb = tuple(int(c) for c in analysis["fgColors"][0]["rgb"])
        draw_ops.append(
            {
                "text": next_text,
                "font": font,
                "x": draw_x,
                "y": draw_y,
                "rgb": fg_rgb,
            }
        )

    pil_rgb = Image.fromarray(cv2.cvtColor(work_bgr, cv2.COLOR_BGR2RGB))
    drawer = ImageDraw.Draw(pil_rgb)
    for op in draw_ops:
        drawer.text((op["x"], op["y"]), op["text"], fill=op["rgb"], font=op["font"])

    out_bgr = cv2.cvtColor(np.array(pil_rgb), cv2.COLOR_RGB2BGR)
    ok, png_buf = cv2.imencode(".png", out_bgr)
    if not ok:
        raise ValueError("Failed to encode completed output image as PNG")

    return {
        "pngBytes": png_buf.tobytes(),
        "width": img_w,
        "height": img_h,
        "regionCount": len(regions),
        "updatedCount": len(updates),
        "plan": plan,
    }

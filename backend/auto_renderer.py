"""Headless server-side PhoText pipeline: OCR + Date/Time/Amount replacement + Roboto rendering."""

from __future__ import annotations

import base64
from datetime import datetime, timedelta
from pathlib import Path
import random
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from cv_pipeline import analyze_and_inpaint_region, decode_image_bytes, detect_text_regions
from smart_fields import build_smart_field_plan, extract_credited_cents_from_plan

ROBOTO_WOFF2_PATH = (
    Path(__file__).resolve().parent.parent
    / "frontend"
    / "public"
    / "fonts"
    / "roboto-latin.woff2"
)
ROBOTO_EXT_WOFF2_PATH = (
    Path(__file__).resolve().parent.parent
    / "frontend"
    / "public"
    / "fonts"
    / "roboto-latin-ext.woff2"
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


def _load_font_chain(
    size: int, weight: int
) -> list[ImageFont.FreeTypeFont | ImageFont.ImageFont]:
    font_size = max(8, int(round(size)))
    chain: list[ImageFont.FreeTypeFont | ImageFont.ImageFont] = []
    for path in (ROBOTO_WOFF2_PATH, ROBOTO_EXT_WOFF2_PATH):
        if path.exists():
            f = ImageFont.truetype(str(path), font_size)
            if hasattr(f, "set_variation_by_axes"):
                try:
                    f.set_variation_by_axes([max(100, min(900, int(weight)))])
                except Exception:
                    pass
            chain.append(f)
    fallback = Path(
        "C:/Windows/Fonts/segoeuib.ttf"
        if weight >= 600
        else "C:/Windows/Fonts/segoeui.ttf"
    )
    if not fallback.exists():
        fallback = Path(
            "C:/Windows/Fonts/arialbd.ttf"
            if weight >= 600
            else "C:/Windows/Fonts/arial.ttf"
        )
    if fallback.exists():
        chain.append(ImageFont.truetype(str(fallback), font_size))
    if not chain:
        chain.append(ImageFont.load_default())
    return chain


def _font_has_char(font: ImageFont.FreeTypeFont | ImageFont.ImageFont, ch: str) -> bool:
    if ch.isspace():
        return True
    try:
        m_ch = np.array(font.getmask(ch))
        m_bad = np.array(font.getmask("\uffff"))
        return (not np.array_equal(m_ch, m_bad)) and m_ch.size > 0 and bool(np.any(m_ch > 0))
    except Exception:
        return True


def _split_font_runs(
    text: str, chain: list[ImageFont.FreeTypeFont | ImageFont.ImageFont]
) -> list[tuple[str, ImageFont.FreeTypeFont | ImageFont.ImageFont]]:
    if len(chain) <= 1 or not text:
        return [(text, chain[0])]
    primary = chain[0]
    runs: list[tuple[str, ImageFont.FreeTypeFont | ImageFont.ImageFont]] = []
    cur_buf: list[str] = []
    cur_font: Any = None
    for ch in text:
        chosen = primary
        if not _font_has_char(primary, ch):
            for fb in chain[1:]:
                if _font_has_char(fb, ch):
                    chosen = fb
                    break
        if cur_font is None or chosen is cur_font:
            cur_font = chosen
            cur_buf.append(ch)
        else:
            runs.append(("".join(cur_buf), cur_font))
            cur_buf = [ch]
            cur_font = chosen
    if cur_buf:
        runs.append(("".join(cur_buf), cur_font or primary))
    return runs


def _measure_chain_bbox(
    text: str, chain: list[ImageFont.FreeTypeFont | ImageFont.ImageFont]
) -> tuple[int, int, int, int]:
    runs = _split_font_runs(text or " ", chain)
    if len(runs) == 1:
        return runs[0][1].getbbox(runs[0][0])
    cursor_x = 0.0
    min_x, min_y = 10**6, 10**6
    max_x, max_y = -(10**6), -(10**6)
    for seg, fnt in runs:
        bb = fnt.getbbox(seg)
        min_x = min(min_x, int(round(cursor_x + bb[0])))
        min_y = min(min_y, bb[1])
        max_x = max(max_x, int(round(cursor_x + bb[2])))
        max_y = max(max_y, bb[3])
        cursor_x += float(fnt.getlength(seg)) if hasattr(fnt, "getlength") else float(bb[2])
    if max_x <= min_x:
        return chain[0].getbbox(text or " ")
    return (min_x, min_y, max_x, max_y)


def _draw_chain_text(
    drawer: ImageDraw.ImageDraw,
    x: int,
    y: int,
    text: str,
    fill: tuple[int, ...],
    chain: list[ImageFont.FreeTypeFont | ImageFont.ImageFont],
) -> None:
    runs = _split_font_runs(text, chain)
    if len(runs) == 1:
        drawer.text((x, y), text, fill=fill, font=runs[0][1])
        return
    base_metrics = chain[0].getmetrics() if hasattr(chain[0], "getmetrics") else (0, 0)
    cursor_x = float(x)
    for seg, fnt in runs:
        seg_metrics = fnt.getmetrics() if hasattr(fnt, "getmetrics") else base_metrics
        # Keep baseline aligned when swapping between latin & latin-ext/system glyph fonts
        y_adj = int(round(y + (base_metrics[0] - seg_metrics[0])))
        drawer.text((int(round(cursor_x)), y_adj), seg, fill=fill, font=fnt)
        cursor_x += float(fnt.getlength(seg)) if hasattr(fnt, "getlength") else float(fnt.getbbox(seg)[2])


def _calibrate_pillow_placement(
    orig_text: str,
    ink_bounds: dict[str, Any],
    initial_size: float,
    weight: int,
    cap_height: float | None,
    locked_size: float | None = None,
) -> tuple[list[ImageFont.FreeTypeFont | ImageFont.ImageFont], float, int, int]:
    """Calibrate variable Roboto size & origin cleanly against original inkBounds."""
    if locked_size is not None and locked_size >= 8.0:
        cur_size = float(locked_size)
        chain = _load_font_chain(int(round(cur_size)), weight)
    else:
        target_h = float(cap_height) if (cap_height and cap_height > 6) else float(ink_bounds["height"])
        ref_text = "H" if (cap_height and cap_height > 6) else (orig_text or "H")

        cur_size = max(8.0, float(initial_size))
        chain = _load_font_chain(int(round(cur_size)), weight)
        for _ in range(2):
            bbox = _measure_chain_bbox(ref_text, chain)
            rendered_h = max(1, bbox[3] - bbox[1])
            cur_size = max(8.0, cur_size * (target_h / rendered_h))
            chain = _load_font_chain(int(round(cur_size)), weight)

    orig_bbox = _measure_chain_bbox(orig_text or " ", chain)
    draw_x = int(round(float(ink_bounds["x"]) - orig_bbox[0]))
    draw_y = int(round(float(ink_bounds["y"]) - orig_bbox[1]))
    return chain, round(cur_size, 1), draw_x, draw_y


def process_image_headless(
    raw_bytes: bytes,
    now: datetime | None = None,
    override_credited_cents: int | None = None,
) -> dict[str, Any]:
    """Run full OCR -> Date/Time/Amount update -> clean inpaint + Roboto render headlessly."""
    current_dt = now or datetime.now()
    img_bgr = decode_image_bytes(raw_bytes)
    img_h, img_w = img_bgr.shape[:2]

    regions = detect_text_regions(img_bgr)
    plan = build_smart_field_plan(
        regions,
        now=current_dt,
        override_credited_cents=override_credited_cents,
    )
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

        font_chain, calibrated_sz, draw_x, draw_y = _calibrate_pillow_placement(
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
        new_bbox = _measure_chain_bbox(next_text, font_chain)
        text_w = new_bbox[2] - new_bbox[0]
        if draw_x + text_w > img_w - 4:
            draw_x = max(4, img_w - 4 - text_w)

        fg_rgb = tuple(int(c) for c in analysis["fgColors"][0]["rgb"])
        draw_ops.append(
            {
                "text": next_text,
                "chain": font_chain,
                "x": draw_x,
                "y": draw_y,
                "rgb": fg_rgb,
            }
        )

    pil_rgb = Image.fromarray(cv2.cvtColor(work_bgr, cv2.COLOR_BGR2RGB))
    drawer = ImageDraw.Draw(pil_rgb)
    for op in draw_ops:
        _draw_chain_text(drawer, op["x"], op["y"], op["text"], op["rgb"], op["chain"])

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


def compose_side_by_side_png(
    left_png_bytes: bytes,
    right_png_bytes: bytes,
    gap: int = 18,
    pad: int = 16,
) -> bytes:
    """Combine Application Payment (left) + Withdrawal Payment (right) side-by-side into one PNG."""
    left_bgr = decode_image_bytes(left_png_bytes)
    right_bgr = decode_image_bytes(right_png_bytes)
    lh, lw = left_bgr.shape[:2]
    rh, rw = right_bgr.shape[:2]

    if max(lh, rh) / max(1, min(lh, rh)) > 1.45:
        target_h = max(min(lh, rh), min(max(lh, rh), int(round(min(lh, rh) * 1.25))))
        if lh != target_h:
            lw = max(1, int(round(lw * (target_h / lh))))
            left_bgr = cv2.resize(
                left_bgr,
                (lw, target_h),
                interpolation=cv2.INTER_AREA if lh > target_h else cv2.INTER_LANCZOS4,
            )
            lh = target_h
        if rh != target_h:
            rw = max(1, int(round(rw * (target_h / rh))))
            right_bgr = cv2.resize(
                right_bgr,
                (rw, target_h),
                interpolation=cv2.INTER_AREA if rh > target_h else cv2.INTER_LANCZOS4,
            )
            rh = target_h

    inner_h = max(lh, rh)
    out_h = inner_h + pad * 2
    out_w = lw + rw + gap + pad * 2

    canvas = np.full((out_h, out_w, 3), (250, 248, 245), dtype=np.uint8)
    ly = pad + (inner_h - lh) // 2
    ry = pad + (inner_h - rh) // 2
    canvas[ly : ly + lh, pad : pad + lw] = left_bgr
    div_x = pad + lw + gap // 2
    canvas[pad : pad + inner_h, div_x : div_x + 2] = (230, 224, 218)
    rx = pad + lw + gap
    canvas[ry : ry + rh, rx : rx + rw] = right_bgr

    ok, png_buf = cv2.imencode(".png", canvas)
    if not ok:
        raise ValueError("Failed to encode combined dual output PNG")
    return png_buf.tobytes()


def process_dual_images_headless(
    app_bytes: bytes,
    withdrawal_bytes: bytes,
    now: datetime | None = None,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """Process fixed Application Payment (5-10m earlier) -> extract Credited -> sync Withdrawal Payment -> compose side-by-side PNG."""
    r = rng or random
    withdrawal_dt = now or datetime.now()
    offset_secs = r.randint(5 * 60, 10 * 60)
    app_dt = withdrawal_dt - timedelta(seconds=offset_secs)

    app_out = process_image_headless(app_bytes, now=app_dt)
    credited_cents = extract_credited_cents_from_plan(app_out["plan"])

    withd_out = process_image_headless(
        withdrawal_bytes,
        now=withdrawal_dt,
        override_credited_cents=credited_cents,
    )
    combined_png = compose_side_by_side_png(app_out["pngBytes"], withd_out["pngBytes"])
    credited_display = next(
        (
            f"{a.get('prefix', '')}{a['current']}"
            for a in app_out["plan"].get("amounts", [])
            if str(a.get("roleLabel") or "").lower() == "credited"
        ),
        "",
    )
    return {
        "pngBytes": combined_png,
        "leftPngBytes": app_out["pngBytes"],
        "rightPngBytes": withd_out["pngBytes"],
        "appPlan": app_out["plan"],
        "withdrawalPlan": withd_out["plan"],
        "appTimestamp": app_dt.strftime("%Y-%m-%d %H:%M:%S"),
        "withdrawalTimestamp": withdrawal_dt.strftime("%Y-%m-%d %H:%M:%S"),
        "creditedCents": credited_cents,
        "creditedDisplay": credited_display,
        "updatedCount": int(app_out["updatedCount"]) + int(withd_out["updatedCount"]),
    }

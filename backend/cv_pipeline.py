"""Local OpenCV + RapidOCR pipeline for PhoText Local.

Implements:
1. Local text detection via RapidOCR (4-point quads, angle, confidence)
2. Otsu thresholding with automatic light/dark polarity inversion
3. Tightened ink bounding box calculation (optimizePos)
4. Foreground/background color clustering + WCAG 2.1 contrast scoring
5. Four local background cleanup candidates:
   - solid_fill: dominant substrate color fill
   - stroke_telea: dilated Otsu stroke mask + cv2.INPAINT_TELEA
   - full_telea: full box mask + cv2.INPAINT_TELEA
   - navier_stokes: dilated Otsu stroke mask + cv2.INPAINT_NS
"""

from __future__ import annotations

import base64
import math
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from rapidocr_onnxruntime import RapidOCR

from smart_fields import replace_dates_with_system_date, replace_times_with_system_time

_OCR_ENGINE: RapidOCR | None = None
SAMPLE_PLATE_PATH = Path(__file__).resolve().parent / "assets" / "sample-plate.png"


def get_ocr_engine() -> RapidOCR:
    """Return a lazily initialized singleton RapidOCR engine."""
    global _OCR_ENGINE
    if _OCR_ENGINE is None:
        _OCR_ENGINE = RapidOCR()
    return _OCR_ENGINE


def _encode_png_data_url(img_bgr: np.ndarray) -> str:
    ok, buf = cv2.imencode(".png", img_bgr)
    if not ok:
        raise ValueError("Failed to encode image patch as PNG")
    b64 = base64.b64encode(buf.tobytes()).decode("ascii")
    return f"data:image/png;base64,{b64}"


def _rgb_to_hex(rgb: tuple[int, int, int]) -> str:
    r, g, b = (int(max(0, min(255, c))) for c in rgb)
    return f"#{r:02x}{g:02x}{b:02x}"


def _relative_luminance(rgb: tuple[int, int, int]) -> float:
    def channel(c: int) -> float:
        s = c / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    r, g, b = rgb
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def wcag_contrast(fg_rgb: tuple[int, int, int], bg_rgb: tuple[int, int, int]) -> float:
    """Compute WCAG 2.1 contrast ratio between two RGB colors."""
    l1 = _relative_luminance(fg_rgb)
    l2 = _relative_luminance(bg_rgb)
    lighter, darker = max(l1, l2), min(l1, l2)
    return round((lighter + 0.05) / (darker + 0.05), 2)


def ensure_sample_plate() -> Path:
    """Generate a deterministic local raster specimen plate for zero-friction startup."""
    if SAMPLE_PLATE_PATH.exists():
        return SAMPLE_PLATE_PATH

    SAMPLE_PLATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    w, h = 960, 720
    img = Image.new("RGB", (w, h), (247, 245, 240))
    draw = ImageDraw.Draw(img)

    # Painted gradient band so Stroke Telea / Navier-Stokes clearly beat Solid Fill
    for y in range(170, 390):
        t = (y - 170) / 220.0
        r = int(214 + 28 * math.sin(t * math.pi))
        g = int(226 - 30 * t)
        b = int(238 - 16 * t)
        draw.line([(48, y), (w - 48, y)], fill=(r, g, b))

    # Dark slate banner for light-on-dark polarity inversion testing
    draw.rectangle([48, 430, w - 48, 560], fill=(20, 27, 41))
    # Subtle rule lines
    draw.rectangle([48, 48, w - 48, 52], fill=(20, 27, 41))
    draw.rectangle([48, 636, w - 48, 638], fill=(203, 213, 225))

    def load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
        candidates = (
            ["C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/segoeuib.ttf"]
            if bold
            else ["C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/segoeui.ttf"]
        )
        for path in candidates:
            if Path(path).exists():
                return ImageFont.truetype(path, size)
        return ImageFont.load_default()

    f_kicker = load_font(22, bold=True)
    f_hero = load_font(56, bold=True)
    f_sub = load_font(28, bold=False)
    f_banner = load_font(34, bold=True)
    f_foot = load_font(20, bold=False)

    draw.text((56, 78), "ATELIER PROOF 04", fill=(20, 27, 41), font=f_kicker)
    draw.text((76, 205), "AUTUMN EXHIBITION", fill=(15, 23, 42), font=f_hero)
    draw.text((78, 294), "240 GSM COTTON EDITION", fill=(30, 58, 138), font=f_sub)
    draw.text((76, 474), "OCTOBER 24 - MILAN PAVILION", fill=(248, 250, 252), font=f_banner)
    draw.text((56, 654), "LOCAL SPECIMEN PLATE - CLICK ANY TEXT TO EDIT", fill=(71, 85, 105), font=f_foot)

    img.save(SAMPLE_PLATE_PATH, format="PNG")
    return SAMPLE_PLATE_PATH


def decode_image_bytes(raw: bytes) -> np.ndarray:
    """Decode uploaded PNG/JPEG/WebP bytes into a BGR OpenCV array."""
    arr = np.frombuffer(raw, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("Unsupported or corrupted image file")
    return img


_UNAMBIGUOUS_CAPS = set("ABDEFHMNQRT0123456789")
_UNAMBIGUOUS_LOWS = set("aemnr")
_CASE_SYMMETRIC_CHARS = set("cosvwxzCOSVWXZ")
_CURRENCY_MISREAD_CANDIDATES = set("27?RFtEZrfz/")
_FONTS_DIR = Path(__file__).resolve().parent.parent / "frontend" / "public" / "fonts"
_GLYPH_TEMPLATE_CACHE: dict[str, list[np.ndarray]] | None = None


def _render_glyph_template(
    font_path: Path, ch: str, weight: int | None = None, size: int = 44
) -> np.ndarray | None:
    if not font_path.exists():
        return None
    try:
        font = ImageFont.truetype(str(font_path), size)
        if weight is not None and hasattr(font, "set_variation_by_axes"):
            try:
                font.set_variation_by_axes([weight])
            except Exception:
                pass
        # Confirm font has a real glyph (not empty / identical to missing-glyph fallback)
        if np.array_equal(np.array(font.getmask(ch)), np.array(font.getmask("\uffff"))):
            return None
        canvas = Image.new("L", (80, 80), 0)
        ImageDraw.Draw(canvas).text((15, 10), ch, fill=255, font=font)
        arr = np.array(canvas)
        ys, xs = np.where(arr > 40)
        if not len(xs):
            return None
        crop = arr[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]
        return cv2.resize(crop, (32, 32), interpolation=cv2.INTER_AREA).astype(np.float32)
    except Exception:
        return None


def _get_glyph_templates() -> dict[str, list[np.ndarray]]:
    global _GLYPH_TEMPLATE_CACHE
    if _GLYPH_TEMPLATE_CACHE is not None:
        return _GLYPH_TEMPLATE_CACHE

    font_specs: list[tuple[Path, int | None]] = [
        (_FONTS_DIR / "roboto-latin-ext.woff2", 400),
        (_FONTS_DIR / "roboto-latin-ext.woff2", 700),
        (_FONTS_DIR / "roboto-latin.woff2", 400),
        (_FONTS_DIR / "roboto-latin.woff2", 700),
        (Path("C:/Windows/Fonts/segoeui.ttf"), None),
        (Path("C:/Windows/Fonts/segoeuib.ttf"), None),
        (Path("C:/Windows/Fonts/arial.ttf"), None),
        (Path("C:/Windows/Fonts/arialbd.ttf"), None),
    ]
    probe_chars = ["₹", "€", "£", "$", "2", "3", "7", "R", "F", "t", "E", "Z", "r", "f", "z"]
    cache: dict[str, list[np.ndarray]] = {ch: [] for ch in probe_chars}
    for fpath, wt in font_specs:
        for ch in probe_chars:
            tpl = _render_glyph_template(fpath, ch, weight=wt)
            if tpl is not None:
                cache[ch].append(tpl)
    _GLYPH_TEMPLATE_CACHE = cache
    return cache


def _match_template_ncc(mask_patch: np.ndarray, tpls: list[np.ndarray]) -> float:
    if not tpls or mask_patch.size == 0:
        return -1.0
    norm_g = cv2.resize(mask_patch, (32, 32), interpolation=cv2.INTER_AREA).astype(np.float32)
    best = -1.0
    for tpl in tpls:
        res = cv2.matchTemplate(norm_g, tpl, cv2.TM_CCOEFF_NORMED)
        best = max(best, float(res[0, 0]))
    return best


def _split_horizontal_ink_blobs(mask: np.ndarray) -> list[tuple[int, int, np.ndarray]]:
    cols = np.any(mask > 0, axis=0)
    spans: list[tuple[int, int]] = []
    start_c: int | None = None
    for c, has in enumerate(cols):
        if has and start_c is None:
            start_c = c
        elif not has and start_c is not None:
            spans.append((start_c, c))
            start_c = None
    if start_c is not None:
        spans.append((start_c, len(cols)))

    blobs: list[tuple[int, int, np.ndarray]] = []
    for c0, c1 in spans:
        sub = mask[:, c0:c1]
        ys, xs = np.where(sub > 0)
        if len(xs) > 2:
            blobs.append((c0, c1, sub[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]))
    return blobs


def _recover_dropped_or_misread_currency(
    img_bgr: np.ndarray,
    pts: list[list[float]],
    word_boxes: list[Any] | None,
    word_chars: list[str] | None,
    angle: float,
) -> tuple[list[list[float]], list[Any] | None, list[str] | None]:
    """Recover ₹/€/£ dropped or misread by PP-OCRv4 CTC right before monetary numbers."""
    if not word_boxes or not word_chars or len(word_boxes) != len(word_chars):
        return pts, word_boxes, word_chars
    raw_joined = "".join(word_chars)
    if not re.search(r"(?:\d[\d,]*\.\d{1,2}|\d{1,3}(?:,\d{2,3})+)", raw_joined):
        return pts, word_boxes, word_chars

    img_h, img_w = img_bgr.shape[:2]
    xs = [float(p[0]) for p in pts]
    ys = [float(p[1]) for p in pts]
    if abs(angle) > 0.5:
        return pts, word_boxes, word_chars

    line_y0 = max(0, int(math.floor(min(ys))) - 2)
    line_y1 = min(img_h, int(math.ceil(max(ys))) + 2)
    line_x0 = max(0, int(math.floor(min(xs))))
    line_h = max(8, line_y1 - line_y0)
    if line_y1 <= line_y0 + 3:
        return pts, word_boxes, word_chars

    tpls = _get_glyph_templates()
    rupee_tpls = tpls.get("₹", [])
    euro_tpls = tpls.get("€", [])
    pound_tpls = tpls.get("£", [])
    dollar_tpls = tpls.get("$", [])
    if not rupee_tpls:
        return pts, word_boxes, word_chars

    chars = list(word_chars)
    boxes = list(word_boxes)

    def _otsu_crop_bbox(x_a: int, x_b: int) -> np.ndarray | None:
        xa = max(0, x_a)
        xb = min(img_w, x_b)
        if xb <= xa + 2:
            return None
        crop = img_bgr[line_y0:line_y1, xa:xb]
        m, _ = _otsu_mask_with_polarity(crop)
        ys_i, xs_i = np.where(m > 0)
        if len(xs_i) < 3:
            return None
        return m[ys_i.min() : ys_i.max() + 1, xs_i.min() : xs_i.max() + 1]

    # Locate candidate amount tokens (optional leading char/sign + digits with comma or decimals)
    out_chars: list[str] = []
    out_boxes: list[Any] = []
    min_box_x = min(xs)
    i = 0
    while i < len(chars):
        # Detect start of a number run like 35,947.00 or 232,352.30 or -35,947.00
        rest = "".join(chars[i:])
        m_num = re.match(r"^([-+]?)([27?RFtEZrfz/]?)(?:\d[\d,]*\.\d{1,2}|\d{1,3}(?:,\d{2,3})+)(?![\d.])", rest)
        is_token_start = (i == 0 or chars[i - 1] in (" ", ":", "(", "-", "+", "=", "/"))
        if m_num and is_token_start:
            sign_ch = m_num.group(1)
            suspect_ch = m_num.group(2)
            # 1) Check if leading suspect_ch right before numeric amount is actually misread ₹/€/£
            if suspect_ch:
                sym_idx = i + len(sign_ch)
                next_digit_idx = sym_idx + 1
                next_rest = "".join(chars[next_digit_idx:])
                has_money_fmt = bool(re.match(r"^\d[\d,]*\.\d{2}\b|^\d{1,3}(?:,\d{2,3})+\b", next_rest))
                if has_money_fmt and sym_idx < len(boxes):
                    sx0 = int(min(float(p[0]) for p in boxes[sym_idx])) - 1
                    sx1 = int(max(float(p[0]) for p in boxes[sym_idx])) + 1
                    patch = _otsu_crop_bbox(sx0, sx1)
                    if patch is not None and patch.shape[0] >= line_h * 0.4:
                        r_sc = _match_template_ncc(patch, rupee_tpls)
                        own_sc = _match_template_ncc(patch, tpls.get(suspect_ch, [])) if suspect_ch in tpls else 0.0
                        if r_sc >= 0.46 and (
                            (suspect_ch == "?" and r_sc > _match_template_ncc(patch, dollar_tpls))
                            or r_sc >= own_sc + 0.12
                        ):
                            chars[sym_idx] = "₹"

            # 2) If token doesn't have an explicit currency symbol yet, check inside the left/gap region
            cur_tok = "".join(chars[i:])
            m_plain = re.match(r"^([-+]?)(\d[\d,]*\.\d{2}\b|\d{1,3}(?:,\d{2,3})+\b)", cur_tok)
            prev_ch = chars[i - 1] if i > 0 else ""
            if m_plain and prev_ch not in ("₹", "$", "€", "£", "¥"):
                sign_len = len(m_plain.group(1))
                first_digit_idx = i + sign_len
                digit_x0 = int(min(float(p[0]) for p in boxes[first_digit_idx]))
                if sign_len > 0:
                    gap_l = int(max(float(p[0]) for p in boxes[i]))
                    peek_left = False
                elif i > 0:
                    gap_l = int(max(float(p[0]) for p in boxes[i - 1]))
                    peek_left = False
                else:
                    gap_l = line_x0
                    peek_left = True

                # Only peek slightly left of pts_x0 if ink already enters/touches pts_x0 (avoids double ₹!)
                search_l = max(0, gap_l - max(4, int(round(line_h * 0.65)))) if peek_left else gap_l
                if digit_x0 - search_l >= 5:
                    gap_crop = img_bgr[line_y0:line_y1, search_l:digit_x0]
                    gm, _ = _otsu_mask_with_polarity(gap_crop)
                    blobs = _split_horizontal_ink_blobs(gm)
                    # If peeking outside pts_x0 at token index 0, require the matched glyph overlaps/touches pts_x0 - 3
                    inserted: list[tuple[str, list[list[float]]]] = []
                    for c0, c1, bm in blobs:
                        abs_x0 = search_l + c0
                        abs_x1 = search_l + c1
                        if peek_left and abs_x1 < line_x0 - 3:
                            continue
                        bh, bw = bm.shape[:2]
                        if sign_len == 0 and i == 0 and bh <= line_h * 0.35 and bw >= bh * 1.6 and not inserted:
                            # Dropped leading minus sign '-' before dropped currency glyph
                            inserted.append(("-", [[float(abs_x0), float(line_y0)], [float(abs_x1), float(line_y0)], [float(abs_x1), float(line_y1)], [float(abs_x0), float(line_y1)]]))
                            continue
                        if bh < line_h * 0.42:
                            continue
                        r_sc = _match_template_ncc(bm, rupee_tpls)
                        d_sc = _match_template_ncc(bm, dollar_tpls)
                        e_sc = _match_template_ncc(bm, euro_tpls)
                        p_sc = _match_template_ncc(bm, pound_tpls)
                        best_sym = None
                        if r_sc >= 0.46 and r_sc >= max(d_sc, e_sc, p_sc) + 0.05:
                            best_sym = "₹"
                        elif e_sc >= 0.60 and e_sc >= max(r_sc, d_sc, p_sc) + 0.08:
                            best_sym = "€"
                        elif p_sc >= 0.60 and p_sc >= max(r_sc, d_sc, e_sc) + 0.08:
                            best_sym = "£"
                        if best_sym:
                            inserted.append((best_sym, [[float(abs_x0), float(line_y0)], [float(abs_x1), float(line_y0)], [float(abs_x1), float(line_y1)], [float(abs_x0), float(line_y1)]]))
                    if any(ch in ("₹", "€", "£") for ch, _ in inserted):
                        for _, sym_box in inserted:
                            min_box_x = min(min_box_x, sym_box[0][0])
                        if sign_len > 0:
                            out_chars.append(chars[i])
                            out_boxes.append(boxes[i])
                            i += 1
                        for sym_ch, sym_box in inserted:
                            out_chars.append(sym_ch)
                            out_boxes.append(sym_box)

        out_chars.append(chars[i])
        out_boxes.append(boxes[i])
        i += 1

    new_pts = [list(p) for p in pts]
    if min_box_x < new_pts[0][0]:
        new_pts[0][0] = min_box_x
        new_pts[3][0] = min_box_x
    return new_pts, out_boxes, out_chars


def _normalize_l_as_i_in_caps(chars: list[str]) -> list[str]:
    """Fix OCR 'l'->'I' confusion only inside all-uppercase/digit tokens like 'SBlINB'."""
    out = list(chars)
    n = len(out)
    i = 0
    while i < n:
        if not out[i].isalnum():
            i += 1
            continue
        j = i
        while j < n and out[j].isalnum():
            j += 1
        token = out[i:j]
        has_other_lower = any(c.islower() and c != "l" for c in token)
        upper_or_digit_count = sum(1 for c in token if c.isupper() or c.isdigit())
        if not has_other_lower and upper_or_digit_count >= 2:
            for k in range(i, j):
                if out[k] == "l":
                    out[k] = "I"
        i = j
    return out


def _refine_line_from_otsu(
    img_bgr: np.ndarray,
    pts: list[list[float]],
    raw_text: str,
    word_boxes: list[Any] | None,
    word_chars: list[str] | None,
    angle: float,
) -> tuple[str, float | None, float | None]:
    """Recover word spaces, normalize symmetric case from Otsu glyph height, and return (text, cap_h, low_h)."""
    if not word_boxes or not word_chars or len(word_boxes) != len(word_chars) or len(word_chars) < 2:
        return raw_text, None, None

    img_h, img_w = img_bgr.shape[:2]
    xs = [float(p[0]) for p in pts]
    ys = [float(p[1]) for p in pts]
    cx, cy = sum(xs) / 4.0, sum(ys) / 4.0

    if abs(angle) > 0.5:
        rot_mat = cv2.getRotationMatrix2D((cx, cy), angle, 1.0)
        work_bgr = cv2.warpAffine(
            img_bgr, rot_mat, (img_w, img_h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE
        )
        pos_w = math.hypot(pts[1][0] - pts[0][0], pts[1][1] - pts[0][1])
        pos_h = math.hypot(pts[3][0] - pts[0][0], pts[3][1] - pts[0][1])
        x0 = max(0, int(math.floor(cx - pos_w / 2.0)))
        y0 = max(0, int(math.floor(cy - pos_h / 2.0)))
        x1 = min(img_w, int(math.ceil(cx + pos_w / 2.0)))
        y1 = min(img_h, int(math.ceil(cy + pos_h / 2.0)))
        char_centers = []
        box_x_ranges = []
        for wb in word_boxes:
            rxs = []
            for p in wb:
                rx = rot_mat[0, 0] * float(p[0]) + rot_mat[0, 1] * float(p[1]) + rot_mat[0, 2]
                rxs.append(rx)
            char_centers.append(sum(rxs) / 4.0)
            box_x_ranges.append((min(rxs) - x0, max(rxs) - x0))
    else:
        work_bgr = img_bgr
        x0 = max(0, int(math.floor(min(xs))))
        y0 = max(0, int(math.floor(min(ys))))
        x1 = min(img_w, int(math.ceil(max(xs))))
        y1 = min(img_h, int(math.ceil(max(ys))))
        char_centers = [sum(float(p[0]) for p in wb) / 4.0 for wb in word_boxes]
        box_x_ranges = [
            (min(float(p[0]) for p in wb) - x0, max(float(p[0]) for p in wb) - x0)
            for wb in word_boxes
        ]

    if x1 <= x0 + 2 or y1 <= y0 + 2:
        return raw_text, None, None

    crop = work_bgr[y0:y1, x0:x1]
    mask, _ = _otsu_mask_with_polarity(crop)
    row_ink = np.where(np.any(mask > 0, axis=1))[0]
    gh = int(row_ink[-1] - row_ink[0] + 1) if len(row_ink) else (y1 - y0)

    # Measure per-glyph Otsu height so mixed 'xXxxxxxx' normalizes reliably to true raster case
    crop_w = x1 - x0
    glyph_heights: list[int | None] = []
    cap_samples: list[int] = []
    low_samples: list[int] = []
    for ch, (bx0_f, bx1_f) in zip(word_chars, box_x_ranges):
        bx0 = max(0, int(round(bx0_f)))
        bx1 = min(crop_w, int(round(bx1_f)))
        if bx1 <= bx0:
            glyph_heights.append(None)
            continue
        ys_g = np.where(np.any(mask[:, bx0:bx1] > 0, axis=1))[0]
        if not len(ys_g):
            glyph_heights.append(None)
            continue
        ch_h = int(ys_g[-1] - ys_g[0] + 1)
        glyph_heights.append(ch_h)
        if ch in _UNAMBIGUOUS_CAPS:
            cap_samples.append(ch_h)
        elif ch in _UNAMBIGUOUS_LOWS:
            low_samples.append(ch_h)

    cap_h = float(np.median(cap_samples)) if cap_samples else None
    low_h = float(np.median(low_samples)) if low_samples else None

    fixed_chars = list(word_chars)
    if cap_h is not None and (low_h is None or cap_h >= low_h * 1.15):
        mid_h = (cap_h + low_h) / 2.0 if low_h is not None else cap_h * 0.84
        for idx, (ch, g_h) in enumerate(zip(fixed_chars, glyph_heights)):
            if g_h is None or ch not in _CASE_SYMMETRIC_CHARS:
                continue
            if low_h is not None:
                if ch.islower() and (g_h >= cap_h - 2.0 or g_h > mid_h + 0.5):
                    fixed_chars[idx] = ch.upper()
            elif ch.islower() and g_h >= cap_h * 0.84:
                fixed_chars[idx] = ch.upper()
    fixed_chars = _normalize_l_as_i_in_caps(fixed_chars)

    gap_scale = 1.0
    gap_mask = mask
    if gh < 18 and crop.shape[0] >= 4 and crop.shape[1] >= 4:
        gap_scale = 3.0
        gap_mask, _ = _otsu_mask_with_polarity(_bg_flatten_upscale(crop, scale=gap_scale))

    col_ink = np.any(gap_mask > 0, axis=0)
    ink_cols = np.where(col_ink)[0]
    if len(ink_cols) == 0:
        return "".join(fixed_chars).strip() or raw_text, cap_h, low_h

    c_start, c_end = int(ink_cols[0]), int(ink_cols[-1])
    zero_runs: list[tuple[int, int, int]] = []
    run_s: int | None = None
    for c in range(c_start, c_end + 1):
        if not col_ink[c] and run_s is None:
            run_s = c
        elif col_ink[c] and run_s is not None:
            zero_runs.append((run_s, c - 1, c - run_s))
            run_s = None

    space_thresh = max(2.0, gh * 0.22)
    space_centers = [
        (r[0] / gap_scale, r[1] / gap_scale, r[2] / gap_scale, x0 + ((r[0] + r[1]) / 2.0) / gap_scale)
        for r in zero_runs
        if (r[2] / gap_scale) >= space_thresh
    ]
    if not space_centers or len(char_centers) < 2:
        return "".join(fixed_chars).strip() or raw_text, cap_h, low_h

    c_dists = [
        max(1.0, char_centers[i + 1] - char_centers[i])
        for i in range(len(char_centers) - 1)
    ]
    base_advance = max(float(np.percentile(c_dists, 50)), gh * 0.58)

    insert_after: set[int] = set()
    for _, _, gap_w, sc in space_centers:
        # Ignore leading/trailing non-text margins (e.g., adjacent icons inside OCR box)
        if sc <= char_centers[0] or sc >= char_centers[-1]:
            continue

        # Find the exact character pair enclosing sc
        best_i = -1
        for i in range(len(char_centers) - 1):
            if char_centers[i] <= sc <= char_centers[i + 1]:
                best_i = i
                break
        if best_i < 0:
            continue

        ch_a, ch_b = fixed_chars[best_i], fixed_chars[best_i + 1]
        if ch_a == " " or ch_b == " ":
            continue

        c_dist = c_dists[best_i]
        # Currency signs stay attached to their sign or leading digit without a synthetic gap
        if ch_a in ("₹", "$", "€", "£", "¥") or (ch_a in ("-", "+") and ch_b in ("₹", "$", "€", "£", "¥")):
            continue
        # Never insert spurious space before clock/decimal punctuation or inside HH:MM / amounts
        if ch_b in (":", ";", ",", ".", ")", "]"):
            continue
        if ch_a in (",", ".") and ch_b.isdigit():
            continue
        if ch_a == ":" and ch_b.isdigit() and gap_w < max(4.0, gh * 0.42):
            continue
        # Tabular digits like '15' or '11' have wide right sidebearings without wider advance
        if ch_a.isdigit() and ch_b.isdigit():
            is_space = gap_w >= max(2.5, gh * 0.34) and c_dist >= base_advance * 1.38
        elif ch_a in "·•" or ch_b in "·•":
            is_space = gap_w >= max(2.5, gh * 0.24)
        elif ch_a.isalpha() and ch_b.isalpha():
            is_space = (
                (gap_w >= max(3.0, gh * 0.32) and c_dist >= base_advance * 1.38)
                or gap_w >= max(4.0, gh * 0.38)
            )
        else:
            is_space = (
                (gap_w >= max(2.2, gh * 0.22) and c_dist >= base_advance * 1.22)
                or (gap_w >= max(2.0, gh * 0.20) and c_dist >= base_advance * 1.45)
                or gap_w >= max(4.0, gh * 0.38)
            )

        if is_space:
            insert_after.add(best_i)

    rebuilt = "".join(
        ch + (" " if i in insert_after else "") for i, ch in enumerate(fixed_chars)
    ).strip()
    return rebuilt or raw_text, cap_h, low_h


def _infer_typography_metrics(
    mask: np.ndarray, text: str, known_size: float | None = None
) -> tuple[float, str, int, float]:
    """Infer font size, weight ('normal'|'bold'), numeric weight (400..700), and ink density."""
    row_ink = np.where(np.any(mask > 0, axis=1))[0]
    col_ink = np.where(np.any(mask > 0, axis=0))[0]
    gh = int(row_ink[-1] - row_ink[0] + 1) if len(row_ink) else mask.shape[0]
    if len(row_ink) and len(col_ink):
        tight_mask = mask[row_ink[0] : row_ink[-1] + 1, col_ink[0] : col_ink[-1] + 1]
    else:
        tight_mask = mask

    if known_size is not None and known_size >= 8.0:
        inferred_size = round(float(known_size), 1)
    else:
        if any(ch in "gjpqy()" for ch in text):
            ratio = 0.88
        elif any(ch in ",;" for ch in text):
            ratio = 0.81
        else:
            ratio = 0.72
        inferred_size = round(max(10.0, gh / ratio), 1)

    area = float(np.count_nonzero(tight_mask))
    ink_density = area / max(1, tight_mask.size)

    # Continuous stroke width via 2 * area / 4-neighbor perimeter (avoids 3x3 distanceTransform quantization)
    padded = np.pad(tight_mask > 0, 1, mode="constant", constant_values=False)
    edges = (
        np.count_nonzero(padded[1:-1, 1:-1] != padded[:-2, 1:-1])
        + np.count_nonzero(padded[1:-1, 1:-1] != padded[2:, 1:-1])
        + np.count_nonzero(padded[1:-1, 1:-1] != padded[1:-1, :-2])
        + np.count_nonzero(padded[1:-1, 1:-1] != padded[1:-1, 2:])
    )
    sw_cont = (2.0 * area) / max(1, edges)
    sw_ratio = sw_cont / max(1.0, inferred_size)

    if sw_ratio >= 0.052:
        numeric_weight = 700
        inferred_weight = "bold"
    elif sw_ratio >= 0.044 and inferred_size >= 24.0:
        numeric_weight = 600
        inferred_weight = "bold"
    else:
        numeric_weight = 400
        inferred_weight = "normal"

    return inferred_size, inferred_weight, numeric_weight, round(ink_density, 4)


def _cluster_region_font_sizes(regions: list[dict[str, Any]]) -> None:
    """Assign sizeGroupId and snap sibling lines in the same typography band to one shared fontSize."""
    if not regions:
        return
    ordered = sorted(range(len(regions)), key=lambda i: regions[i]["inferredFontSize"])
    clusters: list[list[int]] = []
    for idx in ordered:
        sz = float(regions[idx]["inferredFontSize"])
        wt = regions[idx]["inferredFontWeight"]
        placed = False
        for cl in clusters:
            anchor_sz = float(regions[cl[0]]["inferredFontSize"])
            anchor_wt = regions[cl[0]]["inferredFontWeight"]
            rel_diff = abs(sz - anchor_sz) / max(1.0, anchor_sz)
            # Tight cross-weight merge (<= 2%) or same-weight paragraph band (<= 5%)
            if rel_diff <= 0.02 or (wt == anchor_wt and rel_diff <= 0.05):
                cl.append(idx)
                placed = True
                break
        if not placed:
            clusters.append([idx])

    for g_idx, cl in enumerate(clusters):
        weights = [max(1, len(regions[i]["text"].strip())) for i in cl]
        sizes = [float(regions[i]["inferredFontSize"]) for i in cl]
        # Weighted median so short outlier lines cannot skew paragraph size
        paired = sorted(zip(sizes, weights), key=lambda p: p[0])
        half_w = sum(weights) / 2.0
        acc = 0.0
        canonical = paired[0][0]
        for s_val, w_val in paired:
            acc += w_val
            if acc >= half_w:
                canonical = s_val
                break
        canonical_rounded = round(canonical, 1)
        group_caps = [float(regions[i]["capHeight"]) for i in cl if regions[i].get("capHeight")]
        canonical_cap = round(float(np.median(group_caps)), 2) if group_caps else None
        group_id = f"sg_{g_idx}"
        for i in cl:
            regions[i]["inferredFontSize"] = canonical_rounded
            regions[i]["sizeGroupId"] = group_id
            if canonical_cap is not None:
                regions[i]["capHeight"] = canonical_cap


def _bg_flatten_upscale(crop_bgr: np.ndarray, scale: float = 3.0) -> np.ndarray:
    """Flatten local background illumination and upscale 3x so faint small gray text becomes crisp."""
    up = cv2.resize(crop_bgr, (0, 0), fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    gray = cv2.cvtColor(up, cv2.COLOR_BGR2GRAY).astype(np.float32)
    k = max(15, (min(up.shape[0], up.shape[1]) // 2) * 2 + 1)
    bg = cv2.medianBlur(gray.astype(np.uint8), k).astype(np.float32)
    bg = np.maximum(bg, 30.0)
    norm = (gray / bg) * 255.0
    out = np.clip((norm - 170.0) * (255.0 / 68.0), 0, 255).astype(np.uint8)
    return cv2.cvtColor(out, cv2.COLOR_GRAY2BGR)


def _recover_trailing_time_after_date(
    img_bgr: np.ndarray,
    ocr: RapidOCR,
    pts: list[list[float]],
    text: str,
    all_pts: list[list[list[float]]],
    angle: float,
) -> tuple[list[list[float]], str]:
    """Re-recognize Date lines that lack a detected Time (including faint right-side continuation)."""
    if abs(angle) > 0.5 or not text:
        return pts, text

    ref_dt = datetime(2026, 12, 17, 23, 5, 19)
    _, d_matches = replace_dates_with_system_date(text, ref_dt)
    if not d_matches:
        return pts, text
    _, t_matches = replace_times_with_system_time(
        text, ref_dt, clock_mode="12h", has_date_context=True
    )
    if t_matches:
        return pts, text

    img_h, img_w = img_bgr.shape[:2]
    xs = [float(p[0]) for p in pts]
    ys = [float(p[1]) for p in pts]
    x0 = max(0, int(math.floor(min(xs))))
    x1 = min(img_w, int(math.ceil(max(xs))))
    y0 = max(0, int(math.floor(min(ys))))
    y1 = min(img_h, int(math.ceil(max(ys))))
    line_w = max(8, x1 - x0)
    line_h = max(8, y1 - y0)

    # Peek right up to 1.5x date width, clamping strictly before any neighbor box on the same row
    right_limit = min(img_w, x1 + max(160, int(line_w * 1.5)))
    for other in all_pts:
        if other is pts:
            continue
        oxs = [float(p[0]) for p in other]
        oys = [float(p[1]) for p in other]
        oy0, oy1 = min(oys), max(oys)
        overlap_y = min(y1, oy1) - max(y0, oy0)
        if overlap_y >= line_h * 0.35 and min(oxs) > x1 - 4:
            right_limit = min(right_limit, int(math.floor(min(oxs))) - 2)

    ext_x1 = x1
    if right_limit > x1 + 8:
        ry0 = max(0, y0 - 2)
        ry1 = min(img_h, y1 + 2)
        strip_gray = cv2.cvtColor(img_bgr[ry0:ry1, x0:right_limit], cv2.COLOR_BGR2GRAY)
        bg_luma = float(np.percentile(strip_gray, 92))
        diff = np.abs(strip_gray.astype(np.float32) - bg_luma)
        # Skip single-row border artifacts; require >= 2 pixels of contrast in column
        col_ink = np.sum(diff >= 18.0, axis=0) >= 2
        rel_start = max(0, x1 - x0 - 2)
        max_gap = max(18, int(round(line_h * 2.5)))
        gap = 0
        last_ink_rel = rel_start
        for rel_c in range(rel_start, len(col_ink)):
            if col_ink[rel_c]:
                # Ignore vertical full-height frame border lines spanning the entire strip height
                if int(np.sum(diff[:, rel_c] >= 18.0)) < strip_gray.shape[0]:
                    last_ink_rel = rel_c
                    gap = 0
                else:
                    gap += 1
            else:
                gap += 1
            if gap > max_gap:
                break
        if last_ink_rel > rel_start + 4:
            ext_x1 = min(right_limit, x0 + last_ink_rel + 4)

    crop = img_bgr[max(0, y0 - 2) : min(img_h, y1 + 2), x0:ext_x1]
    if crop.size == 0 or crop.shape[0] < 4 or crop.shape[1] < 8:
        return pts, text

    candidates: list[tuple[int, np.ndarray]] = [(ext_x1, _bg_flatten_upscale(crop, scale=3.0))]
    if ext_x1 > x1:
        tight_crop = img_bgr[max(0, y0 - 2) : min(img_h, y1 + 2), x0:x1]
        if tight_crop.size > 0:
            candidates.append((x1, _bg_flatten_upscale(tight_crop, scale=3.0)))

    for cand_x1, flat in candidates:
        try:
            rec_res, _ = ocr.text_rec([flat])
        except Exception:
            continue
        if not rec_res:
            continue
        cand_txt = str(rec_res[0][0] or "").strip()
        if not re.match(r"^\s*[O0o@]\b", text):
            cand_txt = re.sub(r"^[O0o@]\s*(?=\d{1,2}\s*[A-Za-z]{3})", "", cand_txt).strip()
        _, cand_d = replace_dates_with_system_date(cand_txt, ref_dt)
        _, cand_t = replace_times_with_system_time(
            cand_txt, ref_dt, clock_mode="12h", has_date_context=bool(cand_d)
        )
        if cand_d and cand_t:
            new_pts = [list(p) for p in pts]
            if cand_x1 > max(xs):
                new_pts[1][0] = float(cand_x1)
                new_pts[2][0] = float(cand_x1)
            return new_pts, cand_txt

    return pts, text


def _trim_leading_icon_from_pts(
    img_bgr: np.ndarray,
    pts: list[list[float]],
    word_boxes: list[Any] | None,
    word_chars: list[str] | None,
    text: str,
    angle: float,
) -> tuple[list[list[float]], list[Any] | None, list[str] | None, str]:
    """Exclude leading non-text clock/bullet icons swallowed on the left of upright date/text lines."""
    if abs(angle) > 2.5:
        return pts, word_boxes, word_chars, text

    cleaned_text = text
    next_wb = list(word_boxes) if word_boxes else None
    next_wc = list(word_chars) if word_chars else None

    # Strip false leading circle-glyph misreads of a clock icon before a date (preserve real "05 Dec")
    if re.match(
        r"^\s*(?:[Oo@©]\s*\d{1,2}|0(?:\s+\d{1,2}|[12]\d|3[01]))\s*[A-Za-z]{3}\b",
        cleaned_text,
    ):
        stripped = re.sub(r"^\s*[O0o@©]\s*", "", cleaned_text, count=1).strip()
        if stripped:
            cleaned_text = stripped
            if next_wb and next_wc and len(next_wb) == len(next_wc) and len(next_wc) >= 2:
                if next_wc[0] in ("O", "0", "o", "@", "©"):
                    next_wb = next_wb[1:]
                    next_wc = next_wc[1:]
                    while next_wc and next_wc[0] == " ":
                        next_wb = next_wb[1:]
                        next_wc = next_wc[1:]

    if not next_wb or not next_wc or len(next_wb) != len(next_wc) or not next_wc[0].isalnum():
        return pts, next_wb, next_wc, cleaned_text

    xs = [float(p[0]) for p in pts]
    ys = [float(p[1]) for p in pts]
    min_x, max_x = min(xs), max(xs)
    first_char_x0 = min(float(p[0]) for p in next_wb[0])
    if first_char_x0 - min_x < 1.5 or max_x - first_char_x0 < 6.0:
        return pts, next_wb, next_wc, cleaned_text

    img_h, img_w = img_bgr.shape[:2]
    ix0 = max(0, int(math.floor(min_x)))
    iy0 = max(0, int(math.floor(min(ys))))
    ix1 = min(img_w, int(math.ceil(max_x)))
    iy1 = min(img_h, int(math.ceil(max(ys))))
    if ix1 <= ix0 + 4 or iy1 <= iy0 + 2:
        return pts, next_wb, next_wc, cleaned_text

    mask, _ = _otsu_mask_with_polarity(img_bgr[iy0:iy1, ix0:ix1])
    col_ink = np.any(mask > 0, axis=0)
    search_rel = max(0, min(len(col_ink) - 1, int(math.floor(first_char_x0)) - 2 - ix0))
    first_text_rel = next((c for c in range(search_rel, len(col_ink)) if col_ink[c]), -1)
    if first_text_rel <= 1:
        return pts, next_wb, next_wc, cleaned_text

    # Advance pts left edge only across a clean background column gap before the first character
    if not col_ink[first_text_rel - 1]:
        new_x0 = float(ix0 + first_text_rel) - 0.5
        if new_x0 > min_x + 1.0 and max_x - new_x0 >= 6.0:
            new_pts = [list(p) for p in pts]
            if new_pts[0][0] < new_x0:
                new_pts[0][0] = new_x0
            if new_pts[3][0] < new_x0:
                new_pts[3][0] = new_x0
            return new_pts, next_wb, next_wc, cleaned_text

    return pts, next_wb, next_wc, cleaned_text


def detect_text_regions(img_bgr: np.ndarray) -> list[dict[str, Any]]:
    """Run local RapidOCR and normalize detections to PhoText region polygons."""
    ocr = get_ocr_engine()
    result, _ = ocr(img_bgr, return_word_box=True)
    if not result:
        return []

    all_pts = [item[0] for item in result]
    regions: list[dict[str, Any]] = []
    for idx, item in enumerate(result):
        pts, raw_text, score = item[0], str(item[1]).strip(), float(item[2])
        if not raw_text:
            continue
        word_boxes = item[3] if len(item) > 3 else None
        word_chars = item[4] if len(item) > 4 else None

        dx = pts[1][0] - pts[0][0]
        dy = pts[1][1] - pts[0][1]
        angle = math.degrees(math.atan2(dy, dx))
        if abs(angle) < 2.5:
            angle = 0.0

        pts, word_boxes, word_chars = _recover_dropped_or_misread_currency(
            img_bgr, pts, word_boxes, word_chars, angle
        )
        raw_text = "".join(word_chars).strip() if word_chars else raw_text

        pts, word_boxes, word_chars, raw_text = _trim_leading_icon_from_pts(
            img_bgr, pts, word_boxes, word_chars, raw_text, angle
        )

        text, cap_h, low_h = _refine_line_from_otsu(
            img_bgr, pts, raw_text, word_boxes, word_chars, angle
        )
        pts, text = _recover_trailing_time_after_date(
            img_bgr, ocr, pts, text, all_pts, angle
        )

        xs = [float(p[0]) for p in pts]
        ys = [float(p[1]) for p in pts]
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)

        known_size = (
            cap_h / 0.712
            if cap_h is not None and cap_h > 4
            else (low_h / 0.528 if low_h is not None and low_h > 3 else None)
        )

        # Quick Otsu typography inference on the line crop
        ix0 = max(0, int(math.floor(min_x)))
        iy0 = max(0, int(math.floor(min_y)))
        ix1 = min(img_bgr.shape[1], int(math.ceil(max_x)))
        iy1 = min(img_bgr.shape[0], int(math.ceil(max_y)))
        inferred_size = round(max(10.0, known_size if known_size else (iy1 - iy0) * 0.95), 1)
        inferred_weight = "normal"
        inferred_weight_num = 400
        if ix1 > ix0 + 2 and iy1 > iy0 + 2:
            line_mask, _ = _otsu_mask_with_polarity(img_bgr[iy0:iy1, ix0:ix1])
            inferred_size, inferred_weight, inferred_weight_num, _ = _infer_typography_metrics(
                line_mask, text, known_size=known_size
            )

        pos_w = math.hypot(pts[1][0] - pts[0][0], pts[1][1] - pts[0][1])
        pos_h = math.hypot(pts[3][0] - pts[0][0], pts[3][1] - pts[0][1])
        regions.append(
            {
                "id": f"reg_{idx}",
                "index": idx,
                "text": text,
                "score": round(score, 4),
                "pos": [{"x": round(p[0], 2), "y": round(p[1], 2)} for p in pts],
                "x": round(min_x, 2),
                "y": round(min_y, 2),
                "width": round(max(4.0, max_x - min_x), 2),
                "height": round(max(4.0, max_y - min_y), 2),
                "posW": round(max(4.0, pos_w), 2),
                "posH": round(max(4.0, pos_h), 2),
                "angle": round(angle, 2),
                "center": {
                    "x": round(sum(xs) / 4.0, 2),
                    "y": round(sum(ys) / 4.0, 2),
                },
                "capHeight": round(cap_h, 2) if cap_h is not None else None,
                "inferredFontSize": inferred_size,
                "inferredFontWeight": inferred_weight,
                "inferredWeightNumeric": inferred_weight_num,
            }
        )
    _cluster_region_font_sizes(regions)
    return regions


def _otsu_mask_with_polarity(crop_bgr: np.ndarray) -> tuple[np.ndarray, float]:
    """Compute binary foreground mask (255=ink, 0=bg) via Otsu + border polarity check."""
    gray = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2GRAY)
    thresh_val, mask = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)

    # Sample 1px border ring; background surrounds text on borders in the vast majority of boxes.
    border_pixels = np.concatenate(
        [mask[0, :], mask[-1, :], mask[:, 0], mask[:, -1]]
    )
    if float(np.mean(border_pixels)) > 127.0:
        mask = 255 - mask

    return mask, float(thresh_val)


def _quantize_dominant_colors(
    pixels_bgr: np.ndarray, total_group_count: int, max_colors: int = 3
) -> list[dict[str, Any]]:
    """Cluster quantized BGR pixels and discard <5% JPEG fringe noise."""
    if len(pixels_bgr) == 0:
        return []

    # Quantize to 8-step bins so anti-aliased JPEG variations merge cleanly
    quantized = (pixels_bgr // 8) * 8 + 4
    unique_colors, counts = np.unique(quantized, axis=0, return_counts=True)
    order = np.argsort(-counts)

    min_count = max(1, int(counts[order[0]] * 0.05))
    results: list[dict[str, Any]] = []
    for idx in order:
        cnt = int(counts[idx])
        if cnt < min_count:
            break
        q_bgr = unique_colors[idx]
        # Recover exact mean RGB inside this bin for accurate matching
        in_bin = np.all(quantized == q_bgr, axis=1)
        mean_bgr = np.mean(pixels_bgr[in_bin], axis=0)
        rgb = (int(round(mean_bgr[2])), int(round(mean_bgr[1])), int(round(mean_bgr[0])))
        results.append(
            {
                "hex": _rgb_to_hex(rgb),
                "rgb": list(rgb),
                "count": cnt,
                "ratio": round(cnt / max(1, total_group_count), 3),
            }
        )
        if len(results) >= max_colors:
            break
    return results


def _extract_core_color(
    crop_bgr: np.ndarray, mask: np.ndarray, fallback_mask: np.ndarray
) -> dict[str, Any] | None:
    """Sample median BGR from distance-transform stroke cores (immune to AA halos)."""
    if not np.any(mask > 0):
        return None
    dist = cv2.distanceTransform(mask, cv2.DIST_L2, 3)
    max_d = float(np.max(dist))
    core_sel = dist >= max(1.0, max_d * 0.45)
    core_pixels = crop_bgr[core_sel]
    if len(core_pixels) < 4:
        core_pixels = crop_bgr[fallback_mask]
    if len(core_pixels) == 0:
        return None
    med_bgr = np.median(core_pixels, axis=0)
    rgb = (
        int(round(float(med_bgr[2]))),
        int(round(float(med_bgr[1]))),
        int(round(float(med_bgr[0]))),
    )
    return {
        "hex": _rgb_to_hex(rgb),
        "rgb": list(rgb),
        "count": int(len(core_pixels)),
        "ratio": 1.0,
    }


def analyze_and_inpaint_region(
    img_bgr: np.ndarray,
    x: float,
    y: float,
    width: float,
    height: float,
    angle: float = 0.0,
    feather_padding: int = 8,
    text: str = "",
) -> dict[str, Any]:
    """Run PhoText's click-to-activate CV pipeline on a single region.

    1. Unrotate around center if angled > 0.5 deg so Otsu & bounding work upright.
    2. Compute Otsu mask + border polarity check (`Z$`) inside tight box bounds.
    3. Isolate primary text line rows so adjacent lines cannot bleed into tightBounds.
    4. Extract stroke-core foreground/background colors + WCAG contrast.
    5. Generate 4 local cleanup candidates inside a 3x context window (`TE` + `inpaintCV`):
       - solid_fill, stroke_telea, full_telea, navier_stokes
    """
    img_h, img_w = img_bgr.shape[:2]

    # Work in upright coordinates when angled
    use_rot = abs(angle) > 0.5
    cx = x + width / 2.0
    cy = y + height / 2.0
    if use_rot:
        rot_mat = cv2.getRotationMatrix2D((cx, cy), angle, 1.0)
        work_bgr = cv2.warpAffine(
            img_bgr, rot_mat, (img_w, img_h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE
        )
    else:
        work_bgr = img_bgr

    # Tight padding prevents grabbing descenders/ascenders from neighboring lines
    pad_x = 3
    pad_y = 1
    bx0 = max(0, int(math.floor(x)) - pad_x)
    by0 = max(0, int(math.floor(y)) - pad_y)
    bx1 = min(img_w, int(math.ceil(x + width)) + pad_x)
    by1 = min(img_h, int(math.ceil(y + height)) + pad_y)
    if bx1 <= bx0 + 2 or by1 <= by0 + 2:
        raise ValueError("Region bounds are outside the image dimensions")

    padded_crop = work_bgr[by0:by1, bx0:bx1]
    otsu_padded, otsu_thresh = _otsu_mask_with_polarity(padded_crop)

    # Isolate the primary horizontal text band anchored around the vertical center
    row_has_ink = np.any(otsu_padded > 0, axis=1)
    row_spans: list[tuple[int, int]] = []
    rs: int | None = None
    for r_idx, has_ink in enumerate(row_has_ink):
        if has_ink and rs is None:
            rs = r_idx
        elif not has_ink and rs is not None:
            row_spans.append((rs, r_idx - 1))
            rs = None
    if rs is not None:
        row_spans.append((rs, len(row_has_ink) - 1))

    # Merge spans separated by small i/j dot gaps (<= 4px), discard distant adjacent-line bleed
    merged_spans: list[tuple[int, int]] = []
    for sp in row_spans:
        if merged_spans and (sp[0] - merged_spans[-1][1]) <= 4:
            merged_spans[-1] = (merged_spans[-1][0], sp[1])
        else:
            merged_spans.append(sp)

    mid_row = otsu_padded.shape[0] / 2.0
    if merged_spans:
        best_span = max(
            merged_spans,
            key=lambda sp: (sp[1] - sp[0] + 1)
            - 0.6 * abs(((sp[0] + sp[1]) / 2.0) - mid_row),
        )
        isolated_mask = np.zeros_like(otsu_padded)
        isolated_mask[best_span[0] : best_span[1] + 1, :] = otsu_padded[
            best_span[0] : best_span[1] + 1, :
        ]
    else:
        isolated_mask = otsu_padded

    # Never let horizontal pad_x swallow a separated neighboring icon (e.g. clock icon left of date)
    rel_x0 = max(0, int(math.floor(x)) - bx0)
    rel_x1 = min(isolated_mask.shape[1], int(math.ceil(x + width)) - bx0)
    col_ink_iso = np.any(isolated_mask > 0, axis=0)
    for c in range(min(rel_x0, len(col_ink_iso) - 1), -1, -1):
        if not col_ink_iso[c]:
            isolated_mask[:, : c + 1] = 0
            break
    for c in range(max(0, rel_x1 - 1), len(col_ink_iso)):
        if not col_ink_iso[c]:
            isolated_mask[:, c:] = 0
            break

    # Exact unpadded ink bounding box (for 1:1 fontSize & baseline calibration)
    # vs. slightly padded tightBounds (for clean background patch erasure)
    ys_ink, xs_ink = np.where(isolated_mask > 0)
    if len(xs_ink) > 4 and len(ys_ink) > 4:
        ix0 = max(0, bx0 + int(np.min(xs_ink)))
        iy0 = max(0, by0 + int(np.min(ys_ink)))
        ix1 = min(img_w, bx0 + int(np.max(xs_ink)) + 1)
        iy1 = min(img_h, by0 + int(np.max(ys_ink)) + 1)
        if (ix1 - ix0) < width * 0.25 or (iy1 - iy0) < height * 0.25:
            ix0 = max(0, int(math.floor(x)))
            iy0 = max(0, int(math.floor(y)))
            ix1 = min(img_w, int(math.ceil(x + width)))
            iy1 = min(img_h, int(math.ceil(y + height)))
        tx0 = max(0, ix0 - 1)
        ty0 = max(0, iy0 - 1)
        tx1 = min(img_w, ix1 + 1)
        ty1 = min(img_h, iy1 + 1)
    else:
        ix0 = max(0, int(math.floor(x)))
        iy0 = max(0, int(math.floor(y)))
        ix1 = min(img_w, int(math.ceil(x + width)))
        iy1 = min(img_h, int(math.ceil(y + height)))
        tx0, ty0, tx1, ty1 = ix0, iy0, ix1, iy1

    ink_w = max(4, ix1 - ix0)
    ink_h = max(4, iy1 - iy0)
    tight_w = max(4, tx1 - tx0)
    tight_h = max(4, ty1 - ty0)

    # Evaluate Otsu inside the exact unpadded ink crop for density, weight & color split
    ink_crop = work_bgr[iy0:iy1, ix0:ix1]
    otsu_ink, _ = _otsu_mask_with_polarity(ink_crop)
    inferred_size, inferred_weight, inferred_weight_num, ink_density = _infer_typography_metrics(
        otsu_ink, text
    )

    # Also compute mask for the padded patch bounds used by inpainting
    tight_crop = work_bgr[ty0:ty1, tx0:tx1]
    otsu_tight, otsu_thresh = _otsu_mask_with_polarity(tight_crop)

    fg_pixels = tight_crop[otsu_tight >= 200]
    bg_pixels = tight_crop[otsu_tight <= 55]

    core_fg = _extract_core_color(tight_crop, otsu_tight, otsu_tight >= 200)
    fg_colors = _quantize_dominant_colors(fg_pixels, len(fg_pixels), max_colors=3)
    if core_fg is not None:
        dedup_fg = [core_fg] + [
            c for c in fg_colors if c["hex"].lower() != core_fg["hex"].lower()
        ]
        fg_colors = dedup_fg[:3]

    eroded_bg_mask = cv2.erode(255 - otsu_tight, np.ones((3, 3), dtype=np.uint8), iterations=1)
    bg_core = _extract_core_color(tight_crop, eroded_bg_mask, otsu_tight <= 55)
    bg_colors = _quantize_dominant_colors(bg_pixels, len(bg_pixels), max_colors=3)
    if bg_core is not None:
        dedup_bg = [bg_core] + [
            c for c in bg_colors if c["hex"].lower() != bg_core["hex"].lower()
        ]
        bg_colors = dedup_bg[:3]

    if not fg_colors:
        fg_colors = [{"hex": "#111827", "rgb": [17, 24, 39], "count": 1, "ratio": 1.0}]
    if not bg_colors:
        median_bgr = np.median(tight_crop.reshape(-1, 3), axis=0)
        m_rgb = (int(median_bgr[2]), int(median_bgr[1]), int(median_bgr[0]))
        bg_colors = [{"hex": _rgb_to_hex(m_rgb), "rgb": list(m_rgb), "count": 1, "ratio": 1.0}]

    primary_fg = tuple(fg_colors[0]["rgb"])
    primary_bg = tuple(bg_colors[0]["rgb"])
    contrast = wcag_contrast(primary_fg, primary_bg)

    # Measure background uniformity to pick smart recommended mode
    bg_std = float(np.mean(np.std(bg_pixels, axis=0))) if len(bg_pixels) > 8 else 0.0
    is_simple_bg = bg_std < 9.5 and len(bg_colors) == 1

    # Scale feather border gently so tight multi-line text never bleeds into neighbors
    eff_feather = min(feather_padding, max(3, int(round(tight_h * 0.22))))
    px0 = max(0, tx0 - eff_feather)
    py0 = max(0, ty0 - eff_feather)
    px1 = min(img_w, tx1 + eff_feather)
    py1 = min(img_h, ty1 + eff_feather)

    # Clamp feather borders away from separated adjacent icons/symbols (e.g. left clock icon)
    fg_luma = 0.299 * primary_fg[0] + 0.587 * primary_fg[1] + 0.114 * primary_fg[2]
    bg_luma = 0.299 * primary_bg[0] + 0.587 * primary_bg[1] + 0.114 * primary_bg[2]
    thresh_delta = max(14.0, abs(fg_luma - bg_luma) * 0.30)
    bg_bgr_f = np.array([primary_bg[2], primary_bg[1], primary_bg[0]], dtype=np.float32)
    if px0 < ix0 and iy1 > iy0:
        guard_strip = work_bgr[iy0:iy1, px0:ix0].astype(np.float32)
        if guard_strip.size > 0:
            guard_cols = np.sum(np.max(np.abs(guard_strip - bg_bgr_f), axis=2) >= thresh_delta, axis=0) >= 2
            has_gap = False
            for rc in range(len(guard_cols) - 1, -1, -1):
                if not guard_cols[rc]:
                    has_gap = True
                elif has_gap:
                    px0 = min(tx0, px0 + rc + 1)
                    break
    if px1 > ix1 and iy1 > iy0:
        guard_strip_r = work_bgr[iy0:iy1, ix1:px1].astype(np.float32)
        if guard_strip_r.size > 0:
            guard_cols_r = np.sum(np.max(np.abs(guard_strip_r - bg_bgr_f), axis=2) >= thresh_delta, axis=0) >= 2
            has_gap = False
            for rc in range(len(guard_cols_r)):
                if not guard_cols_r[rc]:
                    has_gap = True
                elif has_gap:
                    px1 = max(tx1, ix1 + rc)
                    break

    patch_w = px1 - px0
    patch_h = py1 - py0

    # 3x context window (`65612.TE`) so Telea / Navier-Stokes sample ample surrounding texture
    ctx_w = min(img_w, max(256, tight_w * 3))
    ctx_h = min(img_h, max(256, tight_h * 3))
    ctx_cx = (tx0 + tx1) // 2
    ctx_cy = (ty0 + ty1) // 2
    cx0 = max(0, min(img_w - ctx_w, ctx_cx - ctx_w // 2))
    cy0 = max(0, min(img_h - ctx_h, ctx_cy - ctx_h // 2))
    cx1 = min(img_w, cx0 + ctx_w)
    cy1 = min(img_h, cy0 + ctx_h)
    ctx_crop = work_bgr[cy0:cy1, cx0:cx1]

    # Build masks strictly clamped to the tight line bounds inside context window
    rel_tx0, rel_ty0 = tx0 - cx0, ty0 - cy0
    rel_tx1, rel_ty1 = tx1 - cx0, ty1 - cy0

    stroke_mask = np.zeros(ctx_crop.shape[:2], dtype=np.uint8)
    kernel = np.ones((3, 3), dtype=np.uint8)
    dilated_strokes = cv2.dilate(otsu_tight, kernel, iterations=2)
    stroke_mask[rel_ty0:rel_ty1, rel_tx0:rel_tx1] = dilated_strokes

    full_mask = np.zeros(ctx_crop.shape[:2], dtype=np.uint8)
    full_mask[rel_ty0:rel_ty1, rel_tx0:rel_tx1] = 255

    def slice_patch(ctx_result: np.ndarray) -> np.ndarray:
        return ctx_result[py0 - cy0 : py1 - cy0, px0 - cx0 : px1 - cx0]

    stroke_telea_ctx = cv2.inpaint(ctx_crop, stroke_mask, 3, cv2.INPAINT_TELEA)
    full_telea_ctx = cv2.inpaint(ctx_crop, full_mask, 3, cv2.INPAINT_TELEA)
    navier_stokes_ctx = cv2.inpaint(ctx_crop, stroke_mask, 3, cv2.INPAINT_NS)

    bg_bgr = np.array([primary_bg[2], primary_bg[1], primary_bg[0]], dtype=np.uint8)
    solid_patch = np.full((patch_h, patch_w, 3), bg_bgr, dtype=np.uint8)
    original_patch = work_bgr[py0:py1, px0:px1]

    candidates = {
        "solid_fill": _encode_png_data_url(solid_patch),
        "stroke_telea": _encode_png_data_url(slice_patch(stroke_telea_ctx)),
        "full_telea": _encode_png_data_url(slice_patch(full_telea_ctx)),
        "navier_stokes": _encode_png_data_url(slice_patch(navier_stokes_ctx)),
    }

    recommended = "solid_fill" if is_simple_bg else "stroke_telea"

    return {
        "inkBounds": {
            "x": ix0,
            "y": iy0,
            "width": ink_w,
            "height": ink_h,
        },
        "tightBounds": {
            "x": tx0,
            "y": ty0,
            "width": tight_w,
            "height": tight_h,
        },
        "patchRect": {
            "x": px0,
            "y": py0,
            "width": patch_w,
            "height": patch_h,
            "innerLeft": tx0 - px0,
            "innerTop": ty0 - py0,
            "innerWidth": tight_w,
            "innerHeight": tight_h,
            "featherPadding": eff_feather,
            "angle": round(angle, 2) if use_rot else 0.0,
        },
        "otsuThreshold": round(otsu_thresh, 1),
        "isSimpleBg": is_simple_bg,
        "bgStd": round(bg_std, 2),
        "inkDensity": ink_density,
        "inferredFontSize": inferred_size,
        "inferredFontWeight": inferred_weight,
        "inferredWeightNumeric": inferred_weight_num,
        "fgColors": fg_colors,
        "bgColors": bg_colors,
        "contrastRatio": contrast,
        "recommendedMode": recommended,
        "originalCrop": _encode_png_data_url(original_patch),
        "candidates": candidates,
    }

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
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from rapidocr_onnxruntime import RapidOCR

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

    col_ink = np.any(mask > 0, axis=0)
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

    space_thresh = max(4.0, gh * 0.22)
    space_centers = [
        (r[0], r[1], r[2], x0 + (r[0] + r[1]) / 2.0)
        for r in zero_runs
        if r[2] >= space_thresh
    ]
    if not space_centers or len(char_centers) < 2:
        return "".join(fixed_chars).strip() or raw_text, cap_h, low_h

    c_dists = [
        max(1.0, char_centers[i + 1] - char_centers[i])
        for i in range(len(char_centers) - 1)
    ]
    base_advance = float(np.percentile(c_dists, 40))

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
        # Tabular digits like '15' or '11' have wide right sidebearings without wider advance
        if ch_a.isdigit() and ch_b.isdigit():
            is_space = gap_w >= gh * 0.34 and c_dist >= base_advance * 1.38
        elif ch_a in "·•" or ch_b in "·•":
            is_space = gap_w >= max(4.0, gh * 0.24)
        else:
            is_space = (
                (gap_w >= max(4.0, gh * 0.24) and c_dist >= base_advance * 1.18)
                or gap_w >= gh * 0.36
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


def detect_text_regions(img_bgr: np.ndarray) -> list[dict[str, Any]]:
    """Run local RapidOCR and normalize detections to PhoText region polygons."""
    ocr = get_ocr_engine()
    result, _ = ocr(img_bgr, return_word_box=True)
    if not result:
        return []

    regions: list[dict[str, Any]] = []
    for idx, item in enumerate(result):
        pts, raw_text, score = item[0], str(item[1]).strip(), float(item[2])
        if not raw_text:
            continue
        word_boxes = item[3] if len(item) > 3 else None
        word_chars = item[4] if len(item) > 4 else None

        xs = [float(p[0]) for p in pts]
        ys = [float(p[1]) for p in pts]
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)

        dx = pts[1][0] - pts[0][0]
        dy = pts[1][1] - pts[0][1]
        angle = math.degrees(math.atan2(dy, dx))
        if abs(angle) < 2.5:
            angle = 0.0

        text, cap_h, low_h = _refine_line_from_otsu(
            img_bgr, pts, raw_text, word_boxes, word_chars, angle
        )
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

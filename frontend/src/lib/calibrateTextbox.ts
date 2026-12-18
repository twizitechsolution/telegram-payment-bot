import { Textbox } from "fabric";
import type { FontWeightNumeric } from "./types";

export interface InkBounds {
  left: number;
  top: number;
  width: number;
  height: number;
  density: number;
}

export interface CalibratedPlacement {
  fontFamily: string;
  fontSize: number;
  fontWeight: FontWeightNumeric;
  charSpacing: number;
  left: number;
  top: number;
  width: number;
}

// Keep automatic font detection restricted to consistent neutral sans faces so
// font design never flips unpredictably into serifs or monospace.
const SANS_CANDIDATE_FONTS = ["Roboto", "Arial", "Public Sans"];

let robotoLoadPromise: Promise<void> | null = null;

/** Register self-hosted variable Roboto in document.fonts for canvas rendering. */
export function ensureRobotoLoaded(): Promise<void> {
  if (typeof window === "undefined" || typeof FontFace === "undefined") {
    return Promise.resolve();
  }
  if (robotoLoadPromise) return robotoLoadPromise;

  robotoLoadPromise = (async () => {
    const subsets: Array<{ url: string; unicodeRange: string }> = [
      {
        url: "/fonts/roboto-latin-ext.woff2",
        unicodeRange:
          "U+0100-02BA, U+02BD-02C5, U+02C7-02CC, U+02CE-02D7, U+02DD-02FF, U+20A0-20AB, U+20AD-20C4",
      },
      {
        url: "/fonts/roboto-latin.woff2",
        unicodeRange:
          "U+0000-00FF, U+0131, U+0152-0153, U+02BB-02BC, U+02C6, U+02DA, U+02DC, U+2000-206F, U+20AC, U+2122, U+2212, U+FEFF, U+FFFD",
      },
    ];
    for (const sub of subsets) {
      try {
        const face = new FontFace("Roboto", `url(${sub.url})`, {
          style: "normal",
          weight: "100 900",
          display: "swap",
          unicodeRange: sub.unicodeRange,
        });
        const loaded = await face.load();
        document.fonts.add(loaded);
      } catch {
        // Non-fatal if font file fails to load
      }
    }
    await document.fonts.ready;
  })();

  return robotoLoadPromise;
}

/** Scan alpha channel of rendered canvas pixels to find tight ink bounds & ink density. */
export function scanInkBoundsFromPixels(
  data: Uint8ClampedArray,
  width: number,
  height: number,
  alphaThreshold = 64
): InkBounds | null {
  let minX = width;
  let minY = height;
  let maxX = -1;
  let maxY = -1;
  let opaqueCount = 0;

  for (let y = 0; y < height; y++) {
    const rowOffset = y * width * 4;
    for (let x = 0; x < width; x++) {
      const a = data[rowOffset + x * 4 + 3];
      if (a >= alphaThreshold) {
        if (x < minX) minX = x;
        if (x > maxX) maxX = x;
        if (y < minY) minY = y;
        if (y > maxY) maxY = y;
        if (a >= 128) opaqueCount += 1;
      }
    }
  }

  if (maxX < minX || maxY < minY) {
    return null;
  }
  const bw = maxX - minX + 1;
  const bh = maxY - minY + 1;
  return {
    left: minX,
    top: minY,
    width: bw,
    height: bh,
    density: opaqueCount / Math.max(1, bw * bh),
  };
}

/** Compute Fabric charSpacing (em * 1000) to match original text width without distorting glyphs. */
export function computeCalibratedCharSpacing(
  text: string,
  targetWidth: number,
  renderedWidth: number,
  fontSize: number
): number {
  const clean = text.trim();
  if (clean.length < 3 || clean.includes("\n") || targetWidth <= 0 || fontSize <= 0) {
    return 0;
  }
  const relDiff = Math.abs(targetWidth - renderedWidth) / targetWidth;
  if (relDiff > 0.10) {
    return 0;
  }
  const delta = targetWidth - renderedWidth;
  const rawSpacing = (delta / ((clean.length - 1) * fontSize)) * 1000;
  return Math.max(-20, Math.min(35, Math.round(rawSpacing)));
}

/**
 * Keep original left/width untouched when text fits; when extra characters are typed,
 * expand horizontally within [4, maxImageWidth - 4] following box alignment without altering fontSize.
 */
export function computeSymmetricExpandedBox(
  origLeft: number,
  origWidth: number,
  neededWidth: number,
  maxImageWidth: number,
  textAlign: "left" | "center" | "right" = "left"
): { left: number; width: number } {
  if (neededWidth <= origWidth) {
    return { left: origLeft, width: origWidth };
  }
  const margin = 4;
  const maxAllowedWidth = Math.max(origWidth, maxImageWidth - margin * 2);
  const clampedWidth = Math.min(neededWidth, maxAllowedWidth);
  const extra = clampedWidth - origWidth;

  let nextLeft = origLeft;
  if (textAlign === "center") {
    nextLeft = origLeft - extra / 2;
  } else if (textAlign === "right") {
    nextLeft = origLeft - extra;
  }
  if (nextLeft < margin) {
    nextLeft = margin;
  }
  if (nextLeft + clampedWidth > maxImageWidth - margin) {
    nextLeft = Math.max(margin, maxImageWidth - margin - clampedWidth);
  }
  return {
    left: Number(nextLeft.toFixed(1)),
    width: Math.ceil(clampedWidth),
  };
}

function measureProbeInkBounds(
  text: string,
  opts: {
    fontFamily: string;
    fontSize: number;
    fontWeight: FontWeightNumeric;
    charSpacing: number;
  }
): { bounds: InkBounds; calcWidth: number } | null {
  const probe = new Textbox(text, {
    left: 0,
    top: 0,
    width: 10000,
    padding: 0,
    fill: "#111827",
    fontFamily: opts.fontFamily,
    fontSize: opts.fontSize,
    fontWeight: opts.fontWeight,
    charSpacing: opts.charSpacing,
    splitByGrapheme: false,
  });
  probe.initDimensions();
  const calcWidth = Math.ceil(probe.calcTextWidth());
  probe.set("width", Math.max(8, calcWidth + 8));
  probe.initDimensions();

  const el = probe.toCanvasElement({ multiplier: 1 });
  const ctx = el.getContext("2d", { willReadFrequently: true });
  if (!ctx) return null;

  const imgData = ctx.getImageData(0, 0, el.width, el.height);
  const bounds = scanInkBoundsFromPixels(imgData.data, el.width, el.height);
  if (!bounds) return null;
  return { bounds, calcWidth };
}

/**
 * Calibrate fontFamily, fontWeight (400..700), exact pixel fontSize, charSpacing, and
 * left/top origin against unpadded original inkBounds, while locking sibling paragraph
 * lines to the same fontFamily and fontSize so edits stay visually identical.
 */
export function calibrateTextboxPlacement(params: {
  text: string;
  inkBounds: { x: number; y: number; width: number; height: number };
  initialFontSize: number;
  initialWeightNumeric: number;
  capHeight?: number;
  targetInkDensity?: number;
  lockedFontFamily?: string;
  siblingParagraphSize?: number;
}): CalibratedPlacement {
  const {
    text,
    inkBounds,
    initialFontSize,
    initialWeightNumeric,
    capHeight,
    lockedFontFamily,
    siblingParagraphSize,
  } = params;
  const cleanText = text || " ";

  // Trust backend geometric continuous stroke-width weight (400/600/700);
  // never let JPEG-blurred Otsu pixel density artificially darken Regular strokes.
  const bestWeight: FontWeightNumeric =
    initialWeightNumeric >= 650
      ? "700"
      : initialWeightNumeric >= 550
        ? "600"
        : initialWeightNumeric >= 450
          ? "500"
          : "400";

  // Lock fontFamily once determined for the document so sibling lines never switch design
  let bestFont = lockedFontFamily ?? "Roboto";
  let bestSize = Math.max(8, initialFontSize);

  const heightRefText = capHeight && capHeight > 6 ? "H" : cleanText;
  const heightTarget = capHeight && capHeight > 6 ? capHeight : inkBounds.height;

  if (!lockedFontFamily) {
    let bestErr = Number.POSITIVE_INFINITY;
    for (const fontFamily of SANS_CANDIDATE_FONTS) {
      let curSize = Math.max(8, initialFontSize);
      const p1 = measureProbeInkBounds(heightRefText, {
        fontFamily,
        fontSize: curSize,
        fontWeight: bestWeight,
        charSpacing: 0,
      });
      if (!p1 || p1.bounds.height <= 0) continue;

      curSize = Math.max(
        8,
        Number((curSize * (heightTarget / p1.bounds.height)).toFixed(1))
      );
      const p2 = measureProbeInkBounds(cleanText, {
        fontFamily,
        fontSize: curSize,
        fontWeight: bestWeight,
        charSpacing: 0,
      });
      if (!p2 || p2.bounds.height <= 0) continue;

      const widthErr =
        Math.abs(p2.bounds.width - inkBounds.width) /
        Math.max(1, inkBounds.width);
      const tieBias = fontFamily === "Roboto" ? -0.02 : fontFamily === "Arial" ? -0.008 : 0;
      if (widthErr + tieBias < bestErr) {
        bestErr = widthErr + tieBias;
        bestFont = fontFamily;
        bestSize = curSize;
      }
    }
  }

  // Calibrate fontSize against pure capHeight when available (avoids comma/paren/descender drift)
  const h1 = measureProbeInkBounds(heightRefText, {
    fontFamily: bestFont,
    fontSize: bestSize,
    fontWeight: bestWeight,
    charSpacing: 0,
  });
  if (h1 && h1.bounds.height > 0) {
    bestSize = Math.max(
      8,
      Number((bestSize * (heightTarget / h1.bounds.height)).toFixed(1))
    );
    const h2 = measureProbeInkBounds(heightRefText, {
      fontFamily: bestFont,
      fontSize: bestSize,
      fontWeight: bestWeight,
      charSpacing: 0,
    });
    if (h2 && Math.abs(h2.bounds.height - heightTarget) > 0.6) {
      bestSize = Math.max(
        8,
        Number((bestSize * (heightTarget / h2.bounds.height)).toFixed(1))
      );
    }
  }

  // Lock sibling paragraph lines to identical fontSize regardless of click order
  if (
    siblingParagraphSize &&
    Math.abs(bestSize - siblingParagraphSize) <= 4.5
  ) {
    bestSize = siblingParagraphSize;
  }

  const beforeSpacing = measureProbeInkBounds(cleanText, {
    fontFamily: bestFont,
    fontSize: bestSize,
    fontWeight: bestWeight,
    charSpacing: 0,
  });

  const charSpacing = beforeSpacing
    ? computeCalibratedCharSpacing(
        cleanText,
        inkBounds.width,
        beforeSpacing.bounds.width,
        bestSize
      )
    : 0;

  const finalProbe = measureProbeInkBounds(cleanText, {
    fontFamily: bestFont,
    fontSize: bestSize,
    fontWeight: bestWeight,
    charSpacing,
  });

  if (!finalProbe) {
    return {
      fontFamily: bestFont,
      fontSize: bestSize,
      fontWeight: bestWeight,
      charSpacing,
      left: inkBounds.x,
      top: inkBounds.y,
      width: Math.max(24, inkBounds.width + 12),
    };
  }

  return {
    fontFamily: bestFont,
    fontSize: bestSize,
    fontWeight: bestWeight,
    charSpacing,
    left: Number((inkBounds.x - finalProbe.bounds.left).toFixed(1)),
    top: Number((inkBounds.y - finalProbe.bounds.top).toFixed(1)),
    width: Math.max(inkBounds.width + 12, finalProbe.calcWidth + 12),
  };
}

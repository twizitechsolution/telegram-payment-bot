import type { CleanupMode, PatchRect } from "./types";

/**
 * Pure alpha falloff calculation matching PhoText's `GradientTransparent` (`tg`) filter.
 * Pixels inside the tight inner box remain fully opaque (255); pixels in the feather border
 * fade linearly to 0 based on Euclidean distance to the nearest inner edge.
 */
export function computeFeatherAlpha(
  x: number,
  y: number,
  innerLeft: number,
  innerTop: number,
  innerWidth: number,
  innerHeight: number,
  padding: number
): number {
  const innerRight = innerLeft + Math.max(1, innerWidth) - 1;
  const innerBottom = innerTop + Math.max(1, innerHeight) - 1;
  if (x >= innerLeft && x <= innerRight && y >= innerTop && y <= innerBottom) {
    return 255;
  }
  if (padding <= 0) {
    return 0;
  }
  const cx = Math.max(innerLeft, Math.min(x, innerRight));
  const cy = Math.max(innerTop, Math.min(y, innerBottom));
  const dist = Math.hypot(x - cx, y - cy);
  if (dist >= padding) {
    return 0;
  }
  return Math.round((1 - dist / padding) * 255);
}

function loadImage(src: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.crossOrigin = "anonymous";
    img.onload = () => resolve(img);
    img.onerror = (err) => reject(err);
    img.src = src;
  });
}

export async function applyFeatherMask(
  dataUrl: string,
  rect: PatchRect
): Promise<string> {
  const img = await loadImage(dataUrl);
  const canvas = document.createElement("canvas");
  canvas.width = img.width;
  canvas.height = img.height;
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  if (!ctx) return dataUrl;

  ctx.drawImage(img, 0, 0);
  const imageData = ctx.getImageData(0, 0, img.width, img.height);
  const data = imageData.data;

  for (let y = 0; y < img.height; y++) {
    for (let x = 0; x < img.width; x++) {
      const alpha = computeFeatherAlpha(
        x,
        y,
        rect.innerLeft,
        rect.innerTop,
        rect.innerWidth,
        rect.innerHeight,
        rect.featherPadding
      );
      if (alpha < 255) {
        data[(y * img.width + x) * 4 + 3] = alpha;
      }
    }
  }

  ctx.putImageData(imageData, 0, 0);
  return canvas.toDataURL("image/png");
}

export async function featherAllCandidates(
  candidates: Record<CleanupMode, string>,
  rect: PatchRect
): Promise<Record<CleanupMode, string>> {
  const entries = await Promise.all(
    (Object.keys(candidates) as CleanupMode[]).map(async (mode) => {
      const feathered = await applyFeatherMask(candidates[mode], rect);
      return [mode, feathered] as const;
    })
  );
  return Object.fromEntries(entries) as Record<CleanupMode, string>;
}

const DEFAULT_FONT_LIST = [
  "Roboto",
  "Public Sans",
  "Arial",
  "Helvetica Neue",
  "Segoe UI",
  "Georgia",
  "Times New Roman",
  "Trebuchet MS",
  "Verdana",
  "JetBrains Mono",
  "Courier New",
];

/**
 * Query local fonts via Local Font Access API when permitted, falling back cleanly
 * to standard system and self-hosted workspace fonts.
 */
export async function getAvailableFonts(): Promise<string[]> {
  const set = new Set<string>(DEFAULT_FONT_LIST);
  try {
    const navWindow = window as unknown as {
      queryLocalFonts?: () => Promise<Array<{ family: string }>>;
    };
    if (typeof navWindow.queryLocalFonts === "function") {
      const fonts = await navWindow.queryLocalFonts();
      for (const f of fonts) {
        if (f.family && set.size < 80) {
          set.add(f.family);
        }
      }
    }
  } catch {
    // Permission declined or unsupported browser — keep curated defaults.
  }
  return Array.from(set);
}

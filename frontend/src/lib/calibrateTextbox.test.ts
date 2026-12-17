import assert from "node:assert/strict";
import test from "node:test";
import {
  computeCalibratedCharSpacing,
  computeSymmetricExpandedBox,
  scanInkBoundsFromPixels,
} from "./calibrateTextbox.ts";

test("scanInkBoundsFromPixels finds exact tight glyph box and density ignoring transparent margins", () => {
  const w = 10;
  const h = 8;
  const pixels = new Uint8ClampedArray(w * h * 4);
  const setPx = (x: number, y: number, a: number) => {
    const idx = (y * w + x) * 4;
    pixels[idx + 3] = a;
  };
  setPx(2, 1, 255);
  setPx(7, 5, 220);
  setPx(0, 0, 12);

  const bounds = scanInkBoundsFromPixels(pixels, w, h);
  assert.ok(bounds);
  assert.equal(bounds.left, 2);
  assert.equal(bounds.top, 1);
  assert.equal(bounds.width, 6);
  assert.equal(bounds.height, 5);
  assert.ok(Math.abs(bounds.density - 2 / 30) < 1e-6);
});

test("computeCalibratedCharSpacing matches width deltas and clamps extreme ratios", () => {
  const spacing = computeCalibratedCharSpacing("on 15-12-26", 200, 188, 30);
  assert.equal(spacing, 35);
  assert.equal(computeCalibratedCharSpacing("on 15-12-26", 200, 210, 30), -20);
  assert.equal(computeCalibratedCharSpacing("abcdef", 200, 110, 30), 0);
});

test("computeSymmetricExpandedBox stays identical unless typed text exceeds box width", () => {
  // Fits cleanly inside original width -> exact same left & width
  assert.deepEqual(computeSymmetricExpandedBox(180, 300, 290, 817, "left"), {
    left: 180,
    width: 300,
  });

  // Left-aligned text keeps left margin locked while space exists on the right
  assert.deepEqual(computeSymmetricExpandedBox(74, 587, 700, 960, "left"), {
    left: 74,
    width: 700,
  });

  // Left-aligned text shifts left only by the amount needed to stay inside right margin
  assert.deepEqual(computeSymmetricExpandedBox(74, 587, 894, 960, "left"), {
    left: 62,
    width: 894,
  });

  // Centered text expands 50/50 left and right when room allows
  assert.deepEqual(computeSymmetricExpandedBox(180, 300, 340, 817, "center"), {
    left: 160,
    width: 340,
  });

  // Right-aligned text anchors its right edge when room allows on left
  assert.deepEqual(computeSymmetricExpandedBox(400, 200, 260, 800, "right"), {
    left: 340,
    width: 260,
  });

  // Clamps gracefully when near left edge
  assert.deepEqual(computeSymmetricExpandedBox(10, 100, 140, 817, "center"), {
    left: 4,
    width: 140,
  });
});

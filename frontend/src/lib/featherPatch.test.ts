import assert from "node:assert/strict";
import test from "node:test";
import { computeFeatherAlpha } from "./featherPatch.ts";

test("computeFeatherAlpha keeps inner box opaque and fades smoothly across padding", () => {
  // Inside inner rect (10..29, 10..19) -> fully opaque
  assert.equal(computeFeatherAlpha(10, 10, 10, 10, 20, 10, 10), 255);
  assert.equal(computeFeatherAlpha(29, 19, 10, 10, 20, 10, 10), 255);

  // 5px outside left edge with padding 10 -> ~50% alpha
  const mid = computeFeatherAlpha(5, 14, 10, 10, 20, 10, 10);
  assert.ok(mid >= 125 && mid <= 130, `Expected mid alpha ~128, got ${mid}`);

  // At or beyond padding boundary -> 0 alpha
  assert.equal(computeFeatherAlpha(0, 14, 10, 10, 20, 10, 10), 0);
  assert.equal(computeFeatherAlpha(100, 100, 10, 10, 20, 10, 10), 0);
});

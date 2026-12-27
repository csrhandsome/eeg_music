import test from "node:test";
import assert from "node:assert/strict";
import { tapTempo, arrangement } from "../src/logic/conductor.ts";

test("tap tempo rejects double hits, tolerates outliers and resets after a rest", () => {
  const taps = [];
  assert.deepEqual(
    [0, 50, 500, 1000, 1800, 2300, 5000].map((t) => tapTempo(taps, t)),
    [0, null, 120, 120, 120, 120, 0],
  );
});
test("manual tempo survives prompt length limit and pulse changes", () => {
  assert.equal(arrangement("jazz", null, null), "jazz");
  for (const pulse of [55, 80, 110]) {
    const style = arrangement("风".repeat(300), 98, pulse);
    assert.equal(style.length, 300);
    assert.match(style, /98 BPM/);
  }
});

import { Stroke } from "../src/logic/conductor.ts";
test("one downbeat per complete stroke, no jitter retriggers", () => {
  const stroke = new Stroke();
  assert.deepEqual(
    [1, 0.2, 0.5, 0.8, 0.71, 0.8, 0.3, 0.75].map((y) => stroke.sample(y)),
    [false, false, false, true, false, false, false, true],
  );
});

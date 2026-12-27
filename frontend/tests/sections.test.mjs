import { test } from "node:test";
import assert from "node:assert/strict";
import { readScore, sectionStyle } from "../src/logic/sections.ts";
test("sections accumulate, transition then settle without transition text", () => {
  const parts = ["clean guitar", "add bass", "soft pads"];
  assert.equal(sectionStyle(parts, null, null).style, parts.join(", "));
  const transition = sectionStyle(parts, 120, 95, "add bass").style;
  for (const expected of ["transition", "add bass", "soft pads", "120 BPM"])
    assert.ok(transition.includes(expected));
  assert.equal(
    sectionStyle(parts.slice(0, 1), null, null).style,
    "clean guitar",
  );
});
test("length limit keeps first and newest cues, does not mutate saved sections", () => {
  const parts = ["intro", "🌊".repeat(300), "outro"];
  for (const from of [undefined, parts[1]]) {
    const result = sectionStyle(parts, 110, 100, from);
    assert.ok(Array.from(result.style).length <= 300);
    assert.ok(
      result.style.includes("intro") &&
        result.style.includes("outro") &&
        result.shortened,
    );
  }
  assert.equal(parts[1].length, 600);
});
test("invalid or corrupted local history ignored", () => {
  for (const raw of ["{", null, '{"active":3,"sections":[]}'])
    assert.equal(readScore(raw).active, -1);
});

import { removeSection } from "../src/logic/sections.ts";
test("deleting earlier, current, later or last sections keeps selection valid", () => {
  const score = { sections: ["a", "b", "c"], active: 1 };
  for (const [i, expected] of [
    [0, "b"],
    [1, "c"],
    [2, "b"],
  ]) {
    const next = removeSection(score, i);
    assert.equal(next.sections[next.active], expected);
  }
  assert.equal(removeSection({ ...score, active: 2 }, 2).active, 1);
  assert.deepEqual(removeSection({ sections: ["a"], active: 0 }, 0), {
    sections: [],
    active: -1,
  });
});

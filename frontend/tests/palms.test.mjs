import { test } from "node:test";
import assert from "node:assert/strict";
import { splitPalms, heightFraction } from "../src/logic/palms.ts";

const hand = (x, y) => Array.from({length:21}, () => ({x,y}));
test("camera input follows mirror zones even when detector order reverses", () => {
  const a = hand(.75,.25), b = hand(.25,.75);
  a[8].y=1;
  const expected = {left:{x:.25,y:.25},right:{x:.75,y:.75}};
  assert.deepEqual(splitPalms([a,b]),expected);
  assert.deepEqual(splitPalms([b,a]),expected);
  assert.deepEqual(splitPalms([hand(.5,.1),[]]),{});
});
test("calibrated palm height rises with the note and clamps to playable range", () => {
  assert.deepEqual([0,.5,1].map(y=>heightFraction(y,.6)),[1,.5,0]);
  assert.ok(heightFraction(.4,.4)>heightFraction(.4,.8));
});

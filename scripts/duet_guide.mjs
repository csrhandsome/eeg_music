import { mkdirSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";
import {
  BLOCK_SAMPLES,
  HybridAudioEngine,
  PENTATONIC_NOTES,
  SAMPLE_RATE,
} from "../frontend/src/logic/HybridAudioEngine.ts";

// Exact timeline (milliseconds -> note name or null for release):
// 0 C4, 3 E4, 6 G4, 9 A4, 9.25 G4, 9.5 E4, 9.75 D4, 10 C4, 10.5 release,
// 13 G4, 14.5 release, 15 end.
const EVENTS = [
  [0, "C4"],
  [3000, "E4"],
  [6000, "G4"],
  [9000, "A4"],
  [9250, "G4"],
  [9500, "E4"],
  [9750, "D4"],
  [10000, "C4"],
  [10500, null],
  [13000, "G4"],
  [14500, null],
];
const DURATION_MS = 15000;
const BLOCK_MS = Math.round((BLOCK_SAMPLES / SAMPLE_RATE) * 1000);
const TOTAL_BLOCKS = DURATION_MS / BLOCK_MS;
const OUT_PATH = "runs/duet/guide.f32";

if (!Number.isInteger(TOTAL_BLOCKS)) {
  throw new Error(`Duration ${DURATION_MS}ms is not a multiple of block ${BLOCK_MS}ms`);
}

const noteFreq = new Map(PENTATONIC_NOTES.map((note) => [note.name, note.freqHz]));
for (const [, note] of EVENTS) {
  if (note !== null && !noteFreq.has(note)) {
    throw new Error(`Unknown note in duet timeline: ${note}`);
  }
}

function noteAtMs(tMs) {
  let active = null;
  for (const [eventMs, note] of EVENTS) {
    if (eventMs <= tMs) {
      active = note;
    } else {
      break;
    }
  }
  return active;
}

const engine = new HybridAudioEngine(() => ({}), () => {});
const blocks = [];
for (let k = 0; k < TOTAL_BLOCKS; k++) {
  const tMs = k * BLOCK_MS;
  const note = noteAtMs(tMs);
  engine.targetFreqHz = note === null ? null : noteFreq.get(note);
  const block = engine.generateCleanLeadBlock();
  blocks.push(Buffer.from(block.buffer, block.byteOffset, block.byteLength));
}

mkdirSync(dirname(OUT_PATH), { recursive: true });
writeFileSync(OUT_PATH, Buffer.concat(blocks));

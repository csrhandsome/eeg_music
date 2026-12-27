export function tapTempo(history: number[], now: number) {
  const gap = now - (history.at(-1) ?? -Infinity);
  if (gap < 300) return null;
  if (gap > 1500) history.length = 0;
  history.push(now);
  if (history.length > 5) history.shift();
  const intervals = history
    .slice(1)
    .map((t, i) => t - history[i])
    .sort((a, b) => a - b);
  return intervals.length
    ? Math.round(60000 / intervals[Math.floor(intervals.length / 2)])
    : 0;
}

export function arrangement(
  prompt: string,
  bpm: number | null,
  pulse: number | null,
) {
  const parts = [prompt.trim() || "warm ambient piano and soft strings"];
  if (bpm)
    parts.push(`4/4, ${bpm} BPM, leave space for the lead guitar, no drums`);
  if (pulse !== null)
    parts.push(
      pulse < 70
        ? "sparse soft textures"
        : pulse < 95
          ? "balanced dynamics"
          : "fuller layers, stronger accents",
    );
  const suffix = parts
    .slice(1)
    .map((part) => ", " + part)
    .join("");
  return (
    Array.from(parts[0])
      .slice(0, 300 - suffix.length)
      .join("") + suffix
  );
}

// A stroke must pass through the upper gate before crossing the lower one.
export class Stroke {
  private armed = false;
  sample(y: number) {
    if (y < 0.32) this.armed = true;
    if (!this.armed || y < 0.72) return false;
    this.armed = false;
    return true;
  }
}

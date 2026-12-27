import { arrangement } from "./conductor.ts";

export type Section = { name: string; text: string; created: number };
export type Score = { sections: Section[]; active: number };
export const storageKey = "eeg_music_sections_v1";

export function readScore(raw: string | null): Score {
  try {
    const saved = JSON.parse(raw || "null");
    if (
      Array.isArray(saved?.sections) &&
      saved.sections.every(
        (s: Section) =>
          typeof s?.name === "string" &&
          typeof s.text === "string" &&
          s.text.trim() &&
          Number.isFinite(s.created),
      ) &&
      Number.isInteger(saved.active) &&
      saved.sections[saved.active]
    )
      return saved;
  } catch {
    /* Ignore malformed browser storage. */
  }
  return { sections: [], active: -1 };
}

const length = (s: string) => Array.from(s).length;
const clip = (s: string, n: number) =>
  length(s) <= n
    ? s
    : Array.from(s)
        .slice(0, n - 1)
        .join("") + "…";

// Preserve the original musical identity and the latest instruction first.
// The server accepts at most 300 code points including performance hints.
export function sectionStyle(
  parts: string[],
  bpm: number | null,
  pulse: number | null,
  from?: string,
) {
  const limit = 300 - length(arrangement("x", bpm, pulse)) + 1;
  const base = parts[0];
  const last = parts.at(-1)!;
  let prompt = parts.join(", ");
  if (from !== undefined) {
    const prefix = "Smoothly transition from ",
      middle = " into ",
      end = ", keep playing, no restart";
    const budget = limit - length(prefix + middle + end);
    const old = clip(from, Math.floor(budget * 0.34));
    const target =
      parts.length === 1 || length(prompt) <= budget - length(old)
        ? prompt
        : clip(base, Math.floor(budget * 0.23)) + ", " + last;
    prompt = prefix + old + middle + clip(target, budget - length(old)) + end;
  } else if (length(prompt) > limit) {
    if (parts.length === 1) prompt = clip(base, limit);
    else {
      const anchor = clip(
        base,
        Math.min(
          Math.floor(limit * 0.45),
          Math.max(36, limit - length(last) - 2),
        ),
      );
      const recent = [clip(last, limit - length(anchor) - 2)];
      for (let i = parts.length - 2; i > 0; i--) {
        if (length([anchor, parts[i], ...recent].join(", ")) > limit) break;
        recent.unshift(parts[i]);
      }
      prompt = [anchor, ...recent].join(", ");
    }
  }
  return {
    style: arrangement(prompt, bpm, pulse),
    shortened: length(parts.join(", ")) > limit,
  };
}

export function removeSection(score: Score, index: number): Score {
  const sections = score.sections.filter((_, i) => i !== index);
  const active =
    score.active > index
      ? score.active - 1
      : Math.min(score.active, sections.length - 1);
  return { sections, active };
}

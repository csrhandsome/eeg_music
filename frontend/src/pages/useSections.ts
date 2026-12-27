import { useState } from "react";
import {
  readScore,
  removeSection,
  storageKey,
  sectionStyle,
  type Score,
} from "../logic/sections";
import { BLOCK_DURATION_S } from "../logic/HybridAudioEngine";

export function useSections(
  initial: string,
  tempo: number | null,
  pulse: number | null,
  running: boolean,
  sent: number,
) {
  const [score, setScore] = useState(() => {
    try {
      return readScore(localStorage.getItem(storageKey));
    } catch {
      return readScore(null);
    }
  });
  const { sections, active } = score;
  const [draft, setDraft] = useState(sections.length ? "" : initial);
  const [name, setName] = useState("");
  const [warning, setWarning] = useState("");
  const [bridge, setBridge] = useState<{ from: string; until: number } | null>(
    null,
  );
  const transitioning = running && bridge !== null && sent < bridge.until;
  const parts = sections.length
    ? sections.slice(0, active + 1).map((s) => s.text)
    : [draft.trim() || initial];
  const output = sectionStyle(
    parts,
    tempo,
    pulse,
    transitioning ? bridge.from : undefined,
  );
  function save(next: Score) {
    setScore(next);
    try {
      localStorage.setItem(storageKey, JSON.stringify(next));
      setWarning("");
    } catch {
      setWarning("浏览器无法保存，乐段只在本页保留。");
    }
  }
  function switchTo(index: number, list = sections) {
    if (!list[index]) return;
    if (running && sections[active] && index !== active) {
      const beats = 240 / (tempo ?? 96);
      setBridge({
        from: sections[active].text,
        until: sent + Math.ceil(beats / BLOCK_DURATION_S),
      });
    } else setBridge(null);
    save({ sections: list, active: index });
  }
  function append() {
    if (!draft.trim()) return;
    const entry = {
      name:
        name.trim() ||
        (sections.length ? "乐段 " + (sections.length + 1) : "引子"),
      text: draft.trim(),
      created: Date.now(),
    };
    switchTo(sections.length, [...sections, entry]);
    setName("");
    setDraft("");
  }
  function prepare() {
    setBridge(null);
    if (!sections.length) {
      if (!draft.trim()) return false;
      append();
    }
    return true;
  }
  function remove(index: number) {
    const part = sections[index];
    if (!part || (running && sections.length === 1)) return;
    if (
      !window.confirm(`删除第 ${index + 1} 段「${part.name}」？\n${part.text}`)
    )
      return;
    const next = removeSection(score, index);
    setBridge(null);
    save(next);
    if (!next.sections.length && !draft.trim()) setDraft(initial);
  }
  function reset() {
    if (!window.confirm("清空本机保存的全部乐段，开始新曲？")) return;
    save({ sections: [], active: -1 });
    setBridge(null);
    setName("");
    setDraft(initial);
  }
  return {
    ...output,
    sections,
    active,
    transitioning,
    warning,
    draft,
    setDraft,
    name,
    setName,
    switchTo,
    append,
    remove,
    prepare,
    reset,
  };
}

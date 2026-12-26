"""Build an offline, single-file performer A/B player from existing browser_follow audio."""

from __future__ import annotations

import base64
import io
import json
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SOURCE_DIR = ROOT / "runs/browser_follow"
OUT_PATH = SOURCE_DIR / "ab.html"

SAMPLE_RATE = 48000
NOTES = ("C4", "E4", "G4", "A4", "C4")
NOTE_DURATION_S = 3.0
EXPECTED_FRAMES = int(SAMPLE_RATE * NOTE_DURATION_S * len(NOTES))
VARIANTS = ("old", "strong")
SEEDS = (0, 1)

GUIDE_GAIN = 1.0
AI_GAIN = 1.0
PEAK_CEILING = 0.95


def rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(x, dtype=np.float64))))


def read_wav_stereo(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as wf:
        params = (wf.getframerate(), wf.getnchannels(), wf.getsampwidth())
        if params != (SAMPLE_RATE, 2, 2):
            raise ValueError(f"{path}: expected (48000Hz, 2ch, 16-bit), got {params}")
        frames = wf.getnframes()
        raw = wf.readframes(frames)
    data = np.frombuffer(raw, dtype="<i2").astype(np.float64).reshape(frames, 2) / 32768.0
    if not np.all(np.isfinite(data)):
        raise ValueError(f"{path}: non-finite samples")
    return data


def read_f32_mono(path: Path) -> np.ndarray:
    raw = path.read_bytes()
    if len(raw) % 4 != 0:
        raise ValueError(f"{path}: byte length is not a multiple of 4")
    data = np.frombuffer(raw, dtype="<f4").astype(np.float64)
    if not np.all(np.isfinite(data)):
        raise ValueError(f"{path}: non-finite samples")
    return data


def encode_wav_b64(samples: np.ndarray, channels: int) -> str:
    clipped = np.clip(samples, -1.0, 1.0)
    pcm = np.rint(clipped * 32767.0).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(pcm.tobytes())
    return base64.b64encode(buf.getvalue()).decode("ascii")


def prepare_audio(source_dir: Path) -> tuple[dict[str, str], dict]:
    guide_path = source_dir / "guide.f32"
    guide = read_f32_mono(guide_path)
    if guide.shape != (EXPECTED_FRAMES,):
        raise ValueError(f"{guide_path}: expected {EXPECTED_FRAMES} samples, got {guide.shape[0]}")
    guide_rms = rms(guide)
    if guide_rms <= 0.0:
        raise ValueError(f"{guide_path}: silent guide")

    stem_keys = [f"{v}_{s}" for v in VARIANTS for s in SEEDS]
    raw_stems: dict[str, np.ndarray] = {}
    raw_rms: dict[str, float] = {}
    for key in stem_keys:
        path = source_dir / f"{key}.wav"
        data = read_wav_stereo(path)
        if data.shape != (EXPECTED_FRAMES, 2):
            raise ValueError(f"{path}: expected ({EXPECTED_FRAMES}, 2), got {data.shape}")
        level = rms(data)
        if level <= 0.0:
            raise ValueError(f"{path}: silent stem")
        raw_stems[key] = data
        raw_rms[key] = level

    target_ai_rms = float(np.mean(list(raw_rms.values())))
    norm_stems = {k: v * (target_ai_rms / raw_rms[k]) for k, v in raw_stems.items()}
    lead_stereo = np.column_stack((guide, guide))

    mixed_lead = lead_stereo * GUIDE_GAIN
    mixed_stems = {k: v * AI_GAIN for k, v in norm_stems.items()}
    mixes = {k: mixed_lead + v for k, v in mixed_stems.items()}

    max_peak = max(
        float(np.max(np.abs(mixed_lead))),
        *(float(np.max(np.abs(v))) for v in mixed_stems.values()),
        *(float(np.max(np.abs(v))) for v in mixes.values()),
    )
    common_scale = min(1.0, PEAK_CEILING / max_peak)

    guide_scaled = guide * GUIDE_GAIN * common_scale
    stems_scaled = {k: v * common_scale for k, v in mixed_stems.items()}
    mixes_scaled = {k: v * common_scale for k, v in mixes.items()}

    audio_b64 = {"guide": encode_wav_b64(guide_scaled, channels=1)}
    for key, data in stems_scaled.items():
        audio_b64[key] = encode_wav_b64(data, channels=2)

    final_peak = max(
        float(np.max(np.abs(guide_scaled))),
        *(float(np.max(np.abs(v))) for v in stems_scaled.values()),
        *(float(np.max(np.abs(v))) for v in mixes_scaled.values()),
    )
    final_ai_rms = {k: rms(v) for k, v in stems_scaled.items()}
    final_lead_rms = rms(guide_scaled)
    ai_to_lead_db = float(20.0 * np.log10(target_ai_rms * AI_GAIN / (guide_rms * GUIDE_GAIN)))

    meta = {
        "sampleRate": SAMPLE_RATE,
        "duration": EXPECTED_FRAMES / SAMPLE_RATE,
        "noteDuration": NOTE_DURATION_S,
        "notes": list(NOTES),
        "rawAiRms": {k: round(v, 6) for k, v in raw_rms.items()},
        "targetAiRms": round(target_ai_rms, 6),
        "finalAiRms": {k: round(v, 6) for k, v in final_ai_rms.items()},
        "rawLeadRms": round(guide_rms, 6),
        "finalLeadRms": round(final_lead_rms, 6),
        "guideGain": GUIDE_GAIN,
        "aiGain": AI_GAIN,
        "aiToLeadDb": round(ai_to_lead_db, 2),
        "commonScale": round(common_scale, 6),
        "maxPeakBeforeScale": round(max_peak, 6),
        "maxPeakAfterScale": round(final_peak, 6),
    }
    return audio_b64, meta


HTML_TEMPLATE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>原版 / 跟奏 同步试听</title>
<style>
:root{
  --bg:#f5f4ed;
  --card:#ffffff;
  --ink:#173b35;
  --muted:#56706a;
  --line:#c8d5cf;
  --accent:#175c4e;
  --accent-soft:#e4f0ec;
  --warn:#7a5216;
  --warn-bg:#f8f0de;
}
*{box-sizing:border-box}
body{
  margin:0;
  min-height:100vh;
  padding:28px 16px 40px;
  background:var(--bg);
  color:var(--ink);
  font:15px/1.55 system-ui,-apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;
}
main{
  max-width:720px;
  margin:0 auto;
  background:var(--card);
  border:1px solid var(--line);
  border-radius:16px;
  padding:24px;
  box-shadow:0 4px 20px rgba(23,59,53,.06);
}
header{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap;margin-bottom:14px}
h1{margin:0;font-size:22px;font-weight:650;letter-spacing:.01em}
.badge{
  display:inline-block;
  padding:4px 10px;
  border-radius:999px;
  background:var(--warn-bg);
  color:var(--warn);
  font-size:12px;
  font-weight:600;
  white-space:nowrap;
}
.lead{margin:0 0 18px;color:var(--muted);font-size:13.5px}
.note-panel{
  border:1px solid var(--line);
  border-radius:12px;
  padding:16px;
  background:#fafaf6;
  margin-bottom:18px;
}
.note-head{
  display:flex;
  justify-content:space-between;
  align-items:baseline;
  margin-bottom:12px;
}
.note-current{
  font-size:38px;
  font-weight:700;
  line-height:1;
  color:var(--accent);
  font-variant-numeric:tabular-nums;
}
.note-current span{
  margin-left:10px;
  font-size:13px;
  font-weight:500;
  color:var(--muted);
}
.clock{
  font-size:15px;
  font-weight:600;
  font-variant-numeric:tabular-nums;
  color:var(--ink);
}
.note-strip{
  display:grid;
  grid-template-columns:repeat(5,1fr);
  gap:8px;
  margin-bottom:12px;
}
.note-btn{
  border:1px solid var(--line);
  border-radius:10px;
  background:#fff;
  color:var(--ink);
  padding:10px 4px;
  cursor:pointer;
  text-align:center;
  font:inherit;
  transition:background .12s,border-color .12s,color .12s;
}
.note-btn strong{display:block;font-size:16px;font-weight:650}
.note-btn small{display:block;font-size:11px;color:var(--muted);font-variant-numeric:tabular-nums}
.note-btn.active{
  background:var(--accent);
  border-color:var(--accent);
  color:#fff;
}
.note-btn.active small{color:#d8ece6}
.note-btn:hover:not(.active){border-color:var(--accent);background:var(--accent-soft)}
.seek{
  width:100%;
  accent-color:var(--accent);
  cursor:pointer;
  margin:0;
}
.controls{
  display:grid;
  gap:12px;
  margin-bottom:18px;
}
.row{
  display:grid;
  grid-template-columns:82px 1fr;
  align-items:center;
  gap:10px;
}
.label{
  font-size:13px;
  font-weight:600;
  color:var(--muted);
}
.seg{
  display:grid;
  grid-template-columns:1fr 1fr;
  gap:8px;
}
.seg button,.transport button{
  border:1px solid var(--line);
  border-radius:10px;
  padding:11px 14px;
  background:#fff;
  color:var(--ink);
  font:inherit;
  font-weight:600;
  cursor:pointer;
  transition:background .12s,border-color .12s,color .12s;
}
.seg button.active{
  background:var(--accent);
  border-color:var(--accent);
  color:#fff;
}
.seg button:hover:not(.active),.transport button:hover:not(:disabled){
  border-color:var(--accent);
  background:var(--accent-soft);
}
.transport{
  display:grid;
  grid-template-columns:1fr auto;
  gap:10px;
  margin-bottom:16px;
}
.transport .primary{
  background:var(--accent);
  border-color:var(--accent);
  color:#fff;
}
.transport .primary:hover:not(:disabled){background:#12493e}
button:disabled{opacity:.55;cursor:default}
button:focus-visible,input:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.status{
  min-height:20px;
  font-size:13px;
  color:var(--muted);
  margin:0 0 14px;
}
.meta{
  border-top:1px solid var(--line);
  padding-top:12px;
  font-size:12px;
  color:var(--muted);
  line-height:1.65;
  font-variant-numeric:tabular-nums;
}
.meta p{margin:0 0 4px}
.meta p:last-child{margin-bottom:0}
@media(max-width:480px){
  main{padding:18px}
  .row{grid-template-columns:1fr;gap:6px}
  .note-current{font-size:32px}
}
</style>
</head>
<body>
<main>
  <header>
    <h1>原版 / 跟奏 同步试听</h1>
    <span class="badge">仅比较生成参数 · 不含实时 EQ</span>
  </header>
  <p class="lead">站在演奏者角度：播放中可无缝切换版本、监听方式与种子，音轨保持时间同步。</p>

  <section class="note-panel" aria-label="音符与进度">
    <div class="note-head">
      <div class="note-current" id="noteDisplay">C4<span>第 1 / 5 音 · 0–3 s</span></div>
      <div class="clock" id="clockDisplay">00.0 / 15.0 s</div>
    </div>
    <div class="note-strip" id="noteStrip"></div>
    <input class="seek" id="seekBar" type="range" min="0" max="15" step="0.01" value="0" aria-label="播放进度">
  </section>

  <section class="controls" aria-label="切换控制">
    <div class="row">
      <span class="label">伴奏版本</span>
      <div class="seg" role="group" aria-label="伴奏版本">
        <button type="button" data-variant="old" class="active">原版</button>
        <button type="button" data-variant="strong">跟奏</button>
      </div>
    </div>
    <div class="row">
      <span class="label">监听方式</span>
      <div class="seg" role="group" aria-label="监听方式">
        <button type="button" data-listen="ensemble" class="active">合奏（主音+伴奏）</button>
        <button type="button" data-listen="solo">伴奏单听</button>
      </div>
    </div>
    <div class="row">
      <span class="label">种子选择</span>
      <div class="seg" role="group" aria-label="种子选择">
        <button type="button" data-seed="0" class="active">种子 0</button>
        <button type="button" data-seed="1">种子 1</button>
      </div>
    </div>
  </section>

  <div class="transport">
    <button type="button" id="playBtn" class="primary">播放</button>
    <button type="button" id="replayBtn">重播</button>
  </div>

  <p class="status" id="status" aria-live="polite">就绪。点击播放或任意音符开始。</p>

  <footer class="meta" id="metaBox"></footer>
</main>

<script>
const AUDIO_B64 = __AUDIO_JSON__;
const META = __META_JSON__;

const TRACK_KEYS = ["old_0", "old_1", "strong_0", "strong_1"];
const FADE_S = 0.018;
const START_LEAD_S = 0.025;

const state = {
  variant: "old",
  listen: "ensemble",
  seed: 0,
  playing: false,
  offset: 0,
  startedAt: 0,
  playToken: 0,
};

let ctx = null;
let buffers = null;
let decodePromise = null;
let activeNodes = null;
let rafId = null;
let scrubbing = false;

const $ = (s) => document.querySelector(s);
const noteDisplay = $("#noteDisplay");
const clockDisplay = $("#clockDisplay");
const noteStrip = $("#noteStrip");
const seekBar = $("#seekBar");
const playBtn = $("#playBtn");
const replayBtn = $("#replayBtn");
const statusEl = $("#status");
const metaBox = $("#metaBox");

seekBar.max = String(META.duration);

const noteButtons = META.notes.map((note, idx) => {
  const start = idx * META.noteDuration;
  const end = start + META.noteDuration;
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "note-btn";
  btn.innerHTML = `<strong>${note}</strong><small>${start}–${end} s</small>`;
  btn.onclick = () => seekTo(start);
  noteStrip.appendChild(btn);
  return btn;
});

metaBox.innerHTML =
  `<p>统一响度：各 AI 分轨统一至 RMS ${META.targetAiRms.toFixed(4)}；主音 RMS ${META.rawLeadRms.toFixed(4)}（相对主音 ${META.aiToLeadDb.toFixed(1)} dB）。</p>` +
  `<p>共同缩放：混合增益 ${META.guideGain}:${META.aiGain}，共同防削波缩放 ×${META.commonScale.toFixed(4)}（缩放后峰值 ${META.maxPeakAfterScale.toFixed(3)} / 0.95）。</p>` +
  `<p>快捷键：空格 播放/暂停 · R 重播 · 1/2 原版/跟奏 · M 单听/合奏 · S 切换种子</p>`;

function formatTime(t) {
  return t.toFixed(1).padStart(4, "0");
}

function clampTime(t) {
  return Math.max(0, Math.min(META.duration, t));
}

function currentPos() {
  if (!state.playing || !ctx) return state.offset;
  return clampTime(state.offset + (ctx.currentTime - state.startedAt));
}

function renderTime(t) {
  const clamped = clampTime(t);
  const idx = Math.min(
    META.notes.length - 1,
    Math.floor(clamped / META.noteDuration)
  );
  const start = idx * META.noteDuration;
  const end = start + META.noteDuration;
  noteDisplay.innerHTML =
    `${META.notes[idx]}<span>第 ${idx + 1} / ${META.notes.length} 音 · ${start}–${end} s</span>`;
  clockDisplay.textContent = `${formatTime(clamped)} / ${META.duration.toFixed(1)} s`;
  seekBar.value = clamped.toFixed(2);
  noteButtons.forEach((btn, i) => btn.classList.toggle("active", i === idx));
}

function renderButtons() {
  document.querySelectorAll("[data-variant]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.variant === state.variant);
  });
  document.querySelectorAll("[data-listen]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.listen === state.listen);
  });
  document.querySelectorAll("[data-seed]").forEach((btn) => {
    btn.classList.toggle("active", Number(btn.dataset.seed) === state.seed);
  });
  playBtn.textContent = state.playing ? "暂停" : "播放";
}

function describeSelection() {
  const v = state.variant === "old" ? "原版" : "跟奏";
  const l = state.listen === "ensemble" ? "合奏" : "伴奏单听";
  return `${v} · ${l} · 种子 ${state.seed}`;
}

function targetGains() {
  const selected = `${state.variant}_${state.seed}`;
  const gains = { guide: state.listen === "ensemble" ? 1.0 : 0.0 };
  for (const key of TRACK_KEYS) {
    gains[key] = key === selected ? 1.0 : 0.0;
  }
  return gains;
}

function base64ToArrayBuffer(b64) {
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return bytes.buffer;
}

function toStereoBuffer(audioCtx, buf) {
  if (buf.numberOfChannels === 2) return buf;
  const stereo = audioCtx.createBuffer(2, buf.length, buf.sampleRate);
  const mono = buf.getChannelData(0);
  stereo.getChannelData(0).set(mono);
  stereo.getChannelData(1).set(mono);
  return stereo;
}

async function ensureAudio() {
  if (!ctx) {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) throw new Error("浏览器不支持 Web Audio");
    ctx = new AudioCtx();
  }
  if (ctx.state === "suspended") {
    await ctx.resume();
  }
  if (buffers) return buffers;
  if (!decodePromise) {
    playBtn.disabled = true;
    replayBtn.disabled = true;
    statusEl.textContent = "正在解码本地音频…";
    decodePromise = (async () => {
      const result = {};
      for (const key of ["guide", ...TRACK_KEYS]) {
        const raw = base64ToArrayBuffer(AUDIO_B64[key]);
        const decoded = await ctx.decodeAudioData(raw);
        result[key] = toStereoBuffer(ctx, decoded);
      }
      buffers = result;
      return result;
    })();
  }
  try {
    return await decodePromise;
  } catch (err) {
    decodePromise = null;
    throw err;
  } finally {
    playBtn.disabled = false;
    replayBtn.disabled = false;
  }
}

function stopNodes() {
  if (rafId !== null) {
    cancelAnimationFrame(rafId);
    rafId = null;
  }
  if (!activeNodes) return;
  const nodes = activeNodes;
  activeNodes = null;
  for (const src of nodes.sources) {
    src.onended = null;
    try { src.stop(); } catch (_) {}
    try { src.disconnect(); } catch (_) {}
  }
  for (const key of Object.keys(nodes.gains)) {
    try { nodes.gains[key].disconnect(); } catch (_) {}
  }
  try { nodes.master.disconnect(); } catch (_) {}
}

function applyGains(immediate = false) {
  if (!activeNodes || !ctx) return;
  const targets = targetGains();
  const now = ctx.currentTime;
  for (const key of Object.keys(targets)) {
    const param = activeNodes.gains[key].gain;
    param.cancelScheduledValues(now);
    if (immediate) {
      param.setValueAtTime(targets[key], now);
    } else {
      param.setValueAtTime(param.value, now);
      param.linearRampToValueAtTime(targets[key], now + FADE_S);
    }
  }
}

function tick() {
  if (!state.playing) return;
  const pos = currentPos();
  if (!scrubbing) renderTime(pos);
  if (pos >= META.duration) {
    finishPlayback();
    return;
  }
  rafId = requestAnimationFrame(tick);
}

function finishPlayback() {
  state.playToken++;
  stopNodes();
  state.playing = false;
  state.offset = 0;
  renderTime(META.duration);
  renderButtons();
  statusEl.textContent = `播放结束（${describeSelection()}）。点击播放或重播可再听。`;
}

async function startPlayback(fromOffset = state.offset) {
  try {
    const decoded = await ensureAudio();
    const token = ++state.playToken;
    stopNodes();

    const offset = fromOffset >= META.duration ? 0 : clampTime(fromOffset);
    const startAt = ctx.currentTime + START_LEAD_S;
    const master = ctx.createGain();
    if (offset > 0) {
      master.gain.setValueAtTime(0, startAt);
      master.gain.linearRampToValueAtTime(1, startAt + 0.008);
    } else {
      master.gain.setValueAtTime(1, startAt);
    }
    master.connect(ctx.destination);

    const targets = targetGains();
    const gains = {};
    const sources = [];
    for (const key of ["guide", ...TRACK_KEYS]) {
      const gain = ctx.createGain();
      gain.gain.setValueAtTime(targets[key], startAt);
      gain.connect(master);
      const src = ctx.createBufferSource();
      src.buffer = decoded[key];
      src.connect(gain);
      src.start(startAt, offset);
      gains[key] = gain;
      sources.push(src);
    }

    sources[0].onended = () => {
      if (state.playToken === token && state.playing) {
        finishPlayback();
      }
    };

    activeNodes = { sources, gains, master };
    state.offset = offset;
    state.startedAt = startAt;
    state.playing = true;
    renderTime(offset);
    renderButtons();
    statusEl.textContent = `正在播放：${describeSelection()}`;
    rafId = requestAnimationFrame(tick);
  } catch (err) {
    state.playing = false;
    renderButtons();
    statusEl.textContent = `播放失败：${err.message || err}`;
  }
}

function pausePlayback() {
  if (!state.playing) return;
  const pos = currentPos();
  state.playToken++;
  stopNodes();
  state.playing = false;
  state.offset = pos;
  renderTime(pos);
  renderButtons();
  statusEl.textContent = `已暂停：${describeSelection()}`;
}

function seekTo(sec) {
  const next = clampTime(sec);
  if (state.playing) {
    startPlayback(next);
  } else {
    state.offset = next;
    renderTime(next);
  }
}

function switchSelection(patch) {
  Object.assign(state, patch);
  renderButtons();
  applyGains(false);
  statusEl.textContent = state.playing
    ? `正在播放：${describeSelection()}`
    : `已选择：${describeSelection()}`;
}

document.querySelectorAll("[data-variant]").forEach((btn) => {
  btn.onclick = () => switchSelection({ variant: btn.dataset.variant });
});
document.querySelectorAll("[data-listen]").forEach((btn) => {
  btn.onclick = () => switchSelection({ listen: btn.dataset.listen });
});
document.querySelectorAll("[data-seed]").forEach((btn) => {
  btn.onclick = () => switchSelection({ seed: Number(btn.dataset.seed) });
});

playBtn.onclick = () => {
  if (state.playing) pausePlayback();
  else startPlayback(state.offset);
};

replayBtn.onclick = () => startPlayback(0);

seekBar.addEventListener("input", () => {
  scrubbing = true;
  renderTime(Number(seekBar.value));
});
seekBar.addEventListener("change", () => {
  scrubbing = false;
  seekTo(Number(seekBar.value));
});

document.addEventListener("keydown", (e) => {
  if (e.target && e.target.tagName === "INPUT") return;
  if (e.code === "Space") {
    e.preventDefault();
    playBtn.click();
  } else if (e.key === "r" || e.key === "R") {
    replayBtn.click();
  } else if (e.key === "1") {
    switchSelection({ variant: "old" });
  } else if (e.key === "2") {
    switchSelection({ variant: "strong" });
  } else if (e.key === "m" || e.key === "M") {
    switchSelection({ listen: state.listen === "ensemble" ? "solo" : "ensemble" });
  } else if (e.key === "s" || e.key === "S") {
    switchSelection({ seed: state.seed === 0 ? 1 : 0 });
  }
});

renderTime(0);
renderButtons();
</script>
</body>
</html>
"""


def build_html(audio_b64: dict[str, str], meta: dict) -> str:
    return HTML_TEMPLATE.replace(
        "__AUDIO_JSON__", json.dumps(audio_b64, separators=(",", ":"))
    ).replace(
        "__META_JSON__", json.dumps(meta, ensure_ascii=False, separators=(",", ":"))
    )


def main() -> None:
    audio_b64, meta = prepare_audio(SOURCE_DIR)
    html = build_html(audio_b64, meta)
    OUT_PATH.write_text(html, encoding="utf-8")
    size_mb = OUT_PATH.stat().st_size / (1024 * 1024)
    print(f"Wrote {OUT_PATH} ({size_mb:.2f} MiB)")
    print(json.dumps(meta, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

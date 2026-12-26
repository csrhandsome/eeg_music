"""Build an offline, single-file duet A/B player from runs/duet/{before,after}_{mix,ai}.wav."""

from __future__ import annotations

import base64
import io
import json
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SOURCE_DIR = ROOT / "runs/duet"
OUT_PATH = SOURCE_DIR / "ab.html"

DURATION_S = 15.0
PEAK_CEILING = 0.95
TRACK_KEYS = ("before_mix", "after_mix", "before_ai", "after_ai")
PAIRS = {
    "mix": ("before_mix", "after_mix"),
    "ai": ("before_ai", "after_ai"),
}
SEGMENTS = [
    {"start": 0.0, "end": 3.0, "label": "C4", "short": "C4"},
    {"start": 3.0, "end": 6.0, "label": "E4", "short": "E4"},
    {"start": 6.0, "end": 9.0, "label": "G4", "short": "G4"},
    {"start": 9.0, "end": 10.5, "label": "A4 G4 E4 D4 C4 快奏", "short": "快奏"},
    {"start": 10.5, "end": 13.0, "label": "停顿", "short": "停顿"},
    {"start": 13.0, "end": 14.5, "label": "G4", "short": "G4"},
    {"start": 14.5, "end": 15.0, "label": "松手", "short": "松手"},
]


def rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(x, dtype=np.float64))))


def read_wav(path: Path) -> tuple[int, int, np.ndarray]:
    if not path.is_file():
        raise FileNotFoundError(f"missing input wav: {path}")
    with wave.open(str(path), "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        frames = wf.getnframes()
        raw = wf.readframes(frames)

    if ch not in (1, 2):
        raise ValueError(f"{path}: expected mono or stereo, got {ch}ch")
    if sw == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    elif sw == 3:
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        val = b[:, 0].astype(np.int32) | (b[:, 1].astype(np.int32) << 8) | (b[:, 2].astype(np.int32) << 16)
        val = np.where(val >= 0x800000, val - 0x1000000, val)
        data = val.astype(np.float64) / 8388608.0
    elif sw == 4:
        data = np.frombuffer(raw, dtype="<i4").astype(np.float64) / 2147483648.0
    else:
        raise ValueError(f"{path}: unsupported PCM sample width {sw * 8}-bit")

    data = data.reshape(frames, ch)
    if not np.all(np.isfinite(data)):
        raise ValueError(f"{path}: non-finite samples")
    return sr, ch, data


def encode_wav_b64(samples: np.ndarray, sample_rate: int) -> str:
    channels = samples.shape[1]
    clipped = np.clip(samples, -1.0, 1.0)
    pcm = np.rint(clipped * 32767.0).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return base64.b64encode(buf.getvalue()).decode("ascii")


def prepare_audio(source_dir: Path) -> tuple[dict[str, str], dict]:
    raw_tracks: dict[str, np.ndarray] = {}
    raw_rms: dict[str, float] = {}
    ref_spec: tuple[int, int, int] | None = None

    for key in TRACK_KEYS:
        path = source_dir / f"{key}.wav"
        sr, ch, data = read_wav(path)
        frames = data.shape[0]
        spec = (sr, ch, frames)
        if ref_spec is None:
            expected_frames = round(sr * DURATION_S)
            if abs(frames - expected_frames) > 1:
                raise ValueError(
                    f"{path}: expected ~{DURATION_S:.1f}s ({expected_frames} frames), got {frames / sr:.4f}s"
                )
            ref_spec = spec
        elif spec != ref_spec:
            raise ValueError(f"{path}: format {spec} does not match {ref_spec}")

        level = rms(data)
        if level <= 0.0:
            raise ValueError(f"{path}: silent audio")
        raw_tracks[key] = data
        raw_rms[key] = level

    assert ref_spec is not None
    sample_rate, channels, frames = ref_spec

    # Match full-track RMS within each pair (mix pair and ai pair) using one constant gain per track,
    # preserving each track's local dynamics completely.
    norm_tracks: dict[str, np.ndarray] = {}
    pair_target_rms: dict[str, float] = {}
    pair_gains: dict[str, float] = {}
    for pair_name, (k_before, k_after) in PAIRS.items():
        target = 0.5 * (raw_rms[k_before] + raw_rms[k_after])
        pair_target_rms[pair_name] = target
        for key in (k_before, k_after):
            gain = target / raw_rms[key]
            pair_gains[key] = gain
            norm_tracks[key] = raw_tracks[key] * gain

    # Apply one common anti-clipping scale across all four tracks so pair RMS equality holds exactly.
    max_peak_before = max(float(np.max(np.abs(v))) for v in norm_tracks.values())
    common_scale = min(1.0, PEAK_CEILING / max_peak_before)
    final_tracks = {k: v * common_scale for k, v in norm_tracks.items()}
    max_peak_after = max(float(np.max(np.abs(v))) for v in final_tracks.values())

    audio_b64 = {k: encode_wav_b64(v, sample_rate) for k, v in final_tracks.items()}
    final_rms = {k: rms(v) for k, v in final_tracks.items()}

    meta = {
        "sampleRate": sample_rate,
        "channels": channels,
        "duration": round(frames / sample_rate, 6),
        "segments": SEGMENTS,
        "rawRms": {k: round(v, 6) for k, v in raw_rms.items()},
        "pairTargetRms": {k: round(v, 6) for k, v in pair_target_rms.items()},
        "pairGains": {k: round(v, 6) for k, v in pair_gains.items()},
        "finalRms": {k: round(v, 6) for k, v in final_rms.items()},
        "commonScale": round(common_scale, 6),
        "maxPeakBeforeScale": round(max_peak_before, 6),
        "maxPeakAfterScale": round(max_peak_after, 6),
        "peakCeiling": PEAK_CEILING,
    }
    return audio_b64, meta


HTML_TEMPLATE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>上一版跟奏 / 新版跟奏 对比</title>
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
  max-width:740px;
  margin:0 auto;
  background:var(--card);
  border:1px solid var(--line);
  border-radius:16px;
  padding:24px;
  box-shadow:0 4px 20px rgba(23,59,53,.06);
}
header{
  display:flex;
  justify-content:space-between;
  align-items:flex-start;
  gap:12px;
  flex-wrap:wrap;
  margin-bottom:10px;
}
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
  gap:12px;
  flex-wrap:wrap;
  margin-bottom:12px;
}
.note-current{
  font-size:28px;
  font-weight:700;
  line-height:1.15;
  color:var(--accent);
}
.note-current span{
  margin-left:10px;
  font-size:13px;
  font-weight:500;
  color:var(--muted);
  font-variant-numeric:tabular-nums;
}
.clock{
  font-size:15px;
  font-weight:600;
  font-variant-numeric:tabular-nums;
  color:var(--ink);
}
.seg-bar{
  display:flex;
  height:8px;
  border-radius:999px;
  overflow:hidden;
  gap:2px;
  margin-bottom:8px;
  background:#e6ece9;
}
.seg-bar div{
  height:100%;
  background:#cfe0da;
  transition:background .12s;
}
.seg-bar div.active{background:var(--accent)}
.seg-grid{
  display:flex;
  flex-wrap:wrap;
  gap:6px;
  margin-bottom:12px;
}
.seg-btn{
  flex:1 1 auto;
  min-width:72px;
  border:1px solid var(--line);
  border-radius:10px;
  background:#fff;
  color:var(--ink);
  padding:8px 10px;
  cursor:pointer;
  text-align:center;
  font:inherit;
  transition:background .12s,border-color .12s,color .12s;
}
.seg-btn strong{display:block;font-size:13.5px;font-weight:650;line-height:1.3}
.seg-btn small{display:block;font-size:11px;color:var(--muted);font-variant-numeric:tabular-nums}
.seg-btn.active{
  background:var(--accent);
  border-color:var(--accent);
  color:#fff;
}
.seg-btn.active small{color:#d8ece6}
.seg-btn:hover:not(.active){border-color:var(--accent);background:var(--accent-soft)}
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
.label{font-size:13px;font-weight:600;color:var(--muted)}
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
  margin-bottom:14px;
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
@media(max-width:520px){
  main{padding:18px}
  .row{grid-template-columns:1fr;gap:6px}
  .note-current{font-size:22px}
}
</style>
</head>
<body>
<main>
  <header>
    <h1>上一版跟奏 / 新版跟奏</h1>
    <span class="badge">新版 = 同一 MRT3 伴奏 + 本地和声回应</span>
  </header>
  <p class="lead">伴奏单听包含本地回应，不代表模型跟音。</p>

  <section class="note-panel" aria-label="演奏段与进度">
    <div class="note-head">
      <div class="note-current" id="segDisplay">C4<span>0–3 s</span></div>
      <div class="clock" id="clockDisplay">00.0 / 15.0 s</div>
    </div>
    <div class="seg-bar" id="segBar" aria-hidden="true"></div>
    <div class="seg-grid" id="segGrid"></div>
    <input class="seek" id="seekBar" type="range" min="0" max="15" step="0.01" value="0" aria-label="播放进度">
  </section>

  <section class="controls" aria-label="切换控制">
    <div class="row">
      <span class="label">跟奏版本</span>
      <div class="seg" role="group" aria-label="跟奏版本">
        <button type="button" data-version="before" class="active">上一版跟奏</button>
        <button type="button" data-version="after">新版跟奏</button>
      </div>
    </div>
    <div class="row">
      <span class="label">监听方式</span>
      <div class="seg" role="group" aria-label="监听方式">
        <button type="button" data-listen="mix" class="active">合奏</button>
        <button type="button" data-listen="ai">伴奏单听（含本地回应）</button>
      </div>
    </div>
  </section>

  <div class="transport">
    <button type="button" id="playBtn" class="primary">播放</button>
    <button type="button" id="replayBtn">重播</button>
  </div>

  <p class="status" id="status" aria-live="polite">就绪。点击播放或任意段落开始。</p>

  <footer class="meta" id="metaBox"></footer>
</main>

<script>
const AUDIO_B64 = __AUDIO_JSON__;
const META = __META_JSON__;

const TRACK_KEYS = ["before_mix", "after_mix", "before_ai", "after_ai"];
const SWITCH_FADE_S = 0.02;
const EDGE_FADE_S = 0.01;
const START_LEAD_S = 0.025;

const state = {
  version: "before",
  listen: "mix",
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
const segDisplay = $("#segDisplay");
const clockDisplay = $("#clockDisplay");
const segBar = $("#segBar");
const segGrid = $("#segGrid");
const seekBar = $("#seekBar");
const playBtn = $("#playBtn");
const replayBtn = $("#replayBtn");
const statusEl = $("#status");
const metaBox = $("#metaBox");

seekBar.max = String(META.duration);

function fmtSec(x) {
  return Number.isInteger(x) ? String(x) : x.toFixed(1);
}

const segBarCells = [];
const segButtons = META.segments.map((seg) => {
  const cell = document.createElement("div");
  cell.style.flexGrow = String(seg.end - seg.start);
  segBar.appendChild(cell);
  segBarCells.push(cell);

  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "seg-btn";
  const span = `${fmtSec(seg.start)}–${fmtSec(seg.end)} s`;
  btn.innerHTML = `<strong>${seg.label}</strong><small>${span}</small>`;
  btn.onclick = () => seekTo(seg.start);
  segGrid.appendChild(btn);
  return btn;
});

metaBox.innerHTML =
  `<p>每对全段 RMS 匹配（保留局部动态）：合奏 ${META.finalRms.before_mix.toFixed(4)}（上一版 ×${META.pairGains.before_mix.toFixed(3)} / 新版 ×${META.pairGains.after_mix.toFixed(3)}）；伴奏单听 ${META.finalRms.before_ai.toFixed(4)}（上一版 ×${META.pairGains.before_ai.toFixed(3)} / 新版 ×${META.pairGains.after_ai.toFixed(3)}）。</p>` +
  `<p>共同防削波缩放：×${META.commonScale.toFixed(4)}（峰值 ${META.maxPeakBeforeScale.toFixed(3)} → ${META.maxPeakAfterScale.toFixed(3)} / ${META.peakCeiling}）。</p>` +
  `<p>快捷键：空格 播放/暂停 · R 重播 · 1/2 上一版/新版 · M 合奏/伴奏单听</p>`;

function formatClock(t) {
  return t.toFixed(1).padStart(4, "0");
}

function clampTime(t) {
  return Math.max(0, Math.min(META.duration, t));
}

function currentPos() {
  if (!state.playing || !ctx) return state.offset;
  return clampTime(state.offset + (ctx.currentTime - state.startedAt));
}

function findSegmentIndex(t) {
  const segs = META.segments;
  for (let i = 0; i < segs.length; i++) {
    if (t < segs[i].end || i === segs.length - 1) return i;
  }
  return segs.length - 1;
}

function renderTime(t) {
  const clamped = clampTime(t);
  const idx = findSegmentIndex(clamped);
  const seg = META.segments[idx];
  const span = `${fmtSec(seg.start)}–${fmtSec(seg.end)} s`;
  segDisplay.innerHTML = `${seg.label}<span>第 ${idx + 1} / ${META.segments.length} 段 · ${span}</span>`;
  clockDisplay.textContent = `${formatClock(clamped)} / ${META.duration.toFixed(1)} s`;
  seekBar.value = clamped.toFixed(2);
  segButtons.forEach((btn, i) => btn.classList.toggle("active", i === idx));
  segBarCells.forEach((cell, i) => cell.classList.toggle("active", i === idx));
}

function renderButtons() {
  document.querySelectorAll("[data-version]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.version === state.version);
  });
  document.querySelectorAll("[data-listen]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.listen === state.listen);
  });
  playBtn.textContent = state.playing ? "暂停" : "播放";
}

function describeSelection() {
  const v = state.version === "before" ? "上一版跟奏" : "新版跟奏";
  const l = state.listen === "mix" ? "合奏" : "伴奏单听";
  return `${v} · ${l}`;
}

function selectedKey() {
  return `${state.version}_${state.listen}`;
}

function base64ToArrayBuffer(b64) {
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return bytes.buffer;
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
      for (const key of TRACK_KEYS) {
        const raw = base64ToArrayBuffer(AUDIO_B64[key]);
        result[key] = await ctx.decodeAudioData(raw);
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

function disconnectNodes(nodes) {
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

function retireActiveNodes(fadeOut) {
  if (rafId !== null) {
    cancelAnimationFrame(rafId);
    rafId = null;
  }
  if (!activeNodes) return;
  const nodes = activeNodes;
  activeNodes = null;
  for (const src of nodes.sources) src.onended = null;
  if (fadeOut && ctx) {
    const now = ctx.currentTime;
    const param = nodes.master.gain;
    param.cancelScheduledValues(now);
    param.setValueAtTime(param.value, now);
    param.linearRampToValueAtTime(0, now + EDGE_FADE_S);
    for (const src of nodes.sources) {
      try { src.stop(now + EDGE_FADE_S + 0.005); } catch (_) {}
    }
    setTimeout(() => disconnectNodes(nodes), 50);
  } else {
    disconnectNodes(nodes);
  }
}

function applyGains() {
  if (!activeNodes || !ctx) return;
  const targetKey = selectedKey();
  const now = ctx.currentTime;
  for (const key of TRACK_KEYS) {
    const param = activeNodes.gains[key].gain;
    const target = key === targetKey ? 1.0 : 0.0;
    param.cancelScheduledValues(now);
    param.setValueAtTime(param.value, now);
    param.linearRampToValueAtTime(target, now + SWITCH_FADE_S);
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
  retireActiveNodes(false);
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
    retireActiveNodes(state.playing);

    const offset = fromOffset >= META.duration ? 0 : clampTime(fromOffset);
    const startAt = ctx.currentTime + START_LEAD_S;
    const master = ctx.createGain();
    master.gain.setValueAtTime(0, startAt);
    master.gain.linearRampToValueAtTime(1, startAt + EDGE_FADE_S);
    master.connect(ctx.destination);

    const targetKey = selectedKey();
    const gains = {};
    const sources = [];
    for (const key of TRACK_KEYS) {
      const gain = ctx.createGain();
      gain.gain.setValueAtTime(key === targetKey ? 1.0 : 0.0, startAt);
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
  retireActiveNodes(true);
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
  applyGains();
  statusEl.textContent = state.playing
    ? `正在播放：${describeSelection()}`
    : `已选择：${describeSelection()}`;
}

document.querySelectorAll("[data-version]").forEach((btn) => {
  btn.onclick = () => switchSelection({ version: btn.dataset.version });
});
document.querySelectorAll("[data-listen]").forEach((btn) => {
  btn.onclick = () => switchSelection({ listen: btn.dataset.listen });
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
    switchSelection({ version: "before" });
  } else if (e.key === "2") {
    switchSelection({ version: "after" });
  } else if (e.key === "m" || e.key === "M") {
    switchSelection({ listen: state.listen === "mix" ? "ai" : "mix" });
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

// Run with Node 24: node --test tests/hybrid-audio.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import { HybridAudioEngine, BLOCK_SAMPLES } from "../src/logic/HybridAudioEngine.ts";

test("bounded sends preserve partial replies, ordered playback and clean lead isolation", () => {
  const sent = [], starts = [], timers = new Map();
  let id = 0;
  let now = 0;
  globalThis.performance = { now: () => now };
  globalThis.window = {
    setTimeout(fn, delay) {
      timers.set(++id, { fn, delay });
      return id;
    },
    clearTimeout(key) { timers.delete(key); },
  };
  const tick = () => {
    const [key, task] = [...timers].find(([, t]) => t.delay <= 201);
    timers.delete(key);
    now += task.delay;
    task.fn();
  };
  globalThis.WebSocket = class {
    static OPEN = 1;
    readyState = 1;
    send(data) { sent.push(data); }
    close() {}
  };
  const engine = new HybridAudioEngine(() => ({ prompt: "", stepFrames: 5 }), () => {});
  engine.audioCtx = {
    currentTime: 0,
    createBuffer: (_, frames, rate) => {
      const channels = [new Float32Array(frames), new Float32Array(frames)];
      return { duration: frames / rate, getChannelData: i => channels[i] };
    },
    createBufferSource: () => ({
      connect() {}, stop() {}, start(t) { starts.push(t); },
    }),
  };
  engine.aiGain = {};
  engine.start("ws://local");
  const socket = engine.ws;
  socket.onopen();
  const header = i => socket.onmessage({ data: JSON.stringify({ chunk_index: i }) });
  const pcm = () => socket.onmessage({ data: new Int16Array(2 * BLOCK_SAMPLES).fill(900).buffer });
  tick();
  header(0);
  tick();
  tick();
  tick();
  tick();
  assert.equal(sent.length, 10);
  assert.equal(timers.size, 5);
  pcm();
  tick();
  assert.equal(sent.length, 12);
  assert.ok(new Int16Array(sent[11]).every(x => x === 0));
  header(1);
  pcm();
  assert.equal(starts[0], 0.48);
  assert.equal(starts[1], starts[0] + 0.2);
  engine.audioCtx.currentTime = 0.78;
  header(2);
  pcm();
  assert.equal(engine.stats.underruns, 0);
  assert.ok(engine.aiNextTime > starts[2] + 0.2);
  engine.audioCtx.currentTime = 2;
  header(3);
  pcm();
  assert.equal(starts[3], 2.025);
  assert.equal(engine.stats.underruns, 1);
  engine.stop();
  assert.equal(timers.size, 0);
});

test("fast link keeps one block of headroom without extending steady audio", () => {
  let now = 0;
  const starts = [];
  globalThis.performance = { now: () => now };
  globalThis.window = { setTimeout: () => 1, clearTimeout() {} };
  globalThis.WebSocket = class {
    static OPEN = 1;
    readyState = 1;
    send() {}
    close() {}
  };
  const engine = new HybridAudioEngine(() => ({ prompt: "", stepFrames: 5 }), () => {});
  engine.audioCtx = {
    get currentTime() { return now / 1000; },
    createBuffer: (_, frames, rate) => {
      assert.equal(frames, BLOCK_SAMPLES);
      return { duration: frames / rate, getChannelData: () => new Float32Array(frames) };
    },
    createBufferSource: () => ({ connect() {}, stop() {}, start(t) { starts.push(t); } }),
  };
  engine.aiGain = {};
  engine.start("ws://local");
  const socket = engine.ws;
  socket.onopen();
  for (let i = 0; i < 10; ++i) {
    now = i * 200;
    engine.sendNextChunk();
    now += 100 + (i % 2) * 30;
    socket.onmessage({ data: JSON.stringify({ chunk_index: i }) });
    socket.onmessage({ data: new ArrayBuffer(BLOCK_SAMPLES * 4) });
    assert.ok(Math.abs(starts[i] - (0.3 + i * 0.2)) < 1e-6);
  }
  assert.equal(engine.stats.underruns, 0);
  engine.stop();
});

function createFakeAudioParam(initial = 0, getNow = () => 0) {
  let baseValue = initial;
  let events = [];

  const evalAt = (t) => {
    let value = baseValue;
    let currentTarget = null;
    for (const ev of events) {
      if (ev.time > t) break;
      if (currentTarget && ev.time >= currentTarget.start) {
        const dt = ev.time - currentTarget.start;
        value =
          currentTarget.target +
          (value - currentTarget.target) * Math.exp(-dt / currentTarget.tau);
        currentTarget = null;
      }
      if (ev.kind === "setValue") {
        value = ev.value;
      } else if (ev.kind === "setTarget") {
        currentTarget = { start: ev.time, target: ev.value, tau: ev.tau };
      }
    }
    if (currentTarget && t >= currentTarget.start) {
      const dt = t - currentTarget.start;
      value =
        currentTarget.target +
        (value - currentTarget.target) * Math.exp(-dt / currentTarget.tau);
    }
    return value;
  };

  return {
    get value() {
      return evalAt(getNow());
    },
    set value(v) {
      baseValue = v;
      events = [];
    },
    events: () => events,
    evalAt,
    cancelScheduledValues(t) {
      events = events.filter((ev) => ev.time < t);
    },
    cancelAndHoldAtTime(t) {
      const held = evalAt(t);
      baseValue = held;
      events = [{ kind: "setValue", time: t, value: held }];
    },
    setValueAtTime(value, time) {
      events.push({ kind: "setValue", time, value });
      events.sort((a, b) => a.time - b.time);
    },
    setTargetAtTime(value, time, tau) {
      events.push({ kind: "setTarget", time, value, tau });
      events.sort((a, b) => a.time - b.time);
    },
  };
}

function createFakeAudioContext() {
  let now = 0;
  const edges = [];
  const makeNode = (kind) => {
    const node = {
      kind,
      connect(dest) {
        edges.push([node, dest]);
        return dest;
      },
      start() {},
      stop() {},
    };
    return node;
  };
  const destination = makeNode("destination");
  const ctx = {
    state: "running",
    get currentTime() {
      return now;
    },
    setTime(t) {
      now = t;
    },
    edges,
    destination,
    resume() {
      return Promise.resolve();
    },
    close() {
      ctx.state = "closed";
      return Promise.resolve();
    },
    createDynamicsCompressor() {
      const n = makeNode("compressor");
      n.threshold = createFakeAudioParam(0, () => now);
      n.ratio = createFakeAudioParam(1, () => now);
      n.attack = createFakeAudioParam(0, () => now);
      n.release = createFakeAudioParam(0, () => now);
      return n;
    },
    createPeriodicWave(real, imag) {
      return { real: Array.from(real), imag: Array.from(imag) };
    },
    createOscillator() {
      const n = makeNode("osc");
      n.wave = null;
      n.setPeriodicWave = (w) => {
        n.wave = w;
      };
      n.frequency = createFakeAudioParam(440, () => now);
      return n;
    },
    createGain() {
      const n = makeNode("gain");
      n.gain = createFakeAudioParam(1, () => now);
      return n;
    },
    createBiquadFilter() {
      const n = makeNode("biquad");
      n.type = "lowpass";
      n.frequency = createFakeAudioParam(350, () => now);
      n.Q = createFakeAudioParam(1, () => now);
      n.gain = createFakeAudioParam(0, () => now);
      return n;
    },
    createBuffer(_ch, frames, rate) {
      const channels = [new Float32Array(frames), new Float32Array(frames)];
      return { duration: frames / rate, getChannelData: (i) => channels[i] };
    },
    createBufferSource() {
      return makeNode("bufferSource");
    },
  };
  return ctx;
}

function installFakeAudioGlobals(ctx) {
  globalThis.AudioContext = class {
    constructor() {
      return ctx;
    }
  };
  globalThis.performance = { now: () => ctx.currentTime * 1000 };
  globalThis.window = {
    setTimeout: () => 1,
    clearTimeout() {},
  };
  globalThis.WebSocket = class {
    static OPEN = 1;
    static CONNECTING = 0;
    readyState = 1;
    send() {}
    close() {}
  };
}

function hasCycle(edges) {
  const adj = new Map();
  for (const [from, to] of edges) {
    if (!adj.has(from)) adj.set(from, []);
    adj.get(from).push(to);
  }
  const visited = new Set();
  const stack = new Set();
  const dfs = (node) => {
    if (stack.has(node)) return true;
    if (visited.has(node)) return false;
    visited.add(node);
    stack.add(node);
    for (const next of adj.get(node) ?? []) {
      if (dfs(next)) return true;
    }
    stack.delete(node);
    return false;
  };
  for (const node of adj.keys()) {
    if (dfs(node)) return true;
  }
  return false;
}

test("expressive defaults off, isolates MRT3 path with no feedback, and preserves mute", () => {
  const ctx = createFakeAudioContext();
  installFakeAudioGlobals(ctx);
  const params = {
    prompt: "warm piano",
    role: "bass+other",
    musiccocaCfg: 3,
    audioCfg: 2,
    roleCfg: 1,
    stepFrames: 5,
    eegEnabled: true,
    eeg: { attention: 88, meditation: 18, alpha_beta_ratio: 0.35, poorSignal: 0 },
  };
  const engine = new HybridAudioEngine(() => params, () => {});
  engine.setLeadNote(261.63);
  engine.refreshExpression();

  // Graph is acyclic and lead path never enters expressive MRT3 EQ chain
  assert.equal(hasCycle(ctx.edges), false);
  const leadEdges = ctx.edges.filter(([from]) => from === engine.leadOsc || from === engine.leadEnv || from === engine.leadGain);
  for (const [, to] of leadEdges) {
    assert.notEqual(to, engine.aiInput);
    assert.notEqual(to, engine.aiSubEq);
    assert.notEqual(to, engine.aiPrevCutEq);
    assert.notEqual(to, engine.aiHarmEq);
    assert.notEqual(to, engine.aiOverEq);
    assert.notEqual(to, engine.aiAirEq);
    assert.notEqual(to, engine.aiExprTrim);
    assert.notEqual(to, engine.aiDynGain);
  }
  // MRT3 return path feeds aiInput -> EQ chain -> aiExprTrim -> aiDynGain -> aiGain
  engine.scheduleAiPcm(new ArrayBuffer(BLOCK_SAMPLES * 4));
  const aiSourceEdge = ctx.edges.find(([from]) => from.kind === "bufferSource");
  assert.equal(aiSourceEdge[1], engine.aiInput);

  // Default off leaves all EQ filters strictly flat and gains unity
  ctx.setTime(0.5);
  assert.equal(engine.aiSubEq.gain.value, 0);
  assert.equal(engine.aiPrevCutEq.gain.value, 0);
  assert.equal(engine.aiHarmEq.gain.value, 0);
  assert.equal(engine.aiOverEq.gain.value, 0);
  assert.equal(engine.aiAirEq.gain.value, 0);
  assert.equal(engine.aiExprTrim.gain.value, 1);
  assert.equal(engine.aiDynGain.gain.value, 1);

  // Mute still works independently on both lead and AI paths
  engine.setMixer(0.8, 0.65, true, true);
  ctx.setTime(1.0);
  assert.ok(engine.leadGain.gain.value < 1e-4);
  assert.ok(engine.aiGain.gain.value < 1e-4);
  engine.dispose();
});

test("expressive note changes boost lower octave & harmonics, converge on hold, and release naturally", () => {
  const ctx = createFakeAudioContext();
  installFakeAudioGlobals(ctx);
  const params = {
    prompt: "warm piano",
    role: "bass+other",
    musiccocaCfg: 3,
    audioCfg: 2,
    roleCfg: 1,
    stepFrames: 5,
    expressive: true,
  };
  const engine = new HybridAudioEngine(() => params, () => {});

  // Play C4 (261.63 Hz)
  ctx.setTime(0);
  engine.setLeadNote(261.63);
  assert.ok(engine.aiSubEq.Q.value >= 3.5);
  assert.ok(engine.aiHarmEq.Q.value >= 4.0);
  assert.ok(engine.aiOverEq.Q.value >= 4.0);
  assert.ok(Math.abs(engine.aiSubEq.frequency.evalAt(0.05) - 130.815) < 0.1);
  assert.ok(Math.abs(engine.aiHarmEq.frequency.evalAt(0.05) - 392.445) < 0.1);
  assert.ok(Math.abs(engine.aiOverEq.frequency.evalAt(0.05) - 523.26) < 0.1);

  // Smooth attack peak around ~45ms, accompanied by trim compensation (not simple boost)
  const attackSub = engine.aiSubEq.gain.evalAt(0.045);
  const attackHarm = engine.aiHarmEq.gain.evalAt(0.045);
  const attackOver = engine.aiOverEq.gain.evalAt(0.045);
  const attackTrim = engine.aiExprTrim.gain.evalAt(0.045);
  assert.ok(attackSub > 5.0 && attackSub <= 5.5);
  assert.ok(attackHarm > 3.4 && attackHarm <= 3.8);
  assert.ok(attackOver > 2.7 && attackOver <= 3.0);
  assert.ok(attackTrim < 0.82 && attackTrim >= 0.77);

  // Repeated same-note updates while holding must NOT re-trigger attack
  ctx.setTime(0.8);
  const holdBefore = engine.aiSubEq.gain.value;
  engine.setLeadNote(261.63);
  assert.ok(Math.abs(engine.aiSubEq.gain.evalAt(0.85) - engine.aiSubEq.gain.evalAt(0.8)) < 0.3);
  assert.ok(holdBefore < attackSub);

  // Long hold slowly converges to subtle sustain
  const sustainSub = engine.aiSubEq.gain.evalAt(3.0);
  const sustainTrim = engine.aiExprTrim.gain.evalAt(3.0);
  assert.ok(sustainSub > 1.2 && sustainSub < 1.6);
  assert.ok(sustainTrim > 0.92 && sustainTrim < 0.96);

  // Switching to G4 (392 Hz) smoothly glides EQ center frequencies
  ctx.setTime(3.0);
  engine.setLeadNote(392.0);
  assert.ok(Math.abs(engine.aiSubEq.frequency.evalAt(3.2) - 196.0) < 0.5);
  assert.ok(Math.abs(engine.aiHarmEq.frequency.evalAt(3.2) - 588.0) < 1.0);
  assert.ok(Math.abs(engine.aiOverEq.frequency.evalAt(3.2) - 784.0) < 1.0);
  assert.ok(engine.aiSubEq.gain.evalAt(3.045) > 5.0);

  // Release decays naturally rather than cutting abruptly
  ctx.setTime(3.05);
  engine.setLeadNote(null);
  const justAfterRelease = engine.aiSubEq.gain.evalAt(3.08);
  const settledAfterRelease = engine.aiSubEq.gain.evalAt(4.5);
  assert.ok(justAfterRelease > 3.5);
  assert.ok(Math.abs(settledAfterRelease) < 0.05);
  assert.ok(Math.abs(engine.aiExprTrim.gain.evalAt(4.5) - 1.0) < 0.01);
  engine.dispose();
});

test("rapid note changes never accumulate EQ gain or automation events", () => {
  const ctx = createFakeAudioContext();
  installFakeAudioGlobals(ctx);
  const params = {
    prompt: "ambient",
    role: "bass+other",
    musiccocaCfg: 3,
    audioCfg: 2,
    roleCfg: 1,
    stepFrames: 5,
    expressive: true,
  };
  const engine = new HybridAudioEngine(() => params, () => {});
  const notes = [261.63, 293.66, 329.63, 392.0, 440.0];
  let maxSub = -Infinity;
  let maxHarm = -Infinity;
  let maxOver = -Infinity;
  let minTrim = Infinity;

  for (let i = 0; i < 25; i++) {
    const t = i * 0.03;
    ctx.setTime(t);
    engine.setLeadNote(notes[i % notes.length]);
    maxSub = Math.max(maxSub, engine.aiSubEq.gain.evalAt(t + 0.025));
    maxHarm = Math.max(maxHarm, engine.aiHarmEq.gain.evalAt(t + 0.025));
    maxOver = Math.max(maxOver, engine.aiOverEq.gain.evalAt(t + 0.025));
    minTrim = Math.min(minTrim, engine.aiExprTrim.gain.evalAt(t + 0.025));
  }

  assert.ok(maxSub <= 5.5 + 1e-6);
  assert.ok(maxHarm <= 3.8 + 1e-6);
  assert.ok(maxOver <= 3.0 + 1e-6);
  assert.ok(minTrim >= Math.pow(10, -2.2 / 20) - 1e-6);
  // Only the latest hold + attack + converge remain pending (no queue accumulation)
  assert.ok(engine.aiSubEq.gain.events().length <= 3);
  engine.dispose();
});

test("EEG arousal gently colors highs, weak signal returns neutral, and refreshExpression toggles cleanly", () => {
  const ctx = createFakeAudioContext();
  installFakeAudioGlobals(ctx);
  const params = {
    prompt: "ambient",
    role: "bass+other",
    musiccocaCfg: 3,
    audioCfg: 2,
    roleCfg: 1,
    stepFrames: 5,
    expressive: false,
    eegEnabled: true,
    eeg: { attention: 88, meditation: 18, alpha_beta_ratio: 0.35, poorSignal: 0 },
  };
  const engine = new HybridAudioEngine(() => params, () => {});
  // Hold C4 while expressive is off
  engine.setLeadNote(261.63);
  ctx.setTime(0.5);
  assert.equal(engine.aiSubEq.gain.value, 0);
  assert.equal(engine.aiAirEq.gain.value, 0);

  // Live toggle expressive ON via refreshExpression()
  params.expressive = true;
  engine.refreshExpression();
  ctx.setTime(0.55);
  assert.ok(engine.aiSubEq.gain.value > 5.0);
  const focusAirGain = engine.aiAirEq.gain.evalAt(2.0);
  const focusAirFreq = engine.aiAirEq.frequency.evalAt(2.0);
  assert.ok(focusAirGain > 1.0 && focusAirGain <= 2.4);
  assert.ok(focusAirFreq > 2800);

  // Switch to calm EEG: updating color via refreshExpression must NOT re-trigger held note EQ
  ctx.setTime(2.0);
  const heldSubBefore = engine.aiSubEq.gain.value;
  params.eeg = { attention: 18, meditation: 86, alpha_beta_ratio: 2.8, poorSignal: 0 };
  engine.refreshExpression();
  assert.ok(engine.aiSubEq.gain.evalAt(2.05) <= heldSubBefore + 0.05);
  const calmAirGain = engine.aiAirEq.gain.evalAt(3.5);
  const calmAirFreq = engine.aiAirEq.frequency.evalAt(3.5);
  assert.ok(calmAirGain < -1.0 && calmAirGain >= -3.0);
  assert.ok(calmAirFreq < 2800);

  // Weak signal returns to neutral even if server sent a valid stale arousal
  engine.stats.eegModulation = {
    regime: "focus",
    eeg_valid: true,
    arousal: 0.9,
    effective_prompt: "",
    role: "bass+other",
    musiccoca_cfg: 3,
    audio_cfg: 2,
    role_cfg: 1,
    ai_gain: 0.65,
    duck_db: 0,
  };
  ctx.setTime(3.5);
  params.eeg = { attention: 95, meditation: 5, alpha_beta_ratio: 0.2, poorSignal: 80 };
  engine.refreshExpression();
  assert.ok(Math.abs(engine.aiAirEq.gain.evalAt(5.0)) < 0.02);
  assert.ok(Math.abs(engine.aiAirEq.frequency.evalAt(5.0) - 2800) < 1.0);

  // Toggle expressive OFF via refreshExpression(): smoothly returns EQ and trim to neutral,
  // while leaving lead oscillator/envelope untouched
  ctx.setTime(5.0);
  const leadEnvBefore = engine.leadEnv.gain.value;
  params.expressive = false;
  engine.refreshExpression();
  assert.ok(Math.abs(engine.aiSubEq.gain.evalAt(6.0)) < 0.02);
  assert.ok(Math.abs(engine.aiHarmEq.gain.evalAt(6.0)) < 0.02);
  assert.ok(Math.abs(engine.aiOverEq.gain.evalAt(6.0)) < 0.02);
  assert.ok(Math.abs(engine.aiAirEq.gain.evalAt(6.0)) < 0.02);
  assert.ok(Math.abs(engine.aiExprTrim.gain.evalAt(6.0) - 1.0) < 0.01);
  assert.equal(engine.leadEnv.gain.value, leadEnvBefore);
  engine.dispose();
});

test("server eeg_modulation drives air color when local eeg sample is absent", () => {
  const ctx = createFakeAudioContext();
  installFakeAudioGlobals(ctx);
  const params = {
    prompt: "ambient",
    role: "bass+other",
    musiccocaCfg: 3,
    audioCfg: 2,
    roleCfg: 1,
    stepFrames: 5,
    expressive: true,
    eegEnabled: true,
  };
  const engine = new HybridAudioEngine(() => params, () => {});
  engine.start("ws://local");
  const socket = engine.ws;
  socket.onopen();
  engine.sendNextChunk();
  socket.onmessage({
    data: JSON.stringify({
      chunk_index: 0,
      eeg_modulation: {
        regime: "focus",
        eeg_valid: true,
        arousal: 0.75,
        effective_prompt: "ambient",
        role: "bass+other",
        musiccoca_cfg: 3,
        audio_cfg: 2,
        role_cfg: 1,
        ai_gain: 0.65,
        duck_db: 0,
      },
    }),
  });
  socket.onmessage({ data: new ArrayBuffer(BLOCK_SAMPLES * 4) });
  assert.ok(engine.aiAirEq.gain.evalAt(1.5) > 1.5);
  assert.ok(engine.aiAirEq.gain.evalAt(1.5) <= 2.4);
  engine.stop();
  // Stop resets air EQ cleanly back to neutral
  assert.ok(Math.abs(engine.aiAirEq.gain.evalAt(3.0)) < 0.02);
  engine.dispose();
});

function peakingGainDb(freqHz, centerHz, q, gainDb, sampleRate = 48000) {
  const a = Math.pow(10, gainDb / 40);
  const w0 = (2 * Math.PI * centerHz) / sampleRate;
  const alpha = Math.sin(w0) / (2 * q);
  const cosW0 = Math.cos(w0);
  const b0 = 1 + alpha * a;
  const b1 = -2 * cosW0;
  const b2 = 1 - alpha * a;
  const a0 = 1 + alpha / a;
  const a1 = -2 * cosW0;
  const a2 = 1 - alpha / a;
  const w = (2 * Math.PI * freqHz) / sampleRate;
  const cw = Math.cos(w);
  const sw = Math.sin(w);
  const c2w = Math.cos(2 * w);
  const s2w = Math.sin(2 * w);
  const numRe = b0 + b1 * cw + b2 * c2w;
  const numIm = -(b1 * sw + b2 * s2w);
  const denRe = a0 + a1 * cw + a2 * c2w;
  const denIm = -(a1 * sw + a2 * s2w);
  return 20 * Math.log10(Math.hypot(numRe, numIm) / Math.hypot(denRe, denIm));
}

test("phrase dynamics run purely on AudioParam timeline without timers and never exceed unity", () => {
  const ctx = createFakeAudioContext();
  installFakeAudioGlobals(ctx);
  let timerCalls = 0;
  globalThis.window = {
    setTimeout: () => {
      timerCalls++;
      return timerCalls;
    },
    clearTimeout() {},
  };
  const params = {
    prompt: "ambient",
    role: "bass+other",
    musiccocaCfg: 3,
    audioCfg: 2,
    roleCfg: 1,
    stepFrames: 5,
    expressive: true,
  };
  const engine = new HybridAudioEngine(() => params, () => {});
  const db = (lin) => 20 * Math.log10(lin);

  // Normal entry at t = 0: gentle -2 dB tuck, never > 1.0
  ctx.setTime(0);
  engine.setLeadNote(261.63);
  const normalTuck = engine.aiDynGain.gain.evalAt(0.25);
  assert.ok(db(normalTuck) > -2.1 && db(normalTuck) < -1.9);
  assert.ok(normalTuck <= 1.0);

  // Duplicate same note while held must NOT trigger rapid duck or reset 1.2s recovery
  ctx.setTime(0.15);
  engine.setLeadNote(261.63);
  assert.ok(Math.abs(engine.aiDynGain.gain.evalAt(0.4) - engine.aiDynGain.gain.evalAt(0.25)) < 0.01);

  // Long hold past 1.2 s gradually recovers to 1.0 (leaves space for accompaniment)
  const midRecover = engine.aiDynGain.gain.evalAt(1.65);
  const fullRecover = engine.aiDynGain.gain.evalAt(3.0);
  assert.ok(midRecover > normalTuck + 0.08 && midRecover <= 1.0);
  assert.ok(fullRecover > 0.98 && fullRecover <= 1.0);

  // Rapid note changes (< 350 ms apart): extra ~3 dB duck (total ~-5 dB), bounded (no stacking)
  ctx.setTime(3.0);
  engine.setLeadNote(293.66); // D4 (first after long hold -> normal -2 dB)
  const firstSwitchGain = engine.aiDynGain.gain.evalAt(3.2);
  ctx.setTime(3.22);
  engine.setLeadNote(329.63); // E4 (220 ms gap -> rapid, extra -3 dB)
  ctx.setTime(3.42);
  engine.setLeadNote(392.0); // G4 (200 ms gap -> stays bounded at ~-5 dB)
  ctx.setTime(3.62);
  engine.setLeadNote(440.0); // A4 (200 ms gap -> stays bounded at ~-5 dB)
  const rapidGain = engine.aiDynGain.gain.evalAt(3.85);
  assert.ok(Math.abs(db(rapidGain) - db(firstSwitchGain) - -3.0) < 0.25);
  assert.ok(db(rapidGain) >= -5.05 && rapidGain <= 1.0);

  // Short release (< 160 ms) holds steady with no twitch/pump
  ctx.setTime(3.85);
  const preRelease = engine.aiDynGain.gain.value;
  engine.setLeadNote(null);
  assert.ok(Math.abs(engine.aiDynGain.gain.evalAt(3.99) - preRelease) < 1e-6);

  // After ~160 ms release, accompaniment blooms naturally toward 1.0 (never > 1.0)
  const bloomMid = engine.aiDynGain.gain.evalAt(4.25);
  const bloomFull = engine.aiDynGain.gain.evalAt(5.6);
  assert.ok(bloomMid > preRelease + 0.15 && bloomMid <= 1.0);
  assert.ok(bloomFull > 0.98 && bloomFull <= 1.0);

  // Re-entry after bloom ducks quickly back to -2 dB
  ctx.setTime(5.6);
  engine.setLeadNote(261.63);
  assert.ok(engine.aiDynGain.gain.evalAt(5.72) < 0.82);

  // Release and pause > 3.0 s: gradually fades down toward -10 dB resting bed
  ctx.setTime(5.8);
  engine.setLeadNote(null);
  assert.ok(engine.aiDynGain.gain.evalAt(8.5) > 0.95); // still bloomed before 3s pause
  const fading = engine.aiDynGain.gain.evalAt(9.8);
  const faded = engine.aiDynGain.gain.evalAt(13.0);
  assert.ok(fading < 0.65 && fading > faded);
  assert.ok(Math.abs(db(faded) - -10.0) < 0.35);

  // Re-entry after long idle fade rises smoothly (does not snap abruptly)
  ctx.setTime(13.0);
  engine.setLeadNote(329.63);
  const reentryEarly = engine.aiDynGain.gain.evalAt(13.035);
  const reentrySettled = engine.aiDynGain.gain.evalAt(13.7);
  assert.ok(reentryEarly > faded && reentryEarly < 0.48);
  assert.ok(Math.abs(db(reentrySettled) - -2.0) < 0.25);

  // Offline/timeline invariant: zero timers used for phrase dynamics
  assert.equal(timerCalls, 0);
  engine.dispose();
});

test("adjacent transition (G to A) suppresses previous fundamental tail without hurting new note", () => {
  const ctx = createFakeAudioContext();
  installFakeAudioGlobals(ctx);
  const params = {
    prompt: "ambient",
    role: "bass+other",
    musiccocaCfg: 3,
    audioCfg: 2,
    roleCfg: 1,
    stepFrames: 5,
    expressive: true,
  };
  const engine = new HybridAudioEngine(() => params, () => {});

  // Hold G4 (392 Hz), no previous cut yet
  ctx.setTime(0);
  engine.setLeadNote(392.0);
  assert.equal(engine.aiPrevCutEq.gain.evalAt(0.05), 0);

  // Switch to adjacent A4 (440 Hz)
  ctx.setTime(0.5);
  engine.setLeadNote(440.0);
  const cutFreq = engine.aiPrevCutEq.frequency.evalAt(0.525);
  const cutQ = engine.aiPrevCutEq.Q.evalAt(0.525);
  const cutGain = engine.aiPrevCutEq.gain.evalAt(0.525);
  assert.ok(Math.abs(cutFreq - 392.0) < 0.1);
  assert.ok(Math.abs(cutQ - 12.0) < 1e-6);
  assert.ok(cutGain < -4.5 && cutGain >= -5.0);

  // Verify peaking filter barely touches adjacent A4 (440 Hz) while dipping G4 (392 Hz)
  const dipAtOldG4 = peakingGainDb(392.0, cutFreq, cutQ, cutGain);
  const spillAtNewA4 = peakingGainDb(440.0, cutFreq, cutQ, cutGain);
  assert.ok(dipAtOldG4 < -4.5);
  assert.ok(Math.abs(spillAtNewA4) < 0.7);

  // Cut smoothly recovers back close to 0 dB within ~0.2 s
  assert.ok(Math.abs(engine.aiPrevCutEq.gain.evalAt(0.72)) < 0.35);
  assert.ok(Math.abs(engine.aiPrevCutEq.gain.evalAt(1.0)) < 0.02);

  // Tiny pitch move (< ~1 semitone) must skip previous-note cut
  ctx.setTime(1.5);
  engine.setLeadNote(445.0);
  assert.ok(Math.abs(engine.aiPrevCutEq.gain.evalAt(1.7)) < 0.05);

  // Release resets cut cleanly back to 0 dB
  ctx.setTime(2.0);
  engine.setLeadNote(null);
  assert.ok(Math.abs(engine.aiPrevCutEq.gain.evalAt(2.8)) < 0.02);
  engine.dispose();
});

test("stop, mute, and toggling expressive off cancel queued phrase automations cleanly", () => {
  const ctx = createFakeAudioContext();
  installFakeAudioGlobals(ctx);
  const params = {
    prompt: "ambient",
    role: "bass+other",
    musiccocaCfg: 3,
    audioCfg: 2,
    roleCfg: 1,
    stepFrames: 5,
    expressive: true,
  };
  const engine = new HybridAudioEngine(() => params, () => {});
  ctx.setTime(0);
  engine.setLeadNote(261.63);
  engine.setLeadNote(null); // queues 250 ms bloom and 2.0 s idle fade

  // Toggle expressive OFF mid-pause: cancels queued idle fade and restores unity
  ctx.setTime(0.5);
  params.expressive = false;
  engine.refreshExpression();
  assert.ok(Math.abs(engine.aiDynGain.gain.evalAt(5.0) - 1.0) < 0.01);

  // Re-enable expressive, play, mute AI, and stop: mute wins and stop cancels pending dynamics
  params.expressive = true;
  ctx.setTime(5.0);
  engine.setLeadNote(329.63);
  engine.setMixer(0.8, 0.65, false, true);
  ctx.setTime(5.4);
  assert.ok(engine.aiGain.gain.value < 1e-4);
  engine.stop();
  assert.ok(Math.abs(engine.aiDynGain.gain.evalAt(8.0) - 1.0) < 0.01);
  assert.ok(Math.abs(engine.aiPrevCutEq.gain.evalAt(8.0)) < 0.02);
  assert.ok(Math.abs(engine.aiSubEq.gain.evalAt(8.0)) < 0.02);
  engine.dispose();
});

test("local soft reply voice stays off by default, routes only to aiGain, and obeys timeline rules", () => {
  const ctx = createFakeAudioContext();
  installFakeAudioGlobals(ctx);
  let timerCalls = 0;
  globalThis.window = {
    setTimeout: () => {
      timerCalls++;
      return timerCalls;
    },
    clearTimeout() {},
  };
  const params = {
    prompt: "ambient",
    role: "bass+other",
    musiccocaCfg: 3,
    audioCfg: 2,
    roleCfg: 1,
    stepFrames: 5,
    expressive: true,
    // replyLevel omitted -> defaults to 0 (silent)
  };
  const engine = new HybridAudioEngine(() => params, () => {});
  // Works offline (no WebSocket start() called)
  ctx.setTime(0);
  engine.setLeadNote(261.63);
  assert.equal(engine.replyEnv.gain.evalAt(0.08), 0);
  assert.equal(engine.replyTailEnv.gain.evalAt(1.15), 0);

  // Connected strictly replyEnv/replyTailEnv -> replyGain -> aiGain, never to lead path
  const replyTargets = ctx.edges
    .filter(([from]) => from === engine.replyEnv || from === engine.replyTailEnv)
    .map(([, to]) => to);
  assert.deepEqual(replyTargets, [engine.replyGain, engine.replyGain]);
  const replyBusTargets = ctx.edges
    .filter(([from]) => from === engine.replyGain)
    .map(([, to]) => to);
  assert.deepEqual(replyBusTargets, [engine.aiGain]);
  assert.equal(hasCycle(ctx.edges), false);

  // Distinct waveforms: brighter primary pluck (2nd harmonic 0.32), darker echo (0.10, 0.02)
  const expectedPrimary = [0, 1, 0.32, 0.08];
  const expectedEcho = [0, 1, 0.1, 0.02];
  for (let i = 0; i < 4; i++) {
    assert.ok(Math.abs(engine.replyOsc.wave.imag[i] - expectedPrimary[i]) < 1e-6);
    assert.ok(Math.abs(engine.replyTailOsc.wave.imag[i] - expectedEcho[i]) < 1e-6);
  }

  // Enable replyLevel = 0.55 while holding C4 via refreshExpression (C4 answers G3 = 196 Hz)
  params.replyLevel = 0.55;
  ctx.setTime(0.5);
  engine.refreshExpression();
  assert.ok(Math.abs(engine.replyOsc.frequency.evalAt(0.54) - 130.815) < 0.1);
  assert.ok(Math.abs(engine.replyTailOsc.frequency.evalAt(0.54) - 196.0) < 0.1);

  // Delayed ~40 ms onset, effective peak (env * replyGain) ~0.045 entering aiGain
  assert.ok(engine.replyEnv.gain.evalAt(0.53) * engine.replyGain.gain.evalAt(0.53) < 0.002);
  const peakEnv = engine.replyEnv.gain.evalAt(0.585);
  const peakEff = peakEnv * engine.replyGain.gain.evalAt(0.585);
  assert.ok(peakEff > 0.04 && peakEff < 0.05);
  assert.ok(engine.replyEnv.gain.evalAt(1.0) * engine.replyGain.gain.evalAt(1.0) < peakEff * 0.25);

  // Changing replyLevel between positive values while holding same note MUST smoothly
  // update replyGain without re-triggering replyEnv/replyTailEnv, scaling the 1.0 s echo
  // (+2.5 dB higher than before, 0.46 s tail decay).
  ctx.setTime(0.9);
  const envEventsBefore = engine.replyEnv.gain.events().length;
  const tailEventsBefore = engine.replyTailEnv.gain.events().length;
  params.replyLevel = 0.22;
  engine.refreshExpression();
  assert.equal(engine.replyEnv.gain.events().length, envEventsBefore);
  assert.equal(engine.replyTailEnv.gain.events().length, tailEventsBefore);
  assert.ok(Math.abs(engine.replyGain.gain.evalAt(1.1) - 0.22) < 0.005);
  const scaledEchoEff = engine.replyTailEnv.gain.evalAt(1.61) * engine.replyGain.gain.evalAt(1.61);
  assert.ok(scaledEchoEff > 0.01 && scaledEchoEff < 0.016);
  // 0.46 s decay leaves a longer gentle tail than before (~35% after 0.49 s)
  const echoLater = engine.replyTailEnv.gain.evalAt(2.1) * engine.replyGain.gain.evalAt(2.1);
  assert.ok(echoLater > scaledEchoEff * 0.25 && echoLater < scaledEchoEff * 0.55);

  // Restore replyLevel = 0.55 before rapid-playing test
  params.replyLevel = 0.55;
  ctx.setTime(2.5);
  engine.refreshExpression();

  // Rapid note changes weaken primary pluck, drop env before pitch switch (no glide squeal),
  // cancel unplayed old echo, delay the settled echo to 1.3 s, and keep lower fast-play level
  ctx.setTime(2.6);
  engine.setLeadNote(293.66); // D4 -> A3 (220 Hz)
  ctx.setTime(2.75);
  engine.setLeadNote(329.63); // E4 (150 ms gap -> rapid, answers C4 = 261.63 Hz, avoids B)
  // Pitch steps only after envelope has dropped cleanly near zero
  assert.ok(engine.replyEnv.gain.evalAt(2.771) < 0.003);
  assert.ok(Math.abs(engine.replyOsc.frequency.evalAt(2.773) - 164.815) < 0.1);
  assert.ok(Math.abs(engine.replyTailOsc.frequency.evalAt(2.773) - 261.63) < 0.1);
  const rapidEff = engine.replyEnv.gain.evalAt(2.835) * engine.replyGain.gain.evalAt(2.835);
  assert.ok(rapidEff < peakEff * 0.45);
  // Old echo (2.6+0.84=3.44) and early time (2.75+1.0=3.75) stay quiet; fires at 2.75+1.3=4.05
  assert.ok(engine.replyTailEnv.gain.evalAt(3.75) < 0.002);
  const fastEchoEff = engine.replyTailEnv.gain.evalAt(4.16) * engine.replyGain.gain.evalAt(4.16);
  assert.ok(fastEchoEff > 0.018 && fastEchoEff < 0.032);

  // Release cancels unplayed delayed reply & echo immediately
  ctx.setTime(4.2);
  engine.setLeadNote(392.0); // G4 (reply scheduled for 4.24, echo later)
  ctx.setTime(4.21);
  engine.setLeadNote(null);
  assert.ok(engine.replyEnv.gain.evalAt(4.35) < 0.002);
  assert.ok(engine.replyTailEnv.gain.evalAt(5.5) < 0.002);

  // Turning replyLevel to 0 cancels unplayed events and zeroes replyGain
  ctx.setTime(5.5);
  engine.setLeadNote(440.0);
  params.replyLevel = 0;
  ctx.setTime(5.51);
  engine.refreshExpression();
  assert.ok(engine.replyEnv.gain.evalAt(5.7) < 0.002);
  assert.ok(engine.replyGain.gain.evalAt(5.75) < 0.002);

  // Original mode (expressive = false) bypasses reply cleanly
  params.replyLevel = 0.55;
  params.expressive = false;
  ctx.setTime(6.0);
  engine.refreshExpression();
  assert.ok(engine.replyEnv.gain.evalAt(6.2) < 1e-6);
  assert.ok(engine.replyGain.gain.evalAt(6.2) < 1e-3);

  // Respects AI mute and uses zero timers (OfflineAudioContext-compatible)
  params.expressive = true;
  ctx.setTime(6.5);
  engine.setLeadNote(261.63);
  engine.setMixer(0.8, 0.65, false, true);
  ctx.setTime(6.9);
  assert.ok(engine.aiGain.gain.value < 1e-4);
  engine.stop();
  assert.ok(engine.replyEnv.gain.evalAt(7.5) < 0.002);
  assert.ok(engine.replyTailEnv.gain.evalAt(7.8) < 0.002);
  assert.ok(engine.replyGain.gain.evalAt(7.5) < 1e-3);
  assert.equal(timerCalls, 0);
  engine.dispose();
});

test("long-hold harmonic reply adapts pitch and timing to melodic direction, speed, and rest", () => {
  const ctx = createFakeAudioContext();
  installFakeAudioGlobals(ctx);
  const params = {
    prompt: "ambient",
    role: "bass+other",
    musiccocaCfg: 3,
    audioCfg: 2,
    roleCfg: 1,
    stepFrames: 5,
    expressive: true,
    replyLevel: 0.55,
  };
  const engine = new HybridAudioEngine(() => params, () => {});
  const effTail = (t) => engine.replyTailEnv.gain.evalAt(t) * engine.replyGain.gain.evalAt(t);

  // 1) First note: C4 -> G3 (196 Hz) at ~1.0 s (+2.5 dB boosted level)
  ctx.setTime(0);
  engine.setLeadNote(261.63);
  assert.ok(Math.abs(engine.replyTailOsc.frequency.evalAt(0.04) - 196.0) < 0.1);
  assert.ok(effTail(0.95) < 0.002);
  const normalEchoPeak = effTail(1.11);
  assert.ok(normalEchoPeak > 0.03);

  // 2) Ascending to G4 -> E4 (329.63 Hz) at ~0.84 s
  ctx.setTime(2.0);
  engine.setLeadNote(392.0);
  assert.ok(Math.abs(engine.replyTailOsc.frequency.evalAt(2.04) - 329.63) < 0.1);
  assert.ok(effTail(2.8) < 0.002);
  assert.ok(effTail(2.95) > 0.03);

  // 3) Ascending to A4 -> E4 (329.63 Hz) at ~0.84 s
  ctx.setTime(4.0);
  engine.setLeadNote(440.0);
  assert.ok(Math.abs(engine.replyTailOsc.frequency.evalAt(4.04) - 329.63) < 0.1);
  assert.ok(effTail(4.95) > 0.03);

  // 4) Descending to G4 -> D4 (293.66 Hz) at ~1.12 s
  ctx.setTime(6.0);
  engine.setLeadNote(392.0);
  assert.ok(Math.abs(engine.replyTailOsc.frequency.evalAt(6.04) - 293.66) < 0.1);
  assert.ok(effTail(7.05) < 0.002);
  assert.ok(effTail(7.23) > 0.03);

  // 5) Descending to D4 -> A3 (220 Hz) at ~1.12 s
  ctx.setTime(8.0);
  engine.setLeadNote(293.66);
  assert.ok(Math.abs(engine.replyTailOsc.frequency.evalAt(8.04) - 220.0) < 0.1);

  // 6) Release & re-entry on G4 -> after rest uses D4 (293.66 Hz) and ~1.0 s delay
  ctx.setTime(8.5);
  engine.setLeadNote(null);
  ctx.setTime(9.5);
  engine.setLeadNote(392.0);
  assert.ok(Math.abs(engine.replyTailOsc.frequency.evalAt(9.54) - 293.66) < 0.1);
  assert.ok(effTail(10.45) < 0.002);
  assert.ok(effTail(10.61) > 0.03);

  // 7) Non-pentatonic fallback (F4 = 349.23 Hz -> 0.75x = 261.92 Hz)
  ctx.setTime(12.0);
  engine.setLeadNote(349.23);
  assert.ok(Math.abs(engine.replyTailOsc.frequency.evalAt(12.04) - 349.23 * 0.75) < 0.2);

  // 8) Rapid settling answer keeps lower original level (< normalEchoPeak) and delays to 1.3 s
  ctx.setTime(14.0);
  engine.setLeadNote(261.63);
  ctx.setTime(14.18);
  engine.setLeadNote(329.63); // rapid E4 -> C4 at 14.18+1.3=15.48
  assert.ok(effTail(15.4) < 0.002);
  const fastEchoPeak = effTail(15.59);
  assert.ok(fastEchoPeak > 0.015 && fastEchoPeak < normalEchoPeak * 0.85);
  engine.dispose();
});

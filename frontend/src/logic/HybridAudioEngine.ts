export const SAMPLE_RATE = 48000;
export const BLOCK_SAMPLES = 9600; // 200 ms @ 48 kHz
export const BLOCK_DURATION_S = BLOCK_SAMPLES / SAMPLE_RATE;

// Leave room for a delayed response on links with 600–900 ms RTT.
const MAX_IN_FLIGHT = 5;
const MAX_PREBUFFER_S = 0.48;
const DEFAULT_POOR_SIGNAL_MAX = 25;

// Expressive MRT3 accompaniment EQ parameters (strictly on the AI return path)
const EXPR_SUB_Q = 5.5;
const EXPR_PREV_CUT_DB = -5.0;
const EXPR_PREV_CUT_Q = 12.0;
const EXPR_PREV_CUT_MIN_RATIO = 1.06; // Skip cut for tiny pitch moves (< ~1 semitone)
const EXPR_PREV_CUT_ATTACK_TAU_S = 0.008;
const EXPR_PREV_CUT_DECAY_DELAY_S = 0.025;
const EXPR_PREV_CUT_DECAY_TAU_S = 0.065;
const EXPR_HARM_Q = 5.0;
const EXPR_OVER_Q = 5.5;
const EXPR_SUB_ATTACK_DB = 5.5;
const EXPR_SUB_SUSTAIN_DB = 1.4;
const EXPR_HARM_ATTACK_DB = 3.8;
const EXPR_HARM_SUSTAIN_DB = 0.9;
const EXPR_OVER_ATTACK_DB = 3.0;
const EXPR_OVER_SUSTAIN_DB = 0.7;
const EXPR_TRIM_ATTACK_DB = -2.2;
const EXPR_TRIM_SUSTAIN_DB = -0.55;
const EXPR_ATTACK_TAU_S = 0.012;
const EXPR_DECAY_DELAY_S = 0.045;
const EXPR_CONVERGE_TAU_S = 0.55;
const EXPR_RELEASE_TAU_S = 0.16;
const EXPR_OFF_TAU_S = 0.08;
const EXPR_FREQ_GLIDE_TAU_S = 0.015;
const EXPR_AIR_BASE_HZ = 2800;
const EXPR_AIR_POS_MAX_DB = 2.4;
const EXPR_AIR_NEG_MAX_DB = 3.0;
const EXPR_AIR_COLOR_TAU_S = 0.18;

// Phrase dynamics on a dedicated MRT3 GainNode (strictly <= 1.0, AudioParam timeline only)
const DYN_FAST_NOTE_GAP_S = 0.35;
const DYN_PLAY_GAIN = Math.pow(10, -2.0 / 20); // ≈ 0.794 (-2 dB baseline tuck while playing)
const DYN_FAST_PLAY_GAIN = Math.pow(10, -5.0 / 20); // ≈ 0.562 (extra -3 dB during rapid phrasing)
const DYN_IDLE_FADE_GAIN = Math.pow(10, -10.0 / 20); // ≈ 0.316 (gentle resting bed after pause)
const DYN_REENTRY_TAU_S = 0.035;
const DYN_REENTRY_FROM_IDLE_TAU_S = 0.14;
const DYN_LONG_HOLD_DELAY_S = 1.2;
const DYN_LONG_HOLD_TAU_S = 0.45;
const DYN_RELEASE_DELAY_S = 0.16;
const DYN_BLOOM_TAU_S = 0.22;
const DYN_IDLE_FADE_DELAY_S = 3.0;
const DYN_IDLE_FADE_TAU_S = 0.75;

export interface PentatonicNote {
  name: string;
  midi: number;
  freqHz: number;
  keyHint: string;
}

export const PENTATONIC_NOTES: readonly PentatonicNote[] = [
  { name: "C4", midi: 60, freqHz: 261.63, keyHint: "A / 1" },
  { name: "D4", midi: 62, freqHz: 293.66, keyHint: "S / 2" },
  { name: "E4", midi: 64, freqHz: 329.63, keyHint: "D / 3" },
  { name: "G4", midi: 67, freqHz: 392.0, keyHint: "F / 4" },
  { name: "A4", midi: 69, freqHz: 440.0, keyHint: "G / 5" },
] as const;

export const ROLE_OPTIONS: readonly string[] = [
  "bass+drums+other",
  "other",
  "bass+other",
  "drums+other",
  "bass+drums",
  "bass",
  "drums",
] as const;

export const HEIGHT_MIN_CM = 5;
export const HEIGHT_MAX_CM = 45;
export const HEIGHT_HYSTERESIS_FRAC = 0.18;

export function selectZoneWithHysteresis(
  distanceCm: number,
  activeZone: number | null,
): number | null {
  if (!Number.isFinite(distanceCm) || distanceCm < HEIGHT_MIN_CM || distanceCm > HEIGHT_MAX_CM) {
    return null;
  }
  const n = PENTATONIC_NOTES.length;
  const width = (HEIGHT_MAX_CM - HEIGHT_MIN_CM) / n;
  const raw = Math.min(n - 1, Math.max(0, Math.floor((distanceCm - HEIGHT_MIN_CM) / width)));

  if (activeZone === null || activeZone < 0 || activeZone >= n || raw === activeZone) {
    return raw;
  }

  const margin = width * HEIGHT_HYSTERESIS_FRAC;
  const lowEdge = HEIGHT_MIN_CM + activeZone * width;
  const highEdge = lowEdge + width;

  if (distanceCm < lowEdge - margin || distanceCm > highEdge + margin) {
    return raw;
  }
  return activeZone;
}

export interface HybridUrls {
  wsUrl: string;
  healthUrl: string;
  displayHost: string;
}

export function buildHybridUrls(rawInput: string): HybridUrls {
  const trimmed = rawInput.trim();
  if (!trimmed) {
    throw new Error("请输入服务器地址（例如 100.108.156.46:8766）");
  }

  let scheme: "ws" | "wss" = "ws";
  let rest = trimmed;
  if (/^wss:\/\//i.test(rest)) {
    scheme = "wss";
    rest = rest.slice(6);
  } else if (/^ws:\/\//i.test(rest)) {
    scheme = "ws";
    rest = rest.slice(5);
  } else if (/^https:\/\//i.test(rest)) {
    scheme = "wss";
    rest = rest.slice(8);
  } else if (/^http:\/\//i.test(rest)) {
    scheme = "ws";
    rest = rest.slice(7);
  }

  const hostPart = rest.split("/")[0].trim();
  if (!hostPart) {
    throw new Error("服务器地址格式无效");
  }

  const hasPort =
    (hostPart.startsWith("[") && hostPart.includes("]:")) ||
    (!hostPart.startsWith("[") && hostPart.includes(":"));
  const displayHost = hasPort ? hostPart : `${hostPart}:8766`;
  const httpScheme = scheme === "wss" ? "https" : "http";

  return {
    wsUrl: `${scheme}://${displayHost}/hybrid_mrt`,
    healthUrl: `${httpScheme}://${displayHost}/health`,
    displayHost,
  };
}

// Local soft plucked reply voice (strictly expressive + replyLevel > 0, feeds aiGain only)
const REPLY_REF_LEVEL = 0.55;
const REPLY_TARGET_PEAK = 0.045;
const REPLY_ATTACK_NORM = 1 - Math.exp(-0.045 / 0.014);
const REPLY_BASE_PEAK = (REPLY_TARGET_PEAK / REPLY_REF_LEVEL) / REPLY_ATTACK_NORM;
const REPLY_DELAY_S = 0.04;
const REPLY_ATTACK_TAU_S = 0.014;
const REPLY_HOLD_S = 0.045;
const REPLY_DECAY_TAU_S = 0.22;
const REPLY_FAST_SCALE = 0.32;
const REPLY_ECHO_DELAY_S = 1.0;
const REPLY_ECHO_DELAY_ASC_S = 0.84;
const REPLY_ECHO_DELAY_DESC_S = 1.12;
const REPLY_ECHO_DELAY_FAST_S = 1.3;
const REPLY_ECHO_FAST_SCALE = 0.58;
const REPLY_ECHO_SCALE = REPLY_ECHO_FAST_SCALE * Math.pow(10, 2.5 / 20);
const REPLY_ECHO_ATTACK_TAU_S = 0.04;
const REPLY_ECHO_HOLD_S = 0.11;
const REPLY_ECHO_DECAY_TAU_S = 0.46;
const REPLY_CANCEL_TAU_S = 0.04;
const REPLY_LEVEL_TAU_S = 0.03;
const REPLY_PRE_SWITCH_DROP_TAU_S = 0.005;
const REPLY_FREQ_SWITCH_DELAY_S = 0.022;

function resolveReplyAnswerHz(freqHz: number, isAscending: boolean): number {
  const nearest = (targetHz: number) => Math.abs(12 * Math.log2(freqHz / targetHz)) < 0.5;
  if (nearest(261.63)) return 196.0; // C4 -> G3
  if (nearest(293.66)) return 220.0; // D4 -> A3
  if (nearest(329.63)) return 261.63; // E4 -> C4 (avoid B)
  if (nearest(392.0)) return isAscending ? 329.63 : 293.66; // G4 -> E4 ascending, else D4
  if (nearest(440.0)) return 329.63; // A4 -> E4
  return clamp(freqHz * 0.75, 82.5, 750);
}

export interface EegSample {
  attention: number;
  meditation: number;
  alpha_beta_ratio: number;
  poorSignal: number;
}

export interface EegModulationMeta {
  regime: string;
  eeg_valid: boolean;
  arousal: number;
  effective_prompt: string;
  role: string;
  musiccoca_cfg: number;
  audio_cfg: number;
  role_cfg: number;
  ai_gain: number;
  duck_db: number;
}

export interface HybridParams {
  conducting?: boolean;
  pluck?: boolean;
  prompt: string;
  role: string;
  musiccocaCfg: number;
  audioCfg: number;
  roleCfg: number;
  stepFrames: 1 | 5;
  eegEnabled?: boolean;
  eeg?: EegSample;
  expressive?: boolean;
  replyLevel?: number;
}

export type ConnectionState =
  | "idle"
  | "connecting"
  | "connected"
  | "failover"
  | "busy"
  | "error";

export interface HybridStats {
  connectionState: ConnectionState;
  statusMessage: string;
  lastRttMs: number | null;
  lastGenerateMs: number | null;
  chunksSent: number;
  chunksReceived: number;
  underruns: number;
  leadRms: number;
  aiRms: number;
  lastError: string | null;
  eegModulation?: EegModulationMeta | null;
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

function dbToLinear(db: number): number {
  return Math.pow(10, db / 20);
}

const EXPR_TRIM_ATTACK_LINEAR = dbToLinear(EXPR_TRIM_ATTACK_DB);
const EXPR_TRIM_SUSTAIN_LINEAR = dbToLinear(EXPR_TRIM_SUSTAIN_DB);

function computeLocalEegArousal(eeg: EegSample | undefined): { arousal: number; valid: boolean } {
  if (!eeg) return { arousal: 0, valid: false };
  const { attention, meditation, alpha_beta_ratio: abRaw, poorSignal } = eeg;
  if (
    !Number.isFinite(attention) ||
    !Number.isFinite(meditation) ||
    !Number.isFinite(abRaw) ||
    !Number.isFinite(poorSignal)
  ) {
    return { arousal: 0, valid: false };
  }
  if (poorSignal < 0 || poorSignal > DEFAULT_POOR_SIGNAL_MAX) {
    return { arousal: 0, valid: false };
  }
  const att = clamp(attention, 0, 100);
  const med = clamp(meditation, 0, 100);
  const attMedAxis = (att - med) / 100;
  const ab = Math.max(abRaw, 1e-3);
  const abAxis = -Math.tanh(Math.log(ab));
  return {
    arousal: clamp(0.6 * attMedAxis + 0.4 * abAxis, -1, 1),
    valid: true,
  };
}

function computeRms(samples: Float32Array): number {
  if (samples.length === 0) return 0;
  let sumSq = 0;
  for (let i = 0; i < samples.length; i++) {
    sumSq += samples[i] * samples[i];
  }
  return Math.sqrt(sumSq / samples.length);
}

function encodeInt16Mono(samples: Float32Array): ArrayBuffer {
  const buf = new ArrayBuffer(samples.length * 2);
  const view = new DataView(buf);
  for (let i = 0; i < samples.length; i++) {
    const clamped = Math.max(-1, Math.min(1, samples[i]));
    view.setInt16(i * 2, Math.round(clamped * 32767), true);
  }
  return buf;
}

// Recover 8–28 ms of headroom without changing pitch. Choose a quiet,
// waveform-matched splice in both channels and crossfade the repeated region.
// The first and last samples stay untouched for gapless adjacent blocks.
function extendBacking(buffer: AudioBuffer, extra: number): void {
  const left = buffer.getChannelData(0);
  const right = buffer.getChannelData(1);
  const fade = 384;
  let best = Infinity;
  let splice = BLOCK_SAMPLES / 2;
  for (let pos = extra + 480; pos < BLOCK_SAMPLES - fade - 480; pos += 8) {
    let error = 0;
    for (let i = pos; i < pos + fade; i += 4) {
      const dl = left[i] - left[i - extra];
      const dr = right[i] - right[i - extra];
      error += dl * dl + dr * dr;
    }
    if (error < best) {
      best = error;
      splice = pos;
    }
  }
  for (const channel of [left, right]) {
    channel.copyWithin(splice + fade, splice + fade - extra, BLOCK_SAMPLES);
    for (let i = 0; i < fade; i++) {
      const j = splice + i;
      channel[j] += (channel[j - extra] - channel[j]) * (i / (fade - 1));
    }
  }
}

interface ReplyMeta {
  chunk_index?: number;
  generate_ms?: number;
  ai_samples?: number;
  ai_channels?: number;
  step_frames?: number;
  eeg_modulation?: EegModulationMeta;
}

/**
 * Dual-path browser audio engine strictly separating:
 * 1) Local clean lead monitoring (zero-latency hover-sustain + clean 48 kHz encoder feed)
 * 2) Remote MRT3 AI accompaniment playback (/hybrid_mrt) with failover
 *
 * AI audio is NEVER routed back into the clean lead buffer sent to the server.
 */
export class HybridAudioEngine {
  private master: DynamicsCompressorNode | null = null;

  private drums = new Set<OscillatorNode>();

  stopDrums() {
    for (const drum of this.drums) drum.stop();
    this.drums.clear();
  }

  recordMix(onFinish: (mix: Blob) => void) {
    const ctx = this.ensureAudioContext();
    const output = ctx.createMediaStreamDestination();
    const master = this.master!;
    const recorder = new MediaRecorder(output.stream);
    const chunks: Blob[] = [];
    recorder.ondataavailable = event => chunks.push(event.data);
    recorder.onstop = () => {
      master.disconnect(output);
      for (const track of output.stream.getTracks()) track.stop();
      onFinish(new Blob(chunks, {type: recorder.mimeType}));
    };
    master.connect(output);
    recorder.start(1000);
    return recorder;
  }

  // Local percussion bypasses the clean PCM conditioning path.
  clockTime(): number {
    return this.ensureAudioContext().currentTime;
  }

  playBeat(at: number, beat: number, strength: number) {
    const ctx = this.audioCtx;
    if (!ctx || !this.master || strength <= 0) return;
    const drum = ctx.createOscillator();
    const gain = ctx.createGain();
    const kick = beat % 2 === 0;
    drum.type = kick ? "sine" : "triangle";
    drum.frequency.setValueAtTime(kick ? 155 : 670, at);
    drum.frequency.exponentialRampToValueAtTime(kick ? 53 : 320, at + 0.06);
    gain.gain.setValueAtTime(0, at);
    gain.gain.linearRampToValueAtTime(strength * (beat === 0 ? .34 : kick ? .23 : .09), at + .003);
    gain.gain.exponentialRampToValueAtTime(.0001, at + (kick ? .22 : .11));
    drum.connect(gain).connect(this.master);
    this.drums.add(drum);
    drum.onended = () => this.drums.delete(drum);
    drum.start(at);
    drum.stop(at + .24);
  }

  private audioCtx: AudioContext | null = null;
  private leadOsc: OscillatorNode | null = null;
  private leadEnv: GainNode | null = null;
  private leadGain: GainNode | null = null;
  private aiInput: GainNode | null = null;
  private aiSubEq: BiquadFilterNode | null = null;
  private aiPrevCutEq: BiquadFilterNode | null = null;
  private aiHarmEq: BiquadFilterNode | null = null;
  private aiOverEq: BiquadFilterNode | null = null;
  private aiAirEq: BiquadFilterNode | null = null;
  private aiExprTrim: GainNode | null = null;
  private aiDynGain: GainNode | null = null;
  private replyOsc: OscillatorNode | null = null;
  private replyEnv: GainNode | null = null;
  private replyTailOsc: OscillatorNode | null = null;
  private replyTailEnv: GainNode | null = null;
  private replyGain: GainNode | null = null;
  private aiGain: GainNode | null = null;

  private targetFreqHz: number | null = null;
  private expressedFreqHz: number | null = null;
  private exprFreqInitialized = false;
  private replyFreqInitialized = false;
  private replyActive = false;
  private lastReplyGain = 0;
  private exprActive = false;
  private lastNoteOnTimeS: number | null = null;
  private lastNoteReleaseTimeS: number | null = null;
  private lastAirGainDb = 0;
  private lastAirFreqHz = EXPR_AIR_BASE_HZ;
  private leadVolume = 0.8;
  private aiVolume = 0.65;
  private eegAiGainScale = 1.0;
  private leadMuted = false;
  private aiMuted = false;

  // Phase-continuous 48 kHz clean lead synthesizer state for server transmission
  private synthPhase = 0;
  private synthFreq = 261.63;
  private synthAmp = 0;

  private ws: WebSocket | null = null;
  private wsUrl = "";
  private running = false;
  private chunkIndex = 0;
  private inFlight = new Map<number, { started: number; timer: number }>();
  private nextSendMs = 0;
  private awaitingBinary = false;
  private pendingMeta: ReplyMeta | null = null;
  private loopTimer = 0;
  private reconnectTimer = 0;
  private aiNextTime = 0;
  private prebuffer = MAX_PREBUFFER_S;
  private activeAiSources = new Set<AudioBufferSourceNode>();

  private getParams: () => HybridParams;
  private onStats: (stats: HybridStats) => void;

  private stats: HybridStats = {
    connectionState: "idle",
    statusMessage: "未连接",
    lastRttMs: null,
    lastGenerateMs: null,
    chunksSent: 0,
    chunksReceived: 0,
    underruns: 0,
    leadRms: 0,
    aiRms: 0,
    lastError: null,
    eegModulation: null,
  };

  constructor(getParams: () => HybridParams, onStats: (stats: HybridStats) => void) {
    this.getParams = getParams;
    this.onStats = onStats;
  }

  private emitStats(patch: Partial<HybridStats>): void {
    this.stats = { ...this.stats, ...patch };
    this.onStats(this.stats);
  }

  private ensureAudioContext(): AudioContext {
    if (this.audioCtx && this.audioCtx.state !== "closed") {
      if (this.audioCtx.state === "suspended") {
        void this.audioCtx.resume();
      }
      return this.audioCtx;
    }

    const ctx = new AudioContext({ sampleRate: SAMPLE_RATE, latencyHint: "interactive" });

    // Soft master limiter to protect ears when summing lead + AI backing
    const limiter = ctx.createDynamicsCompressor();
    limiter.threshold.value = -8;
    limiter.ratio.value = 10;
    limiter.attack.value = 0.003;
    limiter.release.value = 0.1;
    limiter.connect(ctx.destination);
    this.master = limiter;

    // Local clean lead path (warm bowed harmonic tone)
    const wave = ctx.createPeriodicWave(
      new Float32Array(6),
      new Float32Array([0, 1, 0.35, 0.16, 0.08, 0.04]),
    );
    const osc = ctx.createOscillator();
    osc.setPeriodicWave(wave);
    osc.frequency.value = this.synthFreq;

    const env = ctx.createGain();
    env.gain.value = 0;

    const leadGain = ctx.createGain();
    leadGain.gain.value = this.leadMuted ? 0 : this.leadVolume;

    osc.connect(env).connect(leadGain).connect(limiter);
    osc.start();

    // Separate AI accompaniment return path (strictly never fed back).
    // Expressive EQ chain defaults to neutral 0 dB / unity trim and is only
    // animated when HybridParams.expressive is enabled.
    const aiInput = ctx.createGain();
    aiInput.gain.value = 1.0;

    const aiSubEq = ctx.createBiquadFilter();
    aiSubEq.type = "peaking";
    aiSubEq.frequency.value = this.synthFreq * 0.5;
    aiSubEq.Q.value = EXPR_SUB_Q;
    aiSubEq.gain.value = 0;

    // Narrow dip to suppress the previous note's fundamental tail on transitions
    // without carving into adjacent notes (e.g. G4 392 Hz vs A4 440 Hz).
    const aiPrevCutEq = ctx.createBiquadFilter();
    aiPrevCutEq.type = "peaking";
    aiPrevCutEq.frequency.value = this.synthFreq;
    aiPrevCutEq.Q.value = EXPR_PREV_CUT_Q;
    aiPrevCutEq.gain.value = 0;

    const aiHarmEq = ctx.createBiquadFilter();
    aiHarmEq.type = "peaking";
    aiHarmEq.frequency.value = this.synthFreq * 1.5;
    aiHarmEq.Q.value = EXPR_HARM_Q;
    aiHarmEq.gain.value = 0;

    const aiOverEq = ctx.createBiquadFilter();
    aiOverEq.type = "peaking";
    aiOverEq.frequency.value = this.synthFreq * 2.0;
    aiOverEq.Q.value = EXPR_OVER_Q;
    aiOverEq.gain.value = 0;

    const aiAirEq = ctx.createBiquadFilter();
    aiAirEq.type = "highshelf";
    aiAirEq.frequency.value = EXPR_AIR_BASE_HZ;
    aiAirEq.gain.value = 0;

    const aiExprTrim = ctx.createGain();
    aiExprTrim.gain.value = 1.0;

    // Independent phrase-dynamics gain node (strictly <= 1.0, never amplifies).
    const aiDynGain = ctx.createGain();
    aiDynGain.gain.value = 1.0;

    // Local soft plucked reply voice (fed into replyGain -> aiGain so replyLevel
    // updates smoothly in real time without re-triggering envelopes; strictly
    // never sent back to MRT3 or mixed into the clean lead path).
    const replyWave = ctx.createPeriodicWave(
      new Float32Array(4),
      new Float32Array([0, 1, 0.32, 0.08]),
    );
    const replyOsc = ctx.createOscillator();
    replyOsc.setPeriodicWave(replyWave);
    replyOsc.frequency.value = this.synthFreq * 0.5;
    const replyEnv = ctx.createGain();
    replyEnv.gain.value = 0;
    replyOsc.connect(replyEnv);
    replyOsc.start();

    // Independent darker, softer waveform for the delayed open-5th echo.
    const replyTailWave = ctx.createPeriodicWave(
      new Float32Array(4),
      new Float32Array([0, 1, 0.1, 0.02]),
    );
    const replyTailOsc = ctx.createOscillator();
    replyTailOsc.setPeriodicWave(replyTailWave);
    replyTailOsc.frequency.value = this.synthFreq * 0.75;
    const replyTailEnv = ctx.createGain();
    replyTailEnv.gain.value = 0;
    replyTailOsc.connect(replyTailEnv);
    replyTailOsc.start();

    const replyGain = ctx.createGain();
    replyGain.gain.value = 0;

    const aiGain = ctx.createGain();
    aiGain.gain.value = this.aiMuted ? 0 : this.aiVolume;
    aiInput
      .connect(aiSubEq)
      .connect(aiPrevCutEq)
      .connect(aiHarmEq)
      .connect(aiOverEq)
      .connect(aiAirEq)
      .connect(aiExprTrim)
      .connect(aiDynGain)
      .connect(aiGain)
      .connect(limiter);
    replyEnv.connect(replyGain);
    replyTailEnv.connect(replyGain);
    replyGain.connect(aiGain);

    this.audioCtx = ctx;
    this.leadOsc = osc;
    this.leadEnv = env;
    this.leadGain = leadGain;
    this.aiInput = aiInput;
    this.aiSubEq = aiSubEq;
    this.aiPrevCutEq = aiPrevCutEq;
    this.aiHarmEq = aiHarmEq;
    this.aiOverEq = aiOverEq;
    this.aiAirEq = aiAirEq;
    this.aiExprTrim = aiExprTrim;
    this.aiDynGain = aiDynGain;
    this.replyOsc = replyOsc;
    this.replyEnv = replyEnv;
    this.replyTailOsc = replyTailOsc;
    this.replyTailEnv = replyTailEnv;
    this.replyGain = replyGain;
    this.aiGain = aiGain;
    return ctx;
  }

  private cancelAudioParam(param: AudioParam | undefined, now: number): void {
    if (!param) return;
    const withHold = param as AudioParam & {
      cancelAndHoldAtTime?: (cancelTime: number) => AudioParam;
    };
    if (typeof withHold.cancelAndHoldAtTime === "function") {
      withHold.cancelAndHoldAtTime(now);
      return;
    }
    param.cancelScheduledValues?.(now);
    if (typeof param.value === "number" && Number.isFinite(param.value)) {
      param.setValueAtTime?.(param.value, now);
    }
  }

  private resolveActiveArousal(
    params: HybridParams,
    meta: EegModulationMeta | null = this.stats.eegModulation ?? null,
  ): number {
    if (!params.expressive || !params.eegEnabled) return 0;
    if (params.eeg) {
      const local = computeLocalEegArousal(params.eeg);
      return local.valid ? local.arousal : 0;
    }
    if (meta && meta.eeg_valid && Number.isFinite(meta.arousal)) {
      return clamp(meta.arousal, -1, 1);
    }
    return 0;
  }

  private hasExpressionNodes(): boolean {
    return Boolean(
      this.aiSubEq &&
        this.aiPrevCutEq &&
        this.aiHarmEq &&
        this.aiOverEq &&
        this.aiAirEq &&
        this.aiExprTrim &&
        this.aiDynGain,
    );
  }

  private schedulePrevTailCut(prevFreqHz: number | null, newFreqHz: number, now: number): void {
    const cutEq = this.aiPrevCutEq;
    if (!cutEq) return;
    this.cancelAudioParam(cutEq.gain, now);
    if (prevFreqHz === null || !Number.isFinite(prevFreqHz) || prevFreqHz <= 0) {
      cutEq.gain?.setTargetAtTime?.(0, now, EXPR_OFF_TAU_S);
      return;
    }
    const prevFund = clamp(prevFreqHz, 55, 2000);
    const newFund = clamp(newFreqHz, 55, 2000);
    const ratio = Math.max(newFund / prevFund, prevFund / newFund);
    if (ratio < EXPR_PREV_CUT_MIN_RATIO) {
      cutEq.gain?.setTargetAtTime?.(0, now, EXPR_OFF_TAU_S);
      return;
    }
    this.cancelAudioParam(cutEq.frequency, now);
    cutEq.frequency?.setValueAtTime?.(prevFund, now);
    this.cancelAudioParam(cutEq.Q, now);
    cutEq.Q?.setValueAtTime?.(EXPR_PREV_CUT_Q, now);
    cutEq.gain?.setTargetAtTime?.(EXPR_PREV_CUT_DB, now, EXPR_PREV_CUT_ATTACK_TAU_S);
    cutEq.gain?.setTargetAtTime?.(0, now + EXPR_PREV_CUT_DECAY_DELAY_S, EXPR_PREV_CUT_DECAY_TAU_S);
  }

  private resolveReplyLevel(params: HybridParams): number {
    if (!params.expressive) return 0;
    const raw = params.replyLevel;
    if (typeof raw !== "number" || !Number.isFinite(raw) || raw <= 0) return 0;
    return clamp(raw, 0, 1);
  }

  private hasReplyNodes(): boolean {
    return Boolean(
      this.replyOsc &&
        this.replyEnv &&
        this.replyTailOsc &&
        this.replyTailEnv &&
        this.replyGain,
    );
  }

  private syncReplyGain(replyLevel: number, now: number): void {
    const bus = this.replyGain?.gain;
    if (!bus) return;
    if (Math.abs(replyLevel - this.lastReplyGain) < 1e-4) return;
    this.cancelAudioParam(bus, now);
    bus.setTargetAtTime?.(replyLevel, now, REPLY_LEVEL_TAU_S);
    this.lastReplyGain = replyLevel;
  }

  private scheduleReply(
    freqHz: number,
    prevFreqHz: number | null,
    now: number,
    isRapid: boolean,
    replyLevel: number,
    afterRest: boolean,
  ): void {
    if (!this.hasReplyNodes() || !Number.isFinite(freqHz) || freqHz <= 0 || replyLevel <= 0) {
      return;
    }
    this.syncReplyGain(replyLevel, now);

    const isAscending = !afterRest && prevFreqHz !== null && freqHz > prevFreqHz + 0.5;
    const isDescending = !afterRest && prevFreqHz !== null && freqHz < prevFreqHz - 0.5;
    const subHz = clamp(freqHz * 0.5, 55, 500);
    const answerHz = resolveReplyAnswerHz(freqHz, isAscending);
    const env = this.replyEnv!.gain;
    const tailEnv = this.replyTailEnv!.gain;
    // Drop envelopes quickly before switching pitch so rapid changes never glide/squeal.
    this.cancelAudioParam(env, now);
    env?.setTargetAtTime?.(0, now, REPLY_PRE_SWITCH_DROP_TAU_S);
    this.cancelAudioParam(tailEnv, now);
    tailEnv?.setTargetAtTime?.(0, now, REPLY_PRE_SWITCH_DROP_TAU_S);

    this.cancelAudioParam(this.replyOsc!.frequency, now);
    this.cancelAudioParam(this.replyTailOsc!.frequency, now);
    const freqTime = this.replyFreqInitialized ? now + REPLY_FREQ_SWITCH_DELAY_S : now;
    this.replyOsc!.frequency?.setValueAtTime?.(subHz, freqTime);
    this.replyTailOsc!.frequency?.setValueAtTime?.(answerHz, freqTime);
    this.replyFreqInitialized = true;

    const primaryPeak = isRapid ? REPLY_BASE_PEAK * REPLY_FAST_SCALE : REPLY_BASE_PEAK;
    env?.setTargetAtTime?.(primaryPeak, now + REPLY_DELAY_S, REPLY_ATTACK_TAU_S);
    env?.setTargetAtTime?.(0, now + REPLY_DELAY_S + REPLY_HOLD_S, REPLY_DECAY_TAU_S);

    const echoDelay = isRapid
      ? REPLY_ECHO_DELAY_FAST_S
      : afterRest
        ? REPLY_ECHO_DELAY_S
        : isAscending
          ? REPLY_ECHO_DELAY_ASC_S
          : isDescending
            ? REPLY_ECHO_DELAY_DESC_S
            : REPLY_ECHO_DELAY_S;
    const tailPeak = REPLY_BASE_PEAK * (isRapid ? REPLY_ECHO_FAST_SCALE : REPLY_ECHO_SCALE);
    tailEnv?.setTargetAtTime?.(tailPeak, now + echoDelay, REPLY_ECHO_ATTACK_TAU_S);
    tailEnv?.setTargetAtTime?.(
      0,
      now + echoDelay + REPLY_ECHO_HOLD_S,
      REPLY_ECHO_DECAY_TAU_S,
    );
    this.replyActive = true;
  }

  private silenceReply(now: number, tauS: number = REPLY_CANCEL_TAU_S, zeroBus = false): void {
    if (!this.hasReplyNodes()) {
      this.replyActive = false;
      if (zeroBus) this.lastReplyGain = 0;
      return;
    }
    if (zeroBus) {
      this.syncReplyGain(0, now);
    }
    if (!this.replyActive) return;
    const env = this.replyEnv!.gain;
    const tailEnv = this.replyTailEnv!.gain;
    this.cancelAudioParam(env, now);
    env?.setTargetAtTime?.(0, now, tauS);
    this.cancelAudioParam(tailEnv, now);
    tailEnv?.setTargetAtTime?.(0, now, tauS);
    this.replyActive = false;
  }

  private scheduleNoteExpression(freqHz: number, now: number, replyLevel: number): void {
    if (!this.hasExpressionNodes() || !Number.isFinite(freqHz) || freqHz <= 0) return;
    const prevFreqHz = this.expressedFreqHz;
    const subFreq = clamp(freqHz * 0.5, 55, 500);
    const harmFreq = clamp(freqHz * 1.5, 165, 3000);
    const overFreq = clamp(freqHz * 2.0, 220, 4000);

    const freqTargets: Array<[BiquadFilterNode, number]> = [
      [this.aiSubEq!, subFreq],
      [this.aiHarmEq!, harmFreq],
      [this.aiOverEq!, overFreq],
    ];
    for (const [filter, targetHz] of freqTargets) {
      this.cancelAudioParam(filter.frequency, now);
      if (!this.exprFreqInitialized) {
        filter.frequency?.setValueAtTime?.(targetHz, now);
      } else {
        filter.frequency?.setTargetAtTime?.(targetHz, now, EXPR_FREQ_GLIDE_TAU_S);
      }
    }
    this.exprFreqInitialized = true;
    this.schedulePrevTailCut(prevFreqHz, freqHz, now);

    // Fixed absolute ceilings + cancel-before-schedule guarantee rapid note
    // changes never accumulate gain or automation events.
    const gainTargets: Array<[AudioParam | undefined, number, number]> = [
      [this.aiSubEq!.gain, EXPR_SUB_ATTACK_DB, EXPR_SUB_SUSTAIN_DB],
      [this.aiHarmEq!.gain, EXPR_HARM_ATTACK_DB, EXPR_HARM_SUSTAIN_DB],
      [this.aiOverEq!.gain, EXPR_OVER_ATTACK_DB, EXPR_OVER_SUSTAIN_DB],
      [this.aiExprTrim!.gain, EXPR_TRIM_ATTACK_LINEAR, EXPR_TRIM_SUSTAIN_LINEAR],
    ];
    for (const [param, attack, sustain] of gainTargets) {
      if (!param) continue;
      this.cancelAudioParam(param, now);
      param.setTargetAtTime?.(attack, now, EXPR_ATTACK_TAU_S);
      param.setTargetAtTime?.(sustain, now + EXPR_DECAY_DELAY_S, EXPR_CONVERGE_TAU_S);
    }

    // Phrase dynamics strictly on AudioParam timeline (no timers, <= 1.0).
    const isRapid =
      this.lastNoteOnTimeS !== null &&
      now >= this.lastNoteOnTimeS &&
      now - this.lastNoteOnTimeS < DYN_FAST_NOTE_GAP_S;
    const afterRest =
      prevFreqHz === null || this.lastNoteOnTimeS === null || this.lastNoteReleaseTimeS !== null;
    const fromIdleFade =
      prevFreqHz === null &&
      this.lastNoteReleaseTimeS !== null &&
      now - this.lastNoteReleaseTimeS >= DYN_IDLE_FADE_DELAY_S;
    const targetDyn = isRapid ? DYN_FAST_PLAY_GAIN : DYN_PLAY_GAIN;
    const attackTau = fromIdleFade ? DYN_REENTRY_FROM_IDLE_TAU_S : DYN_REENTRY_TAU_S;
    const dynGain = this.aiDynGain!.gain;
    this.cancelAudioParam(dynGain, now);
    dynGain?.setTargetAtTime?.(targetDyn, now, attackTau);
    dynGain?.setTargetAtTime?.(1.0, now + DYN_LONG_HOLD_DELAY_S, DYN_LONG_HOLD_TAU_S);

    this.lastNoteOnTimeS = now;
    this.lastNoteReleaseTimeS = null;
    this.expressedFreqHz = freqHz;
    if (replyLevel > 0) {
      this.scheduleReply(freqHz, prevFreqHz, now, isRapid, replyLevel, afterRest);
    } else {
      this.silenceReply(now);
    }
  }

  private releaseNoteExpression(now: number, tauS: number, scheduleIdleFade = true): void {
    this.silenceReply(now, REPLY_CANCEL_TAU_S);
    if (!this.hasExpressionNodes()) return;
    if (this.expressedFreqHz === null) return;
    const gainTargets: Array<[AudioParam | undefined, number]> = [
      [this.aiSubEq!.gain, 0],
      [this.aiPrevCutEq!.gain, 0],
      [this.aiHarmEq!.gain, 0],
      [this.aiOverEq!.gain, 0],
      [this.aiExprTrim!.gain, 1.0],
    ];
    for (const [param, target] of gainTargets) {
      if (!param) continue;
      this.cancelAudioParam(param, now);
      param.setTargetAtTime?.(target, now, tauS);
    }

    const dynGain = this.aiDynGain!.gain;
    this.cancelAudioParam(dynGain, now);
    if (scheduleIdleFade) {
      // Hold briefly so short releases do not pump; then bloom back to 1.0
      // and gradually fade down if the pause lasts longer than ~3 seconds.
      dynGain?.setTargetAtTime?.(1.0, now + DYN_RELEASE_DELAY_S, DYN_BLOOM_TAU_S);
      dynGain?.setTargetAtTime?.(
        DYN_IDLE_FADE_GAIN,
        now + DYN_IDLE_FADE_DELAY_S,
        DYN_IDLE_FADE_TAU_S,
      );
      this.lastNoteReleaseTimeS = now;
    } else {
      dynGain?.setTargetAtTime?.(1.0, now, tauS);
      this.lastNoteOnTimeS = null;
      this.lastNoteReleaseTimeS = null;
    }
    this.expressedFreqHz = null;
  }

  private syncExpressionColor(
    now: number,
    params: HybridParams,
    meta: EegModulationMeta | null = this.stats.eegModulation ?? null,
    tauS: number = EXPR_AIR_COLOR_TAU_S,
  ): void {
    if (!this.aiAirEq) return;
    const arousal = this.resolveActiveArousal(params, meta);
    const targetGainDb =
      arousal >= 0 ? arousal * EXPR_AIR_POS_MAX_DB : arousal * EXPR_AIR_NEG_MAX_DB;
    const targetFreqHz =
      arousal >= 0 ? EXPR_AIR_BASE_HZ + arousal * 600 : EXPR_AIR_BASE_HZ + arousal * 400;

    if (
      Math.abs(targetGainDb - this.lastAirGainDb) < 1e-3 &&
      Math.abs(targetFreqHz - this.lastAirFreqHz) < 0.5
    ) {
      return;
    }

    this.cancelAudioParam(this.aiAirEq.frequency, now);
    this.aiAirEq.frequency?.setTargetAtTime?.(targetFreqHz, now, tauS);
    this.cancelAudioParam(this.aiAirEq.gain, now);
    this.aiAirEq.gain?.setTargetAtTime?.(targetGainDb, now, tauS);
    this.lastAirGainDb = targetGainDb;
    this.lastAirFreqHz = targetFreqHz;
  }

  private resetExpressionToNeutral(tauS: number): void {
    this.exprActive = false;
    const ctx = this.audioCtx;
    if (!ctx || !this.hasExpressionNodes()) {
      this.expressedFreqHz = null;
      this.lastNoteOnTimeS = null;
      this.lastNoteReleaseTimeS = null;
      this.lastAirGainDb = 0;
      this.lastAirFreqHz = EXPR_AIR_BASE_HZ;
      return;
    }
    const now = ctx.currentTime;
    const hadHeldNote = this.expressedFreqHz !== null;
    this.releaseNoteExpression(now, tauS, false);
    this.silenceReply(now, REPLY_CANCEL_TAU_S, true);
    if (!hadHeldNote && this.lastNoteReleaseTimeS !== null) {
      this.cancelAudioParam(this.aiDynGain!.gain, now);
      this.aiDynGain!.gain?.setTargetAtTime?.(1.0, now, tauS);
    }
    this.lastNoteOnTimeS = null;
    this.lastNoteReleaseTimeS = null;
    if (this.lastAirGainDb !== 0 || this.lastAirFreqHz !== EXPR_AIR_BASE_HZ) {
      this.cancelAudioParam(this.aiAirEq!.frequency, now);
      this.aiAirEq!.frequency?.setTargetAtTime?.(EXPR_AIR_BASE_HZ, now, tauS);
      this.cancelAudioParam(this.aiAirEq!.gain, now);
      this.aiAirEq!.gain?.setTargetAtTime?.(0, now, tauS);
      this.lastAirGainDb = 0;
      this.lastAirFreqHz = EXPR_AIR_BASE_HZ;
    }
  }

  /**
   * Re-read HybridParams (expressive / EEG) and smoothly update the MRT3
   * accompaniment EQ state without touching the clean lead path or muting.
   */
  refreshExpression(): void {
    const params = this.getParams();
    const enabled = Boolean(params.expressive);
    const ctx = this.audioCtx;
    if (!ctx || !this.hasExpressionNodes()) {
      this.exprActive = enabled;
      if (!enabled) {
        this.expressedFreqHz = null;
        this.lastAirGainDb = 0;
        this.lastAirFreqHz = EXPR_AIR_BASE_HZ;
      }
      return;
    }

    const now = ctx.currentTime;
    if (!enabled) {
      if (
        this.exprActive ||
        this.expressedFreqHz !== null ||
        this.lastAirGainDb !== 0 ||
        this.lastAirFreqHz !== EXPR_AIR_BASE_HZ
      ) {
        this.resetExpressionToNeutral(EXPR_OFF_TAU_S);
      }
      return;
    }

    this.exprActive = true;
    const replyLevel = this.resolveReplyLevel(params);
    this.syncExpressionColor(now, params);
    this.syncReplyGain(replyLevel, now);
    if (this.targetFreqHz === null) {
      this.releaseNoteExpression(now, EXPR_RELEASE_TAU_S);
      if (replyLevel === 0) this.silenceReply(now, REPLY_CANCEL_TAU_S, true);
    } else if (
      this.expressedFreqHz === null ||
      Math.abs(this.targetFreqHz - this.expressedFreqHz) > 0.01
    ) {
      this.scheduleNoteExpression(this.targetFreqHz, now, replyLevel);
    } else if (replyLevel > 0 && !this.replyActive) {
      const afterRest = this.lastNoteReleaseTimeS !== null || this.lastNoteOnTimeS === null;
      this.scheduleReply(this.targetFreqHz, null, now, false, replyLevel, afterRest);
    } else if (replyLevel === 0 && this.replyActive) {
      this.silenceReply(now, REPLY_CANCEL_TAU_S, true);
    }
  }

  setLeadNote(freqHz: number | null): void {
    this.targetFreqHz = freqHz;
    // Allow immediate local audition even before connecting to the remote server
    const ctx = this.audioCtx;
    if (!ctx && freqHz !== null) {
      this.ensureAudioContext();
    }
    const activeCtx = this.audioCtx;
    if (!activeCtx || !this.leadOsc || !this.leadEnv) return;
    if (activeCtx.state === "suspended" && freqHz !== null) {
      void activeCtx.resume();
    }

    const now = activeCtx.currentTime;
    if (freqHz === null) {
      this.leadEnv.gain.cancelScheduledValues(now);
      this.leadEnv.gain.setTargetAtTime(0, now, 0.025);
    } else {
      this.leadOsc.frequency.cancelScheduledValues(now);
      this.leadOsc.frequency.setTargetAtTime(freqHz, now, 0.012);
      this.leadEnv.gain.cancelScheduledValues(now);
      // Short pick attack over a sustained fundamental. The guide PCM stays clean.
      if (this.getParams().pluck) {
        this.leadEnv.gain.setTargetAtTime(.55, now, .004);
        this.leadEnv.gain.setTargetAtTime(.24, now+.022, .125);
      } else {
        this.leadEnv.gain.setTargetAtTime(0.32, now, 0.018);
      }
    }

    this.refreshExpression();
  }

  private applyAiGain(now?: number): void {
    const ctx = this.audioCtx;
    if (!ctx || !this.aiGain) return;
    const t = now ?? ctx.currentTime;
    const target = this.aiMuted
      ? 0
      : Math.min(1.4, Math.max(0, this.aiVolume * this.eegAiGainScale));
    this.aiGain.gain?.setTargetAtTime?.(target, t, 0.04);
  }

  setMixer(leadVolume: number, aiVolume: number, leadMuted: boolean, aiMuted: boolean): void {
    this.leadVolume = leadVolume;
    this.aiVolume = aiVolume;
    this.leadMuted = leadMuted;
    this.aiMuted = aiMuted;
    const ctx = this.audioCtx;
    if (!ctx) return;
    const now = ctx.currentTime;
    this.leadGain?.gain.setTargetAtTime(leadMuted ? 0 : leadVolume, now, 0.015);
    this.applyAiGain(now);
  }

  start(wsUrl: string): void {
    this.stop();
    this.wsUrl = wsUrl;
    this.running = true;
    this.chunkIndex = 0;
    this.aiNextTime = 0;
    this.ensureAudioContext();
    this.setLeadNote(this.targetFreqHz);
    this.emitStats({
      connectionState: "connecting",
      statusMessage: "正在连接服务器…",
      lastRttMs: null,
      lastGenerateMs: null,
      chunksSent: 0,
      chunksReceived: 0,
      underruns: 0,
      aiRms: 0,
      lastError: null,
    });
    this.connectSocket();
    this.scheduleNextTick(0);
  }

  stop(): void {
    this.running = false;
    window.clearTimeout(this.loopTimer);
    window.clearTimeout(this.reconnectTimer);
    this.clearRequests();
    this.awaitingBinary = false;
    this.pendingMeta = null;

    if (this.ws) {
      const sock = this.ws;
      this.ws = null;
      sock.onopen = null;
      sock.onmessage = null;
      sock.onclose = null;
      sock.onerror = null;
      if (sock.readyState === WebSocket.OPEN || sock.readyState === WebSocket.CONNECTING) {
        sock.close(1000, "client stop");
      }
    }

    for (const src of this.activeAiSources) {
      try {
        src.stop();
      } catch {
        // already stopped
      }
    }
    this.activeAiSources.clear();
    this.aiNextTime = 0;
    this.eegAiGainScale = 1.0;
    this.applyAiGain();
    this.resetExpressionToNeutral(EXPR_OFF_TAU_S);

    this.emitStats({
      connectionState: "idle",
      statusMessage: "已停止（本地主音仍可单独试奏）",
      aiRms: 0,
      eegModulation: null,
    });
  }

  dispose(): void {
    this.stopDrums();
    this.stop();
    if (this.audioCtx) {
      const ctx = this.audioCtx;
      this.audioCtx = null;
      this.leadOsc = null;
      this.leadEnv = null;
      this.leadGain = null;
      this.master = null;
      this.aiInput = null;
      this.aiSubEq = null;
      this.aiPrevCutEq = null;
      this.aiHarmEq = null;
      this.aiOverEq = null;
      this.aiAirEq = null;
      this.aiExprTrim = null;
      this.aiDynGain = null;
      this.replyOsc = null;
      this.replyEnv = null;
      this.replyTailOsc = null;
      this.replyTailEnv = null;
      this.replyGain = null;
      this.aiGain = null;
      this.expressedFreqHz = null;
      this.exprFreqInitialized = false;
      this.replyFreqInitialized = false;
      this.replyActive = false;
      this.lastReplyGain = 0;
      this.exprActive = false;
      this.lastNoteOnTimeS = null;
      this.lastNoteReleaseTimeS = null;
      this.lastAirGainDb = 0;
      this.lastAirFreqHz = EXPR_AIR_BASE_HZ;
      void ctx.close();
    }
  }

  private connectSocket(): void {
    if (!this.running) return;
    let sock: WebSocket;
    try {
      sock = new WebSocket(this.wsUrl);
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      this.emitStats({
        connectionState: "error",
        statusMessage: "WebSocket 地址无效",
        lastError: msg,
      });
      this.running = false;
      return;
    }

    sock.binaryType = "arraybuffer";
    this.ws = sock;

    sock.onopen = () => {
      if (!this.running || this.ws !== sock) return;
      this.clearRequests();
      this.awaitingBinary = false;
      this.pendingMeta = null;
      this.aiNextTime = 0;
      this.emitStats({
        connectionState: "connected",
        statusMessage: "已连接 · 实时双路合奏中",
        lastError: null,
      });
      this.scheduleNextTick(0);
    };

    sock.onmessage = (event) => {
      if (!this.running || this.ws !== sock) return;
      if (!this.awaitingBinary && typeof event.data === "string") {
        try {
          this.pendingMeta = JSON.parse(event.data) as ReplyMeta;
          this.awaitingBinary = true;
        } catch {
          this.handleSocketFailure("收到无效的元数据 JSON", false);
        }
        return;
      }

      if (this.awaitingBinary && event.data instanceof ArrayBuffer) {
        const meta = this.pendingMeta;
        const index = this.inFlight.keys().next().value;
        if (index === undefined || meta?.chunk_index !== index ||
            event.data.byteLength !== BLOCK_SAMPLES * 4) {
          this.handleSocketFailure("伴奏数据顺序或长度异常", false);
          return;
        }
        const request = this.inFlight.get(index)!;
        window.clearTimeout(request.timer);
        this.inFlight.delete(index);
        this.pendingMeta = null;
        this.awaitingBinary = false;
        const rttMs = Math.round(performance.now() - request.started);
        // Keep one block on fast links. A delayed first reply needs more
        // jitter tolerance, but never accumulate an unbounded startup delay.
        if (this.aiNextTime === 0) {
          this.prebuffer = Math.min(MAX_PREBUFFER_S, Math.max(BLOCK_DURATION_S, rttMs / 1000));
        }
        const aiRms = this.scheduleAiPcm(event.data);
        const eegMod = meta?.eeg_modulation ?? null;
        this.eegAiGainScale =
          eegMod && typeof eegMod.ai_gain === "number"
            ? Math.max(0.35, Math.min(1.5, eegMod.ai_gain / 0.65))
            : 1.0;
        this.applyAiGain();
        const params = this.getParams();
        if (params.expressive && this.audioCtx && this.hasExpressionNodes()) {
          this.exprActive = true;
          this.syncExpressionColor(this.audioCtx.currentTime, params, eegMod);
        }
        this.emitStats({
          connectionState: "connected",
          statusMessage: "实时双路合奏中",
          lastRttMs: rttMs,
          lastGenerateMs:
            typeof meta?.generate_ms === "number" ? Math.round(meta.generate_ms) : null,
          chunksReceived: this.stats.chunksReceived + 1,
          aiRms,
          lastError: null,
          eegModulation: eegMod,
        });
        if (this.inFlight.size === MAX_IN_FLIGHT - 1) {
          this.scheduleNextTick(Math.max(0, this.nextSendMs - performance.now()));
        }
        return;
      }

      this.handleSocketFailure("收到异常的 WebSocket 帧类型", false);
    };

    sock.onerror = () => {
      if (!this.running || this.ws !== sock) return;
      this.emitStats({
        lastError: "连接失败（请确认服务器已启动且 Tailscale 可达）",
      });
    };

    sock.onclose = (event) => {
      if (!this.running || this.ws !== sock) return;
      this.ws = null;
      this.clearRequests();
      this.awaitingBinary = false;
      this.pendingMeta = null;

      if (event.code === 1013) {
        this.emitStats({
          connectionState: "busy",
          statusMessage: "服务器正被其他客户端占用 (1013)",
          lastError: event.reason || "Busy",
          aiRms: 0,
        });
        this.running = false;
        return;
      }

      const reason =
        event.code === 1008
          ? `协议/Host 被拒 (1008): ${event.reason}`
          : event.code === 1006
            ? "连接断开或被拦截（请确认端口开放与 allowed_hosts）"
            : event.reason || `连接关闭 (${event.code})`;
      this.scheduleReconnect(reason);
    };
  }

  private handleSocketFailure(reason: string, fatal: boolean): void {
    if (this.ws) {
      const sock = this.ws;
      this.ws = null;
      sock.onopen = null;
      sock.onmessage = null;
      sock.onclose = null;
      sock.onerror = null;
      sock.close();
    }
    this.clearRequests();
    this.awaitingBinary = false;
    this.pendingMeta = null;

    if (fatal) {
      this.running = false;
      this.emitStats({
        connectionState: "error",
        statusMessage: reason,
        lastError: reason,
        aiRms: 0,
      });
      return;
    }
    this.scheduleReconnect(reason);
  }

  private scheduleReconnect(reason: string): void {
    if (!this.running) return;
    this.emitStats({
      connectionState: "failover",
      statusMessage: "断连回退中 · 本地主音继续，正在重连…",
      underruns: this.stats.underruns + 1,
      lastError: reason,
      aiRms: 0,
    });
    window.clearTimeout(this.reconnectTimer);
    this.reconnectTimer = window.setTimeout(() => {
      if (this.running) this.connectSocket();
    }, 1500);
  }

  private clearRequests(): void {
    for (const request of this.inFlight.values()) window.clearTimeout(request.timer);
    this.inFlight.clear();
    this.nextSendMs = performance.now();
  }

  private scheduleNextTick(delayMs: number): void {
    window.clearTimeout(this.loopTimer);
    if (!this.running) return;
    this.loopTimer = window.setTimeout(() => this.sendNextChunk(), delayMs);
  }

  private generateCleanLeadBlock(): Float32Array {
    const out = new Float32Array(BLOCK_SAMPLES);
    const freqAlpha = 1 - Math.exp(-1 / (SAMPLE_RATE * 0.012));
    const ampAlpha = 1 - Math.exp(-1 / (SAMPLE_RATE * 0.018));
    const targetAmp = this.targetFreqHz === null ? 0 : 0.35;
    const targetFreq = this.targetFreqHz ?? this.synthFreq;

    for (let i = 0; i < BLOCK_SAMPLES; i++) {
      this.synthFreq += (targetFreq - this.synthFreq) * freqAlpha;
      this.synthAmp += (targetAmp - this.synthAmp) * ampAlpha;
      this.synthPhase += (2 * Math.PI * this.synthFreq) / SAMPLE_RATE;
      if (this.synthPhase >= 2 * Math.PI) {
        this.synthPhase -= 2 * Math.PI;
      }
      if (this.synthAmp < 1e-5) {
        out[i] = 0;
        continue;
      }
      const s =
        Math.sin(this.synthPhase) +
        0.35 * Math.sin(2 * this.synthPhase) +
        0.16 * Math.sin(3 * this.synthPhase) +
        0.08 * Math.sin(4 * this.synthPhase);
      // Normalize harmonic sum (~1.38 peak) before scaling by envelope
      out[i] = (s / 1.45) * this.synthAmp;
    }
    return out;
  }

  private sendNextChunk(): void {
    if (!this.running || this.inFlight.size >= MAX_IN_FLIGHT) return;
    const sock = this.ws;
    if (!sock || sock.readyState !== WebSocket.OPEN) return;

    const leadBlock = this.generateCleanLeadBlock();
    const leadRms = computeRms(leadBlock);
    const pcmBytes = encodeInt16Mono(leadBlock);
    const params = this.getParams();

    const chunkIndex = this.chunkIndex++;
    const header: Record<string, unknown> = {
      chunk_index: chunkIndex,
      t_capture: Date.now() / 1000,
      source: "user_lead",
      prompt: params.prompt.trim() || "warm ambient piano and soft strings",
      role: params.role,
      musiccoca_cfg: params.musiccocaCfg,
      audio_cfg: params.audioCfg,
      role_cfg: params.roleCfg,
      lead_channels: 1,
      lead_samples: BLOCK_SAMPLES,
      step_frames: params.stepFrames,
    };
    if (params.conducting) header.conducting = true;
    if (params.eegEnabled && params.eeg) {
      header.eeg_enabled = true;
      header.eeg = params.eeg;
    }

    try {
      const started = performance.now();
      const timer = window.setTimeout(() => {
        if (this.running && this.ws === sock && this.inFlight.has(chunkIndex)) {
          this.handleSocketFailure("服务端响应超时，触发断连回退", false);
        }
      }, this.stats.chunksReceived === 0 ? 10000 : 4000);
      this.inFlight.set(chunkIndex, { started, timer });
      sock.send(JSON.stringify(header));
      sock.send(pcmBytes);
      this.emitStats({
        chunksSent: this.stats.chunksSent + 1,
        leadRms,
      });

      // Correct timer drift while limiting catch-up bursts after a suspended tab.
      this.nextSendMs = Math.max(this.nextSendMs + BLOCK_DURATION_S * 1000, started + 100);
      if (this.inFlight.size < MAX_IN_FLIGHT) {
        this.scheduleNextTick(Math.max(0, this.nextSendMs - performance.now()));
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      this.handleSocketFailure(`发送失败: ${msg}`, false);
    }
  }

  private scheduleAiPcm(rawBuffer: ArrayBuffer): number {
    const ctx = this.audioCtx;
    const aiGain = this.aiGain;
    if (!ctx || !aiGain) return 0;

    const view = new DataView(rawBuffer);
    const totalSamples = Math.floor(rawBuffer.byteLength / 2);
    const frames = Math.floor(totalSamples / 2);
    if (frames <= 0) return 0;

    const headroom = this.aiNextTime - ctx.currentTime;
    const lowWater = this.prebuffer * 2 / 3;
    const extra = headroom < 0.005 || headroom >= lowWater ? 0
      : Math.round(SAMPLE_RATE * Math.min(0.028, Math.max(0.008, (lowWater - headroom) / 6)));
    const buffer = ctx.createBuffer(2, frames + extra, SAMPLE_RATE);
    const left = buffer.getChannelData(0);
    const right = buffer.getChannelData(1);

    let sumSq = 0;
    for (let i = 0; i < frames; i++) {
      const l = view.getInt16((i * 2) * 2, true) / 32768;
      const r = view.getInt16((i * 2 + 1) * 2, true) / 32768;
      left[i] = l;
      right[i] = r;
      sumSq += (l * l + r * r) * 0.5;
    }

    if (extra > 0) extendBacking(buffer, extra);
    const now = ctx.currentTime;
    if (this.aiNextTime === 0) {
      this.aiNextTime = now + this.prebuffer;
    } else if (this.aiNextTime < now + 0.005) {
      this.stats = { ...this.stats, underruns: this.stats.underruns + 1 };
      // Resume quickly and soften the first 8 ms after a discontinuity.
      this.aiNextTime = now + 0.025;
      const fade = Math.min(frames, Math.round(0.008 * SAMPLE_RATE));
      for (let i = 0; i < fade; i++) {
        left[i] *= i / fade;
        right[i] *= i / fade;
      }
    }

    const src = ctx.createBufferSource();
    src.buffer = buffer;
    src.connect(this.aiInput ?? aiGain);
    this.activeAiSources.add(src);
    src.onended = () => {
      this.activeAiSources.delete(src);
    };
    src.start(this.aiNextTime);
    this.aiNextTime += buffer.duration;

    return Math.sqrt(sumSq / frames);
  }
}

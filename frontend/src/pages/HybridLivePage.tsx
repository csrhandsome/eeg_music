import { useEffect, useLayoutEffect, useRef, useState } from "react";
import {
  buildHybridUrls,
  type EegSample,
  HEIGHT_HYSTERESIS_FRAC,
  HEIGHT_MAX_CM,
  HEIGHT_MIN_CM,
  HybridAudioEngine,
  type HybridParams,
  type HybridStats,
  PENTATONIC_NOTES,
  ROLE_OPTIONS,
  selectZoneWithHysteresis,
} from "../logic/HybridAudioEngine";

import Conductor from "./Conductor";
import { useSections } from "./useSections";

const DEFAULT_REPLY_PERCENT = 55;
const TAILSCALE_SERVER_HOST = "100.108.156.46:8766";
const STORAGE_KEY = "eeg_music_hybrid_server_host";
const DEFAULT_PROMPT = "warm ambient piano and soft strings";

type PlayModeKey = "original" | "follow";

const PLAY_MODES: Record<
  PlayModeKey,
  {
    label: string;
    shortDesc: string;
    musiccocaCfg: number;
    audioCfg: number;
    stepFrames: 1;
    expressive: boolean;
  }
> = {
  original: {
    label: "原版",
    shortDesc: "关闭本地伴奏 EQ · 基础生成跟随",
    musiccocaCfg: 3,
    audioCfg: 2,
    stepFrames: 1,
    expressive: false,
  },
  follow: {
    label: "跟奏",
    shortDesc: "快奏让位、长音渐展、停顿接奏",
    musiccocaCfg: 2.2,
    audioCfg: 3,
    stepFrames: 1,
    expressive: true,
  },
};

function defaultServerHost(): string {
  if (typeof window !== "undefined" && window.location.host) {
    return window.location.host;
  }
  return TAILSCALE_SERVER_HOST;
}

const PROMPT_PRESETS = [
  "warm electric rhythm guitar, gentle bass, C major pentatonic",
  "warm ambient piano and soft strings",
  "soft mellow jazz trio, brush drums",
  "dreamy atmospheric orchestral pad",
  "minimal warm lo-fi groove",
] as const;

type EegPresetKey =
  "off" | "calm" | "neutral" | "focus" | "poor_signal" | "cycle";

const EEG_SIM_PRESETS: Record<
  Exclude<EegPresetKey, "off" | "cycle">,
  { label: string; sample: EegSample }
> = {
  calm: {
    label: "放松 Calm (高α/低β)",
    sample: {
      attention: 18,
      meditation: 86,
      alpha_beta_ratio: 2.8,
      poorSignal: 0,
    },
  },
  neutral: {
    label: "平衡 Neutral",
    sample: {
      attention: 50,
      meditation: 50,
      alpha_beta_ratio: 1.0,
      poorSignal: 0,
    },
  },
  focus: {
    label: "专注 Focus (高β/低α)",
    sample: {
      attention: 88,
      meditation: 18,
      alpha_beta_ratio: 0.35,
      poorSignal: 0,
    },
  },
  poor_signal: {
    label: "弱信号 PoorSignal",
    sample: {
      attention: 95,
      meditation: 5,
      alpha_beta_ratio: 0.2,
      poorSignal: 80,
    },
  },
};

const DEMO_SEQUENCE = [0, 2, 4, 2, 0, 3, 4, 0] as const; // C4-E4-A4-E4-C4-G4-A4-C4 (indices)
const STAGE2_SEQUENCE = [0, 2, 3, 4, 0] as const; // goal.md: C4 -> E4 -> G4 -> A4 -> C4

const FOLLOW_DEMO_DURATION_MS = 15000;
const FOLLOW_DEMO_EVENTS: readonly { atMs: number; zone: number | null }[] = [
  { atMs: 0, zone: 0 }, // 0s C4
  { atMs: 3000, zone: 2 }, // 3s E4
  { atMs: 6000, zone: 3 }, // 6s G4
  { atMs: 9000, zone: 4 }, // 9s A4
  { atMs: 9250, zone: 3 }, // 9.25s G4
  { atMs: 9500, zone: 2 }, // 9.5s E4
  { atMs: 9750, zone: 1 }, // 9.75s D4
  { atMs: 10000, zone: 0 }, // 10s C4
  { atMs: 10500, zone: null }, // 10.5s 松手
  { atMs: 13000, zone: 3 }, // 13s G4
  { atMs: 14500, zone: null }, // 14.5s 松手
];

type DemoKind = "preset" | "follow15" | null;

const KEY_TO_ZONE: Record<string, number> = {
  KeyA: 0,
  Digit1: 0,
  KeyS: 1,
  Digit2: 1,
  KeyD: 2,
  Digit3: 2,
  KeyF: 3,
  Digit4: 3,
  KeyG: 4,
  Digit5: 4,
};

const INITIAL_STATS: HybridStats = {
  connectionState: "idle",
  statusMessage: "未连接（可先试奏本地主音）",
  lastRttMs: null,
  lastGenerateMs: null,
  chunksSent: 0,
  chunksReceived: 0,
  underruns: 0,
  leadRms: 0,
  aiRms: 0,
  lastError: null,
};

const STATE_BADGE: Record<
  HybridStats["connectionState"],
  { text: string; cls: string }
> = {
  idle: { text: "未连接", cls: "bg-slate-200/80 text-slate-700" },
  connecting: { text: "连接中", cls: "bg-amber-100 text-amber-800" },
  connected: { text: "实时合奏", cls: "bg-emerald-100 text-emerald-800" },
  failover: { text: "断连回退", cls: "bg-orange-100 text-orange-800" },
  busy: { text: "服务忙", cls: "bg-rose-100 text-rose-800" },
  error: { text: "错误", cls: "bg-rose-100 text-rose-800" },
};

function MeterBar({
  label,
  rms,
  colorClass,
}: {
  label: string;
  rms: number;
  colorClass: string;
}) {
  const pct = Math.min(100, Math.round(rms * 320));
  return (
    <div className="space-y-1">
      <div className="flex justify-between text-xs text-slate-600">
        <span>{label}</span>
        <span className="font-mono">{(rms * 100).toFixed(1)}%</span>
      </div>
      <div className="h-2 w-full overflow-hidden rounded-full bg-slate-200/80">
        <div
          className={`h-full rounded-full transition-[width] duration-150 ${colorClass}`}
          style={{ width: `${pct}%` }}
        />
      </div>
    </div>
  );
}

export default function HybridLivePage() {
  const engineRef = useRef<HybridAudioEngine | null>(null);
  const [serverHost, setServerHost] = useState(() => {
    try {
      return window.localStorage.getItem(STORAGE_KEY) || defaultServerHost();
    } catch {
      return defaultServerHost();
    }
  });
  const [healthText, setHealthText] = useState<string | null>(null);
  const [healthOk, setHealthOk] = useState<boolean | null>(null);
  const recorder = useRef<MediaRecorder | null>(null);
  const [recording, setRecording] = useState(false);
  const [mix, setMix] = useState<Blob | null>(null);
  const [mixUrl, setMixUrl] = useState("");
  const [recordError, setRecordError] = useState("");
  useEffect(() => {
    return () => {
      if (mixUrl) URL.revokeObjectURL(mixUrl);
    };
  }, [mixUrl]);
  function finishRecording() {
    if (recorder.current?.state === "recording") recorder.current.stop();
    setRecording(false);
  }
  function toggleRecording() {
    if (recording) {
      finishRecording();
      return;
    }
    try {
      setRecordError("");
      recorder.current = engineRef.current!.recordMix((blob) => {
        setMix(blob);
        setMixUrl(URL.createObjectURL(blob));
      });
      setRecording(true);
    } catch {
      setRecordError("此浏览器无法录制混音");
    }
  }
  const [offline, setOffline] = useState(true);
  const [pluck, setPluck] = useState(true);
  const [running, setRunning] = useState(false);

  const [tempo, setTempo] = useState<number | null>(null);
  const [pulse, setPulse] = useState<number | null>(null);

  const [role, setRole] = useState<string>("bass+other");
  const [musiccocaCfg, setMusiccocaCfg] = useState(
    PLAY_MODES.follow.musiccocaCfg,
  );
  const [audioCfg, setAudioCfg] = useState(PLAY_MODES.follow.audioCfg);
  const [roleCfg, setRoleCfg] = useState(1.0);
  const [stepFrames, setStepFrames] = useState<1 | 5>(
    PLAY_MODES.follow.stepFrames,
  );
  const [expressive, setExpressive] = useState(PLAY_MODES.follow.expressive);
  const [replyPercent, setReplyPercent] = useState(DEFAULT_REPLY_PERCENT);
  const [lastNonZeroReplyPercent, setLastNonZeroReplyPercent] = useState(
    DEFAULT_REPLY_PERCENT,
  );

  const [eegPreset, setEegPreset] = useState<EegPresetKey>("off");
  const [eegSample, setEegSample] = useState<EegSample>(
    EEG_SIM_PRESETS.neutral.sample,
  );

  const [leadVolume, setLeadVolume] = useState(80);
  const [aiVolume, setAiVolume] = useState(65);
  const [leadMuted, setLeadMuted] = useState(false);
  const [aiMuted, setAiMuted] = useState(false);

  const [latchMode, setLatchMode] = useState(true);
  const [activeZone, setActiveZone] = useState<number | null>(null);
  const [heightCm, setHeightCm] = useState(25);
  const [demoLabel, setDemoLabel] = useState<string | null>(null);
  const [demoKind, setDemoKind] = useState<DemoKind>(null);

  const [stats, setStats] = useState<HybridStats>(INITIAL_STATS);

  const song = useSections(
    DEFAULT_PROMPT,
    tempo,
    pulse,
    running,
    stats.chunksSent,
  );
  const { style } = song;
  const paramsRef = useRef<HybridParams>({
    prompt: DEFAULT_PROMPT,
    role: "bass+other",
    musiccocaCfg: PLAY_MODES.follow.musiccocaCfg,
    audioCfg: PLAY_MODES.follow.audioCfg,
    roleCfg: 1.0,
    stepFrames: PLAY_MODES.follow.stepFrames,
    expressive: PLAY_MODES.follow.expressive,
    replyLevel: PLAY_MODES.follow.expressive ? DEFAULT_REPLY_PERCENT / 100 : 0,
    eegEnabled: false,
    eeg: EEG_SIM_PRESETS.neutral.sample,
  });
  useLayoutEffect(() => {
    paramsRef.current = {
      prompt: style,
      conducting: tempo !== null,
      pluck,
      role,
      musiccocaCfg,
      audioCfg,
      roleCfg,
      stepFrames,
      expressive,
      replyLevel: expressive ? replyPercent / 100 : 0,
      eegEnabled: eegPreset !== "off",
      eeg: eegSample,
    };
  }, [
    style,
    pluck,
    tempo,
    role,
    musiccocaCfg,
    audioCfg,
    roleCfg,
    stepFrames,
    expressive,
    replyPercent,
    eegPreset,
    eegSample,
  ]);

  useEffect(() => {
    if (eegPreset !== "cycle") return;
    let phase: "calm" | "focus" = "calm";
    const id = window.setInterval(() => {
      phase = phase === "calm" ? "focus" : "calm";
      setEegSample(EEG_SIM_PRESETS[phase].sample);
    }, 6000);
    return () => window.clearInterval(id);
  }, [eegPreset]);

  const demoTimerRef = useRef<number>(0);
  const demoTimeoutsRef = useRef<number[]>([]);
  const demoKindRef = useRef<DemoKind>(null);

  useEffect(() => {
    const engine = new HybridAudioEngine(
      () => paramsRef.current,
      (next) => setStats(next),
    );
    engineRef.current = engine;
    return () => {
      window.clearInterval(demoTimerRef.current);
      demoTimerRef.current = 0;
      for (const timerId of demoTimeoutsRef.current) {
        window.clearTimeout(timerId);
      }
      demoTimeoutsRef.current = [];
      demoKindRef.current = null;
      if (recorder.current?.state === "recording") recorder.current.stop();
      engine.dispose();
      engineRef.current = null;
    };
  }, []);

  useEffect(() => {
    engineRef.current?.refreshExpression();
  }, [expressive, replyPercent, eegPreset, eegSample]);

  useEffect(() => {
    engineRef.current?.setMixer(
      leadVolume / 100,
      aiVolume / 100,
      leadMuted,
      aiMuted,
    );
  }, [leadVolume, aiVolume, leadMuted, aiMuted]);

  useEffect(() => {
    const freq =
      activeZone === null ? null : PENTATONIC_NOTES[activeZone].freqHz;
    engineRef.current?.setLeadNote(freq);
  }, [activeZone]);

  function stopDemo(releaseLead = false) {
    window.clearInterval(demoTimerRef.current);
    demoTimerRef.current = 0;
    for (const timerId of demoTimeoutsRef.current) {
      window.clearTimeout(timerId);
    }
    demoTimeoutsRef.current = [];
    demoKindRef.current = null;
    setDemoKind(null);
    setDemoLabel(null);
    if (releaseLead) {
      setActiveZone(null);
    }
  }

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (
        event.repeat ||
        event.isComposing ||
        event.ctrlKey ||
        event.metaKey ||
        event.altKey
      )
        return;
      const target = event.target;
      if (
        target instanceof HTMLElement &&
        (target.isContentEditable ||
          target.matches("input:not([type=range]), textarea, select"))
      ) {
        return;
      }
      if (event.code === "Space") {
        event.preventDefault();
        stopDemo();
        setActiveZone(null);
        return;
      }
      const zone = KEY_TO_ZONE[event.code];
      if (zone !== undefined) {
        stopDemo();
        setActiveZone(zone);
        const width = (HEIGHT_MAX_CM - HEIGHT_MIN_CM) / PENTATONIC_NOTES.length;
        setHeightCm(Number((HEIGHT_MIN_CM + (zone + 0.5) * width).toFixed(1)));
      }
    };
    const onKeyUp = (event: KeyboardEvent) => {
      if (latchMode) return;
      const zone = KEY_TO_ZONE[event.code];
      if (zone !== undefined) {
        setActiveZone((prev) => (prev === zone ? null : prev));
      }
    };
    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("keyup", onKeyUp);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("keyup", onKeyUp);
    };
  }, [latchMode]);

  function saveHost(value: string) {
    setServerHost(value);
    try {
      window.localStorage.setItem(STORAGE_KEY, value);
    } catch {
      // ignore storage quota errors
    }
  }

  function startDemo(
    sequence: readonly number[],
    stepMs: number,
    label: string,
  ) {
    stopDemo();
    demoKindRef.current = "preset";
    setDemoKind("preset");
    let idx = 0;
    const width = (HEIGHT_MAX_CM - HEIGHT_MIN_CM) / PENTATONIC_NOTES.length;
    const apply = () => {
      const zone = sequence[idx];
      setActiveZone(zone);
      setHeightCm(Number((HEIGHT_MIN_CM + (zone + 0.5) * width).toFixed(1)));
      setDemoLabel(
        `${label} (${idx + 1}/${sequence.length}: ${PENTATONIC_NOTES[zone].name})`,
      );
    };
    apply();
    demoTimerRef.current = window.setInterval(() => {
      idx += 1;
      if (idx >= sequence.length) {
        stopDemo();
        return;
      }
      apply();
    }, stepMs);
  }

  function startFollowDemo() {
    stopDemo();
    demoKindRef.current = "follow15";
    setDemoKind("follow15");
    const width = (HEIGHT_MAX_CM - HEIGHT_MIN_CM) / PENTATONIC_NOTES.length;
    const applyEvent = (atMs: number, zone: number | null) => {
      setActiveZone(zone);
      if (zone !== null) {
        setHeightCm(Number((HEIGHT_MIN_CM + (zone + 0.5) * width).toFixed(1)));
      }
      const secText = `${(atMs / 1000).toString()}s`;
      const actionText = zone === null ? "松手" : PENTATONIC_NOTES[zone].name;
      setDemoLabel(`15 秒预设主音序列 (${secText}: ${actionText})`);
    };

    const timers: number[] = [];
    for (const ev of FOLLOW_DEMO_EVENTS) {
      if (ev.atMs === 0) {
        applyEvent(ev.atMs, ev.zone);
      } else {
        const id = window.setTimeout(() => {
          applyEvent(ev.atMs, ev.zone);
        }, ev.atMs);
        timers.push(id);
      }
    }
    const endId = window.setTimeout(() => {
      stopDemo(true);
    }, FOLLOW_DEMO_DURATION_MS);
    timers.push(endId);
    demoTimeoutsRef.current = timers;
  }

  async function checkHealth() {
    if (offline) return;
    setHealthText("检测中…");
    setHealthOk(null);
    try {
      const { healthUrl } = buildHybridUrls(serverHost);
      const controller = new AbortController();
      const timer = window.setTimeout(() => controller.abort(), 6000);
      const res = await fetch(healthUrl, { signal: controller.signal });
      window.clearTimeout(timer);
      if (!res.ok) {
        setHealthOk(false);
        setHealthText(`HTTP ${res.status}`);
        return;
      }
      const data = (await res.json()) as {
        status?: string;
        busy?: boolean;
        sample_rate?: number;
      };
      setHealthOk(true);
      setHealthText(
        `在线 · ${data.busy ? "占用中" : "空闲"} · ${data.sample_rate ?? 48000} Hz`,
      );
    } catch (err) {
      setHealthOk(false);
      if (err instanceof DOMException && err.name === "AbortError") {
        setHealthText("请求超时（请尝试点下方「同源代理」按钮）");
      } else {
        setHealthText(
          err instanceof Error ? `不可达 (${err.message})` : "不可达",
        );
      }
    }
  }

  function toggleStream() {
    if (offline) return;
    if (running) {
      if (demoKindRef.current === "follow15") {
        stopDemo(true);
      } else {
        stopDemo();
      }
      engineRef.current?.stop();
      setRunning(false);
      return;
    }
    startStream(false);
  }

  function sendSection() {
    if (!song.draft.trim()) return;
    song.append();
    if (!offline && !running) startStream(true);
  }

  function startStream(alreadySaved: boolean) {
    try {
      const { wsUrl } = buildHybridUrls(serverHost);
      saveHost(serverHost.trim());
      if (!alreadySaved && !song.prepare()) return;
      engineRef.current?.start(wsUrl);
      setRunning(true);
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      setStats((prev) => ({
        ...prev,
        connectionState: "error",
        statusMessage: msg,
        lastError: msg,
      }));
    }
  }

  function applyPlayMode(mode: PlayModeKey) {
    const preset = PLAY_MODES[mode];
    const nextReplyLevel = preset.expressive ? replyPercent / 100 : 0;
    setMusiccocaCfg(preset.musiccocaCfg);
    setAudioCfg(preset.audioCfg);
    setStepFrames(preset.stepFrames);
    setExpressive(preset.expressive);
    paramsRef.current = {
      ...paramsRef.current,
      musiccocaCfg: preset.musiccocaCfg,
      audioCfg: preset.audioCfg,
      stepFrames: preset.stepFrames,
      expressive: preset.expressive,
      replyLevel: nextReplyLevel,
    };
    engineRef.current?.refreshExpression();
  }

  function handleReplyPercentChange(next: number) {
    const clamped = Math.max(0, Math.min(100, Math.round(next)));
    if (clamped > 0) {
      setLastNonZeroReplyPercent(clamped);
    }
    setReplyPercent(clamped);
    paramsRef.current = {
      ...paramsRef.current,
      replyLevel: expressive ? clamped / 100 : 0,
    };
    engineRef.current?.refreshExpression();
  }

  function handleHeightChange(nextCm: number) {
    stopDemo();
    setHeightCm(nextCm);
    setActiveZone((prev) => selectZoneWithHysteresis(nextCm, prev));
  }

  let parsedWsUrl = "";
  try {
    parsedWsUrl = buildHybridUrls(serverHost).wsUrl;
  } catch {
    parsedWsUrl = "地址无效";
  }

  const badge = STATE_BADGE[stats.connectionState];
  const activeNote = activeZone === null ? null : PENTATONIC_NOTES[activeZone];
  const activeMode: PlayModeKey = expressive ? "follow" : "original";
  const activePreset = PLAY_MODES[activeMode];
  const isCustomTuned =
    Math.abs(musiccocaCfg - activePreset.musiccocaCfg) > 1e-6 ||
    Math.abs(audioCfg - activePreset.audioCfg) > 1e-6 ||
    stepFrames !== activePreset.stepFrames;

  return (
    <main className="absolute inset-0 overflow-y-auto text-slate-900">
      <div className="mx-auto max-w-4xl px-4 py-6 sm:px-6 sm:py-10">
        <header className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <a
              href="#/"
              className="rounded-full bg-white/70 px-3 py-1.5 text-sm text-slate-700 shadow-sm backdrop-blur hover:bg-white"
            >
              ← 首页
            </a>
            <span
              className={`rounded-full px-3 py-1 text-xs font-medium ${badge.cls}`}
            >
              {badge.text}
            </span>
          </div>
          <span className="rounded-full bg-indigo-50/90 px-3 py-1 text-xs text-indigo-800">
            零反馈链路 · 仅发送纯净主旋律到 /hybrid_mrt
          </span>
        </header>

        <div className="mt-5 flex flex-wrap items-end justify-between gap-4">
          <div>
            <h1 className="text-2xl font-semibold sm:text-3xl">双手合奏台</h1>
            <p className="mt-1 text-sm text-slate-600">
              按 T 打拍，用 A S D F G 演奏，空格释放。连接 MRT3 后，AI
              根据主旋律和风格提示跟奏。
            </p>
          </div>

          <div className="flex flex-col items-start gap-1.5 sm:items-end">
            <div
              role="group"
              aria-label="伴奏模式切换"
              className="inline-flex rounded-2xl bg-white/80 p-1 shadow-md ring-1 ring-slate-200/70 backdrop-blur"
            >
              {(["original", "follow"] as const).map((modeKey) => {
                const preset = PLAY_MODES[modeKey];
                const selected = activeMode === modeKey;
                return (
                  <button
                    key={modeKey}
                    type="button"
                    aria-pressed={selected}
                    onClick={() => applyPlayMode(modeKey)}
                    className={`cursor-pointer rounded-xl px-5 py-2 text-sm font-semibold transition ${
                      selected
                        ? "bg-indigo-600 text-white shadow-sm"
                        : "text-slate-700 hover:bg-slate-100"
                    }`}
                  >
                    {preset.label}
                  </button>
                );
              })}
            </div>
            <p className="text-xs text-slate-600">
              {activePreset.shortDesc} · Style {musiccocaCfg.toFixed(1)} / Audio{" "}
              {audioCfg.toFixed(1)} / {stepFrames}帧
              {isCustomTuned ? " · 已手动微调" : ""}
            </p>
          </div>
        </div>

        <Conductor
          engine={engineRef}
          tempo={tempo}
          setTempo={setTempo}
          pulse={pulse}
          setPulse={setPulse}
          zone={activeZone}
          panic={() => {
            finishRecording();
            stopDemo(true);
            engineRef.current?.stop();
            setRunning(false);
          }}
          move={handleHeightChange}
          release={() => stopDemo(true)}
          energy={pulse === null ? 0.68 : 0.4 + (pulse - 50) * 0.006}
        />
        <div className="mt-3 rounded-2xl bg-white/90 p-4 shadow-sm">
          <div className="mb-3 flex flex-wrap gap-4 text-sm">
            <label>
              <input
                type="checkbox"
                checked={offline}
                onChange={(e) => {
                  if (e.target.checked) {
                    engineRef.current?.stop();
                    setRunning(false);
                    setHealthText(null);
                  }
                  setOffline(e.target.checked);
                }}
              />{" "}
              离线模式
            </label>
            <label>
              <input
                type="checkbox"
                checked={pluck}
                onChange={(e) => setPluck(e.target.checked)}
              />{" "}
              合成拨弦起音
            </label>
            <button
              className="font-medium text-indigo-700"
              onClick={toggleRecording}
            >
              {recording ? "停止录制" : "录制混音"}
            </button>
            {recordError}
            <span>{latchMode ? "键盘锁音 · 空格释放" : "键盘松开停音"}</span>
          </div>
          {mixUrl && (
            <div className="mb-3 flex flex-wrap items-center gap-3">
              <audio controls src={mixUrl} className="max-w-full" />
              <a
                className="text-sm text-indigo-700"
                href={mixUrl}
                download={
                  "jam." +
                  (mix?.type.includes("mp4")
                    ? "m4a"
                    : mix?.type.includes("ogg")
                      ? "ogg"
                      : "webm")
                }
              >
                下载混音
              </a>
            </div>
          )}
          <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-sm">
            <label htmlFor="stage-style" className="font-semibold">
              AI 乐队 · 乐段编排
            </label>
            <span>
              模拟 EEG · {eegPreset}{" "}
              {running
                ? badge.text + " · 收到 " + stats.chunksReceived + " 块"
                : "仅本地演奏"}
            </span>
          </div>
          {song.sections.length > 0 && (
            <>
              <div
                className="mb-3 flex gap-2 overflow-x-auto pb-1"
                aria-label="乐段列表"
              >
                {song.sections.map((part, i) => (
                  <div key={i} className="relative w-40 shrink-0">
                    <button
                      type="button"
                      aria-pressed={song.active === i}
                      onClick={() => song.switchTo(i)}
                      className={
                        "w-full rounded-xl border px-3 py-2 text-left text-sm " +
                        (song.active === i
                          ? "border-indigo-600 bg-indigo-600 text-white"
                          : "border-slate-200 bg-white")
                      }
                    >
                      <span className="block truncate pr-6 font-semibold">
                        {String(i + 1).padStart(2, "0")} · {part.name}
                      </span>
                      <span className="mt-1 block truncate text-xs opacity-80">
                        {part.text}
                      </span>
                    </button>
                    <button
                      type="button"
                      aria-label={`删除第 ${i + 1} 段 ${part.name}`}
                      disabled={running && song.sections.length === 1}
                      title={
                        running && song.sections.length === 1
                          ? "请先断开 AI 再删除最后一段"
                          : "删除此段"
                      }
                      onClick={() => song.remove(i)}
                      className={`absolute right-1 top-1 size-7 rounded-full text-lg leading-none hover:bg-rose-100 hover:text-rose-700 disabled:opacity-30 ${song.active === i ? "text-white" : "text-slate-500"}`}
                    >
                      ×
                    </button>
                  </div>
                ))}
              </div>
              <div className="mb-3 flex flex-wrap items-center gap-3 text-xs">
                <button
                  disabled={song.active === 0}
                  className="disabled:opacity-30"
                  onClick={() => song.switchTo(song.active - 1)}
                >
                  ← 上一段
                </button>
                <button
                  disabled={song.active === song.sections.length - 1}
                  className="disabled:opacity-30"
                  onClick={() => song.switchTo(song.active + 1)}
                >
                  下一段 →
                </button>
                <span className="font-medium text-indigo-700">
                  {song.transitioning ? "AI 过渡中 · " : "当前 · "}
                  {song.sections[song.active].name}
                </span>
                <button
                  disabled={running}
                  className="ml-auto text-slate-500 disabled:opacity-30"
                  onClick={song.reset}
                >
                  清空并新建
                </button>
              </div>
            </>
          )}
          <div className="flex flex-wrap gap-2">
            <input
              aria-label="乐段名称"
              placeholder={
                song.sections.length ? "段名，如副歌" : "段名，如引子"
              }
              maxLength={24}
              className="w-32 rounded-xl bg-slate-100 px-3 py-3 text-sm"
              value={song.name}
              onChange={(e) => song.setName(e.target.value)}
            />
            <input
              id="stage-style"
              className="min-w-40 flex-1 rounded-xl bg-slate-100 px-3 py-3 text-sm"
              maxLength={300}
              value={song.draft}
              placeholder={
                song.sections.length
                  ? "只写变化，如加入低音吉他、逐渐增强"
                  : "输入第一段的基础风格"
              }
              onChange={(e) => song.setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (
                  e.key === "Enter" &&
                  !e.nativeEvent.isComposing &&
                  !e.repeat
                ) {
                  e.preventDefault();
                  sendSection();
                }
              }}
            />
            <button
              disabled={!song.draft.trim()}
              className="rounded-xl bg-slate-900 px-4 py-3 text-sm text-white disabled:opacity-40"
              onClick={sendSection}
            >
              {offline ? "保存并切换" : "发送并切换"}
            </button>
            <button
              className="rounded-xl bg-indigo-600 px-4 py-3 text-sm text-white disabled:bg-slate-400"
              disabled={
                offline ||
                (!running && !song.sections.length && !song.draft.trim())
              }
              onClick={toggleStream}
            >
              {running ? "断开 AI" : "连接 MRT3"}
            </button>
          </div>
          <p className="mt-2 text-xs text-slate-500">
            {offline
              ? "离线时仅保存和切换乐段。取消离线模式后，发送即可开始 AI 跟奏。"
              : "按 Enter 发送。首段自动连接 MRT3，之后每次发送立即开始过渡，连续发送以最新一段为准。"}
          </p>
          {song.warning && <p role="alert">{song.warning}</p>}
          {song.shortened && (
            <p className="text-xs text-amber-800">
              超过发送上限，优先保留首段和近期变化。完整记录仍在下方。
            </p>
          )}
          <p className="mt-2 break-words text-xs text-slate-600">
            {running ? "发送提示" : "提示预览"}（EEG 调节前） · {style}
          </p>
          {song.sections.length > 0 && (
            <details className="mt-2 text-xs text-slate-600">
              <summary>完整记录 · {song.sections.length} 段</summary>
              {song.sections.map((part, i) => (
                <p className="mt-2 break-words" key={i}>
                  <b>
                    {i + 1} · {part.name}
                  </b>{" "}
                  {new Date(part.created).toLocaleString()}
                  <br />
                  {part.text}
                </p>
              ))}
            </details>
          )}
          {running && (
            <p className="text-xs text-indigo-700">
              {stats.lastError || stats.statusMessage}
            </p>
          )}
        </div>

        {activeMode === "follow" && (
          <div className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-2xl bg-white/75 px-4 py-3 shadow-sm ring-1 ring-indigo-100/80 backdrop-blur">
            <div className="min-w-0">
              <div className="flex items-center gap-2 text-sm font-medium text-slate-800">
                <label htmlFor="hybrid-reply-level">本地和声回应强度</label>
                <span className="rounded-full bg-indigo-50 px-2 py-0.5 font-mono text-xs text-indigo-700">
                  {replyPercent === 0 ? "已关闭 (0%)" : `${replyPercent}%`}
                </span>
                {replyPercent > 0 ? (
                  <button
                    type="button"
                    onClick={() => handleReplyPercentChange(0)}
                    className="cursor-pointer rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-600 hover:bg-slate-200"
                  >
                    关闭
                  </button>
                ) : (
                  <button
                    type="button"
                    onClick={() =>
                      handleReplyPercentChange(lastNonZeroReplyPercent)
                    }
                    className="cursor-pointer rounded-full bg-indigo-100 px-2 py-0.5 text-[11px] font-medium text-indigo-700 hover:bg-indigo-200"
                  >
                    恢复 {lastNonZeroReplyPercent}%
                  </button>
                )}
              </div>
              <p className="mt-0.5 text-xs text-slate-500">
                换音时轻拨低八度，长按会再答一个和声音。未连接 MRT3
                也能试，随伴奏静音。
              </p>
            </div>
            <input
              id="hybrid-reply-level"
              type="range"
              min={0}
              max={100}
              step={1}
              value={replyPercent}
              onChange={(e) => handleReplyPercentChange(Number(e.target.value))}
              className="w-full accent-indigo-600 sm:w-52"
            />
          </div>
        )}

        <div className="mt-6 grid gap-5 lg:grid-cols-5">
          {/* Left: Connection & Conditioning */}
          <section className="space-y-5 rounded-3xl bg-white/70 p-5 shadow-lg backdrop-blur lg:col-span-3 sm:p-6">
            <div>
              <label
                htmlFor="hybrid-host"
                className="text-sm font-medium text-slate-800"
              >
                Server 地址（Tailscale IP : 端口）
              </label>
              <div className="mt-2 flex flex-wrap gap-2">
                <input
                  id="hybrid-host"
                  value={serverHost}
                  disabled={running}
                  onChange={(e) => saveHost(e.target.value)}
                  placeholder="100.108.156.46:8766"
                  className="min-w-0 flex-1 rounded-xl bg-white px-3 py-2.5 font-mono text-sm shadow-inner outline-indigo-400 disabled:opacity-60"
                />
                <button
                  type="button"
                  disabled={offline}
                  onClick={() => void checkHealth()}
                  className="cursor-pointer rounded-xl bg-white px-3.5 py-2.5 text-sm font-medium text-slate-700 shadow-sm hover:bg-slate-50"
                >
                  检测 /health
                </button>
              </div>
              <div className="mt-1.5 flex flex-wrap items-center justify-between gap-2 text-xs text-slate-500">
                <span className="font-mono break-all">{parsedWsUrl}</span>
                {healthText && (
                  <span
                    className={healthOk ? "text-emerald-700" : "text-rose-700"}
                  >
                    {healthText}
                  </span>
                )}
              </div>
              <div className="mt-2 flex flex-wrap gap-1.5 text-xs">
                <button
                  type="button"
                  disabled={running}
                  onClick={() => saveHost(defaultServerHost())}
                  className="cursor-pointer rounded-full bg-indigo-50 px-2.5 py-1 font-medium text-indigo-700 hover:bg-indigo-100 disabled:opacity-50"
                >
                  同源代理（{defaultServerHost()}，推荐）
                </button>
                <button
                  type="button"
                  disabled={running}
                  onClick={() => saveHost(TAILSCALE_SERVER_HOST)}
                  className="cursor-pointer rounded-full bg-slate-100 px-2.5 py-1 font-medium text-slate-700 hover:bg-slate-200 disabled:opacity-50"
                >
                  直连 Tailscale（{TAILSCALE_SERVER_HOST}）
                </button>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-3">
              <button
                type="button"
                disabled={
                  offline ||
                  (!running && !song.sections.length && !song.draft.trim())
                }
                onClick={toggleStream}
                className={`cursor-pointer rounded-2xl px-6 py-3 text-sm font-semibold text-white shadow-md transition ${
                  running
                    ? "bg-rose-600 hover:bg-rose-700"
                    : "bg-slate-900 hover:bg-slate-800"
                }`}
              >
                {running ? "停止连接" : "连接并实时试听"}
              </button>
              <div className="flex items-center gap-1 rounded-xl bg-slate-100/90 p-1 text-xs">
                <button
                  type="button"
                  onClick={() => setStepFrames(5)}
                  className={`cursor-pointer rounded-lg px-2.5 py-1.5 font-medium ${
                    stepFrames === 5
                      ? "bg-white text-slate-900 shadow-sm"
                      : "text-slate-600"
                  }`}
                >
                  5 帧块 (200ms)
                </button>
                <button
                  type="button"
                  onClick={() => setStepFrames(1)}
                  className={`cursor-pointer rounded-lg px-2.5 py-1.5 font-medium ${
                    stepFrames === 1
                      ? "bg-white text-slate-900 shadow-sm"
                      : "text-slate-600"
                  }`}
                >
                  1 帧因果 (40ms)
                </button>
              </div>
            </div>

            <div className="rounded-2xl bg-slate-50/90 px-4 py-3 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span role="status" className="font-medium text-slate-800">
                  {stats.statusMessage}
                </span>
                <span className="font-mono text-slate-500">
                  收发 {stats.chunksReceived}/{stats.chunksSent} · 欠载{" "}
                  {stats.underruns}
                </span>
              </div>
              <div className="mt-2 grid grid-cols-3 gap-2 font-mono text-slate-700">
                <div className="rounded-lg bg-white px-2.5 py-1.5">
                  RTT: {stats.lastRttMs ?? "—"} ms
                </div>
                <div className="rounded-lg bg-white px-2.5 py-1.5">
                  推理: {stats.lastGenerateMs ?? "—"} ms
                </div>
                <div className="rounded-lg bg-white px-2.5 py-1.5">
                  主音:{" "}
                  {activeNote
                    ? `${activeNote.name} (${activeNote.freqHz.toFixed(0)}Hz)`
                    : "静音"}
                </div>
              </div>
              {stats.lastError && (
                <p className="mt-2 break-words text-rose-700">
                  {stats.lastError}
                </p>
              )}
            </div>

            {/* MRT3 conditioning */}
            <div className="space-y-3 border-t border-slate-200/70 pt-4">
              <div className="flex items-center justify-between">
                <label
                  htmlFor="stage-style"
                  className="text-sm font-medium text-slate-800"
                >
                  乐段预设 · 点击填入上方草稿
                </label>
                <select
                  aria-label="伴奏角色 Role"
                  value={role}
                  onChange={(e) => setRole(e.target.value)}
                  className="rounded-lg bg-white px-2.5 py-1 text-xs font-medium text-slate-700 shadow-sm outline-indigo-400"
                >
                  {ROLE_OPTIONS.map((opt) => (
                    <option key={opt} value={opt}>
                      {opt}
                    </option>
                  ))}
                </select>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {PROMPT_PRESETS.map((preset) => (
                  <button
                    key={preset}
                    type="button"
                    onClick={() => {
                      song.setDraft(preset);
                      document.getElementById("stage-style")?.focus();
                    }}
                    className={`cursor-pointer rounded-full px-2.5 py-1 text-xs transition ${
                      song.draft === preset
                        ? "bg-indigo-600 text-white"
                        : "bg-white/80 text-slate-600 hover:bg-white"
                    }`}
                  >
                    {preset}
                  </button>
                ))}
              </div>
              <div className="grid grid-cols-3 gap-3 pt-1 text-xs text-slate-700">
                <label>
                  Style CFG · {musiccocaCfg.toFixed(1)}
                  <input
                    type="range"
                    min={0}
                    max={6}
                    step={0.1}
                    value={musiccocaCfg}
                    onChange={(e) => setMusiccocaCfg(Number(e.target.value))}
                    className="mt-1 block w-full accent-indigo-600"
                  />
                </label>
                <label>
                  Audio CFG · {audioCfg.toFixed(1)}
                  <input
                    type="range"
                    min={0}
                    max={4}
                    step={0.1}
                    value={audioCfg}
                    onChange={(e) => setAudioCfg(Number(e.target.value))}
                    className="mt-1 block w-full accent-indigo-600"
                  />
                </label>
                <label>
                  Role CFG · {roleCfg.toFixed(1)}
                  <input
                    type="range"
                    min={0}
                    max={4}
                    step={0.1}
                    value={roleCfg}
                    onChange={(e) => setRoleCfg(Number(e.target.value))}
                    className="mt-1 block w-full accent-indigo-600"
                  />
                </label>
              </div>
            </div>

            {/* Simulated EEG Accompaniment Modulation */}
            <div className="space-y-3 border-t border-slate-200/70 pt-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <span className="text-sm font-medium text-slate-800">
                    模拟 EEG 伴奏调制
                  </span>
                  <p className="text-[11px] text-slate-500">
                    固定主音音高不变，切换不同脑电状态对比 AI 伴奏感觉
                  </p>
                </div>
                {stats.eegModulation && (
                  <span className="rounded-full bg-indigo-50 px-2.5 py-1 font-mono text-[11px] text-indigo-800">
                    {stats.eegModulation.regime} · arousal{" "}
                    {stats.eegModulation.arousal >= 0 ? "+" : ""}
                    {stats.eegModulation.arousal.toFixed(2)} ·{" "}
                    {stats.eegModulation.role}
                  </span>
                )}
              </div>

              <div className="flex flex-wrap gap-1.5 text-xs">
                <button
                  type="button"
                  onClick={() => setEegPreset("off")}
                  className={`cursor-pointer rounded-full px-2.5 py-1 transition ${
                    eegPreset === "off"
                      ? "bg-slate-900 text-white"
                      : "bg-white/80 text-slate-600 hover:bg-white"
                  }`}
                >
                  关闭（手动）
                </button>
                {(
                  Object.keys(EEG_SIM_PRESETS) as Array<
                    keyof typeof EEG_SIM_PRESETS
                  >
                ).map((key) => (
                  <button
                    key={key}
                    type="button"
                    onClick={() => {
                      setEegPreset(key);
                      setEegSample(EEG_SIM_PRESETS[key].sample);
                    }}
                    className={`cursor-pointer rounded-full px-2.5 py-1 transition ${
                      eegPreset === key
                        ? "bg-indigo-600 text-white"
                        : "bg-white/80 text-slate-600 hover:bg-white"
                    }`}
                  >
                    {EEG_SIM_PRESETS[key].label}
                  </button>
                ))}
                <button
                  type="button"
                  onClick={() => {
                    setEegSample(EEG_SIM_PRESETS.calm.sample);
                    setEegPreset("cycle");
                  }}
                  className={`cursor-pointer rounded-full px-2.5 py-1 transition ${
                    eegPreset === "cycle"
                      ? "bg-emerald-600 text-white"
                      : "bg-white/80 text-slate-600 hover:bg-white"
                  }`}
                >
                  动态 Calm↔Focus (6s)
                </button>
              </div>

              {eegPreset !== "off" && (
                <div className="grid grid-cols-2 gap-3 rounded-2xl bg-slate-50/90 p-3 text-xs text-slate-700 sm:grid-cols-4">
                  <label>
                    Attention · {Math.round(eegSample.attention)}
                    <input
                      type="range"
                      min={0}
                      max={100}
                      value={eegSample.attention}
                      onChange={(e) =>
                        setEegSample((s) => ({
                          ...s,
                          attention: Number(e.target.value),
                        }))
                      }
                      className="mt-1 block w-full accent-indigo-600"
                    />
                  </label>
                  <label>
                    Meditation · {Math.round(eegSample.meditation)}
                    <input
                      type="range"
                      min={0}
                      max={100}
                      value={eegSample.meditation}
                      onChange={(e) =>
                        setEegSample((s) => ({
                          ...s,
                          meditation: Number(e.target.value),
                        }))
                      }
                      className="mt-1 block w-full accent-indigo-600"
                    />
                  </label>
                  <label>
                    α/β · {eegSample.alpha_beta_ratio.toFixed(2)}
                    <input
                      type="range"
                      min={0.2}
                      max={4.0}
                      step={0.05}
                      value={eegSample.alpha_beta_ratio}
                      onChange={(e) =>
                        setEegSample((s) => ({
                          ...s,
                          alpha_beta_ratio: Number(e.target.value),
                        }))
                      }
                      className="mt-1 block w-full accent-indigo-600"
                    />
                  </label>
                  <label>
                    poorSignal · {Math.round(eegSample.poorSignal)}
                    <input
                      type="range"
                      min={0}
                      max={100}
                      value={eegSample.poorSignal}
                      onChange={(e) =>
                        setEegSample((s) => ({
                          ...s,
                          poorSignal: Number(e.target.value),
                        }))
                      }
                      className="mt-1 block w-full accent-rose-600"
                    />
                  </label>
                </div>
              )}
            </div>
          </section>

          {/* Right: Dual-Path Mixer */}
          <section className="flex flex-col justify-between space-y-5 rounded-3xl bg-white/70 p-5 shadow-lg backdrop-blur lg:col-span-2 sm:p-6">
            <div className="space-y-4">
              <h2 className="text-base font-semibold text-slate-900">
                双路混音台
              </h2>

              <div className="space-y-2 rounded-2xl bg-white/75 p-4">
                <div className="flex items-center justify-between text-sm">
                  <span className="font-medium">本地主音（Lead）</span>
                  <button
                    type="button"
                    onClick={() => setLeadMuted((m) => !m)}
                    className={`cursor-pointer rounded-lg px-2.5 py-1 text-xs font-medium ${
                      leadMuted
                        ? "bg-rose-100 text-rose-700"
                        : "bg-slate-100 text-slate-700"
                    }`}
                  >
                    {leadMuted ? "已静音" : `${leadVolume}%`}
                  </button>
                </div>
                <input
                  type="range"
                  min={0}
                  max={100}
                  value={leadVolume}
                  onChange={(e) => setLeadVolume(Number(e.target.value))}
                  className="block w-full accent-slate-900"
                />
                <MeterBar
                  label="主音电平（发送源）"
                  rms={stats.leadRms}
                  colorClass="bg-slate-800"
                />
              </div>

              <div className="space-y-2 rounded-2xl bg-white/75 p-4">
                <div className="flex items-center justify-between text-sm">
                  <div>
                    <span className="font-medium">伴奏（本地回应 + AI）</span>
                    <p className="text-[11px] text-slate-500">
                      同时控制本地和声回应与 MRT3 AI 伴奏的音量/静音
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => setAiMuted((m) => !m)}
                    className={`cursor-pointer rounded-lg px-2.5 py-1 text-xs font-medium ${
                      aiMuted
                        ? "bg-rose-100 text-rose-700"
                        : "bg-slate-100 text-slate-700"
                    }`}
                  >
                    {aiMuted ? "已静音" : `${aiVolume}%`}
                  </button>
                </div>
                <input
                  type="range"
                  min={0}
                  max={100}
                  value={aiVolume}
                  onChange={(e) => setAiVolume(Number(e.target.value))}
                  className="block w-full accent-indigo-600"
                />
                <MeterBar
                  label="AI 返回电平（MRT3）"
                  rms={stats.aiRms}
                  colorClass="bg-indigo-500"
                />
              </div>
            </div>

            <div className="rounded-2xl bg-slate-900/5 p-3 text-xs leading-relaxed text-slate-600">
              <p className="font-medium text-slate-800">
                启动远程 Server 参考命令：
              </p>
              <code className="mt-1.5 block overflow-x-auto rounded-lg bg-slate-900 px-3 py-2 font-mono text-[11px] text-slate-100">
                ssh a6000 &apos;cd ~/code/eeg_music &amp;&amp;
                XLA_PYTHON_CLIENT_PREALLOCATE=false JAX_PLATFORMS=cuda
                ../magenta-realtime/.venv/bin/python -m
                eeg_music.server.hybrid_live --host 100.108.156.46 --port
                8766&apos;
              </code>
            </div>
          </section>
        </div>

        {/* Bottom: Hover-sustain Pentatonic Play Surface */}
        <section className="mt-5 space-y-4 rounded-3xl bg-white/70 p-5 shadow-lg backdrop-blur sm:p-6">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-base font-semibold text-slate-900">
                五声音阶悬停主音（C 大调）
              </h2>
              <p className="text-xs text-slate-500">
                键盘 A/S/D/F/G 或 1–5 触发，Space 离开释放；高度区带迟滞{" "}
                {Math.round(HEIGHT_HYSTERESIS_FRAC * 100)}%
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <label className="flex cursor-pointer items-center gap-1.5 rounded-xl bg-white px-3 py-1.5 font-medium text-slate-700 shadow-sm">
                <input
                  type="checkbox"
                  checked={latchMode}
                  onChange={(e) => setLatchMode(e.target.checked)}
                  className="accent-indigo-600"
                />
                锁存延音
              </label>
              <button
                type="button"
                onClick={() => {
                  stopDemo();
                  setActiveZone(null);
                }}
                className="cursor-pointer rounded-xl bg-white px-3 py-1.5 font-medium text-slate-700 shadow-sm hover:bg-slate-50"
              >
                释放静音 (Space)
              </button>
              <button
                type="button"
                onClick={() =>
                  demoKind === "follow15" ? stopDemo(true) : startFollowDemo()
                }
                className={`cursor-pointer rounded-xl px-3 py-1.5 font-medium shadow-sm ${
                  demoKind === "follow15"
                    ? "bg-amber-500 text-white hover:bg-amber-600"
                    : "bg-emerald-600 text-white hover:bg-emerald-700"
                }`}
              >
                {demoKind === "follow15"
                  ? "取消 15 秒演示"
                  : "15 秒预设主音演示"}
              </button>
              <button
                type="button"
                onClick={() =>
                  demoKind === "preset"
                    ? stopDemo()
                    : startDemo(STAGE2_SEQUENCE, 3000, "Stage 2 验收序列")
                }
                className={`cursor-pointer rounded-xl px-3 py-1.5 font-medium shadow-sm ${
                  demoKind === "preset"
                    ? "bg-amber-500 text-white"
                    : "bg-indigo-600 text-white hover:bg-indigo-700"
                }`}
              >
                {demoKind === "preset"
                  ? "停止演示"
                  : "自动演示 C4→E4→G4→A4→C4 (3s/音)"}
              </button>
              <button
                type="button"
                onClick={() => startDemo(DEMO_SEQUENCE, 1800, "快速试听")}
                className="cursor-pointer rounded-xl bg-white px-3 py-1.5 font-medium text-indigo-700 shadow-sm hover:bg-indigo-50"
              >
                快速旋律
              </button>
            </div>
          </div>

          {demoLabel && (
            <div className="rounded-xl bg-indigo-50 px-3 py-2 text-xs font-medium text-indigo-800">
              {demoKind === "follow15"
                ? `正在回放（预设输入，非 AI 作曲）：${demoLabel}`
                : `正在自动演奏：${demoLabel}`}
            </div>
          )}

          {/* Height slider simulating physical sensor */}
          <div className="rounded-2xl bg-white/80 p-4">
            <div className="flex items-center justify-between text-xs text-slate-600">
              <span>模拟手部高度</span>
              <span className="font-mono font-semibold text-slate-900">
                {heightCm.toFixed(1)} cm ·{" "}
                {activeNote ? activeNote.name : "离开"}
              </span>
            </div>
            <input
              type="range"
              min={HEIGHT_MIN_CM}
              max={HEIGHT_MAX_CM}
              step={0.1}
              value={heightCm}
              onChange={(e) => handleHeightChange(Number(e.target.value))}
              className="mt-2 block w-full accent-indigo-600"
            />
            <div className="mt-2 grid grid-cols-5 text-center text-[11px] font-medium text-slate-500">
              {PENTATONIC_NOTES.map((note, idx) => (
                <span
                  key={note.name}
                  className={
                    activeZone === idx ? "font-semibold text-indigo-700" : ""
                  }
                >
                  {note.name}
                </span>
              ))}
            </div>
          </div>

          {/* Note buttons */}
          <div className="grid grid-cols-5 gap-2 sm:gap-3">
            {PENTATONIC_NOTES.map((note, idx) => {
              const pressed = activeZone === idx;
              return (
                <button
                  key={note.name}
                  type="button"
                  aria-pressed={pressed}
                  onPointerDown={(e) => {
                    stopDemo();
                    const width =
                      (HEIGHT_MAX_CM - HEIGHT_MIN_CM) / PENTATONIC_NOTES.length;
                    setHeightCm(
                      Number((HEIGHT_MIN_CM + (idx + 0.5) * width).toFixed(1)),
                    );
                    if (latchMode) {
                      setActiveZone((prev) => (prev === idx ? null : idx));
                    } else {
                      e.currentTarget.setPointerCapture(e.pointerId);
                      setActiveZone(idx);
                    }
                  }}
                  onLostPointerCapture={() => {
                    if (!latchMode) {
                      setActiveZone((prev) => (prev === idx ? null : prev));
                    }
                  }}
                  className={`flex h-24 cursor-pointer flex-col items-center justify-center rounded-2xl border transition select-none touch-none ${
                    pressed
                      ? "translate-y-0.5 border-indigo-600 bg-indigo-600 text-white shadow-md"
                      : "border-white bg-white/90 text-slate-900 shadow-sm hover:bg-white"
                  }`}
                >
                  <span className="text-xl font-semibold">{note.name}</span>
                  <span
                    className={`mt-1 font-mono text-xs ${pressed ? "text-indigo-100" : "text-slate-500"}`}
                  >
                    {note.freqHz.toFixed(1)} Hz
                  </span>
                  <span
                    className={`mt-1 text-[10px] ${pressed ? "text-indigo-200" : "text-slate-400"}`}
                  >
                    {note.keyHint}
                  </span>
                </button>
              );
            })}
          </div>
        </section>
      </div>
    </main>
  );
}

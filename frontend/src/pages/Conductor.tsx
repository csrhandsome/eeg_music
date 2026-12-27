import { useEffect, useRef, useState, type RefObject } from "react";
import HandCamera from "./HandCamera";
import { Stroke, tapTempo } from "../logic/conductor";
import {
  HEIGHT_MAX_CM,
  HEIGHT_MIN_CM,
  PENTATONIC_NOTES,
  type HybridAudioEngine,
} from "../logic/HybridAudioEngine";

type Props = {
  engine: RefObject<HybridAudioEngine | null>;
  tempo: number | null;
  setTempo: (value: number | null) => void;
  pulse: number | null;
  setPulse: (value: number | null) => void;
  zone: number | null;
  move: (height: number) => void;
  release: () => void;
  energy: number;
  panic: () => void;
};

export default function Conductor({
  engine,
  tempo,
  setTempo,
  pulse,
  setPulse,
  zone,
  move,
  release,
  energy,
  panic,
}: Props) {
  const [camera, setCamera] = useState(false);
  const [speed, setSpeed] = useState(96);
  const [beat, setBeat] = useState(-1);
  const stroke = useRef<Stroke | null>(null);
  const [drums, setDrums] = useState(75);
  const volume = (energy * drums) / 75;
  const taps = useRef<number[]>([]);
  const next = useRef(0);
  const index = useRef(0);
  const level = useRef(volume);
  useEffect(() => {
    level.current = volume;
  }, [volume]);

  useEffect(() => {
    const audio = engine.current;
    if (!tempo || !audio) return;
    const step = 60 / tempo;
    const tick = () => {
      const now = audio.clockTime();
      if (next.current < now - 0.08) next.current = now;
      if (next.current > now + 0.025) return;
      audio.playBeat(Math.max(now, next.current), index.current, level.current);
      setBeat(index.current);
      index.current = (index.current + 1) % 4;
      next.current += step;
    };
    tick();
    const timer = window.setInterval(tick, 12);
    return () => window.clearInterval(timer);
  }, [engine, tempo]);

  function stop() {
    engine.current?.stopDrums();
    stroke.current = null;
    setTempo(null);
    setBeat(-1);
    taps.current = [];
    index.current = 0;
    next.current = 0;
  }

  function tap() {
    const audio = engine.current;
    if (!audio) return;
    const measured = tapTempo(taps.current, performance.now());
    if (measured === null) return;
    const now = audio.clockTime();
    const bpm = measured || speed;
    if (!measured) index.current = 0;
    // Avoid a second hit when a manual downbeat lands on the auto beat.
    if (!tempo || Math.abs(now - (next.current - 60 / tempo)) > 0.12) {
      audio.playBeat(now, index.current, volume);
      setBeat(index.current);
      index.current = (index.current + 1) % 4;
    }
    next.current = now + 60 / bpm;
    setSpeed(bpm);
    setTempo(bpm);
  }

  useEffect(() => {
    function key(e: KeyboardEvent) {
      if (e.code === "Escape") {
        setCamera(false);
        stop();
        panic();
        return;
      }
      if (
        e.repeat ||
        e.isComposing ||
        e.ctrlKey ||
        e.metaKey ||
        e.altKey ||
        (e.target instanceof HTMLElement &&
          (e.target.isContentEditable ||
            e.target.matches(
              "input:not([type=range]):not([type=checkbox]),textarea,select",
            )))
      )
        return;
      if (e.code === "KeyT") tap();
    }
    window.addEventListener("keydown", key);
    window.addEventListener("blur", release);
    return () => {
      window.removeEventListener("keydown", key);
      window.removeEventListener("blur", release);
    };
  });

  function slide(el: HTMLElement, y: number) {
    const rect = el.getBoundingClientRect();
    const pos = Math.min(1, Math.max(0, (rect.bottom - y) / rect.height));
    move(HEIGHT_MIN_CM + pos * (HEIGHT_MAX_CM - HEIGHT_MIN_CM));
  }

  return (
    <section className="mt-5 rounded-3xl bg-slate-950 p-5 text-white shadow-xl">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
        <button
          aria-pressed={camera}
          className="rounded-xl bg-white/15 px-4 py-2 text-sm"
          onClick={() => {
            if (!camera) engine.current?.clockTime();
            setCamera(!camera);
          }}
        >
          {camera ? "关闭摄像头" : "开启摄像头"}
        </button>
        <span className="text-xs text-slate-300">
          双手识别仅在本机运行 · 不上传视频
        </span>
      </div>
      {camera && (
        <HandCamera
          zone={zone}
          onTap={tap}
          onPitch={(pos) =>
            move(HEIGHT_MIN_CM + pos * (HEIGHT_MAX_CM - HEIGHT_MIN_CM))
          }
          onRelease={release}
          onClose={() => setCamera(false)}
        />
      )}
      <div className="grid gap-6 sm:grid-cols-2">
        <div>
          <div className="flex justify-between text-sm text-teal-200">
            <b>左手 · 指挥</b>
            <span>4 / 4 本地鼓点</span>
          </div>
          <div className="my-4 flex items-center justify-between">
            <span>
              <strong className="text-4xl tabular-nums">{speed}</strong> BPM
            </span>
            <div className="flex gap-2">
              {[0, 1, 2, 3].map((i) => (
                <span
                  key={i}
                  className={`h-4 w-4 rounded-full ${i === beat ? "bg-teal-300 ring-4 ring-teal-300/20" : "bg-slate-700"}`}
                />
              ))}
            </div>
          </div>
          <input
            aria-label="指挥速度"
            type="range"
            min={40}
            max={200}
            value={speed}
            className="w-full accent-teal-300"
            onChange={(e) => {
              const n = Number(e.target.value);
              taps.current = [];
              setSpeed(n);
              if (tempo) setTempo(n);
            }}
          />
          <div className="my-3 flex gap-2">
            <button
              className="flex-1 touch-none rounded-xl bg-teal-300 py-4 font-bold text-slate-950"
              onPointerDown={(e) => {
                e.currentTarget.setPointerCapture(e.pointerId);
                stroke.current = new Stroke();
                tap();
              }}
              onPointerMove={(e) => {
                if (!e.currentTarget.hasPointerCapture(e.pointerId)) return;
                const rect = e.currentTarget.getBoundingClientRect();
                if (
                  stroke.current?.sample((e.clientY - rect.top) / rect.height)
                )
                  tap();
              }}
              onLostPointerCapture={() => {
                stroke.current = null;
              }}
              onClick={(e) => {
                if (e.detail === 0) tap();
              }}
            >
              打拍 T · 按住上下挥动
            </button>
            <button
              className="rounded-xl bg-slate-800 px-4 disabled:opacity-40"
              disabled={!tempo}
              onClick={stop}
            >
              停鼓
            </button>
          </div>
          <p className="text-xs text-slate-300">
            连续打拍定速，松手后保持。Esc 全停。
          </p>
        </div>
        <div>
          <div className="mb-3 flex justify-between text-sm text-indigo-200">
            <b>右手 · 主旋律</b>
            <span>按住上下滑动，松开停音</span>
          </div>
          <div
            className="flex touch-none flex-col-reverse overflow-hidden rounded-xl select-none"
            onPointerDown={(e) => {
              e.currentTarget.setPointerCapture(e.pointerId);
              slide(e.currentTarget, e.clientY);
            }}
            onPointerMove={(e) => {
              if (e.currentTarget.hasPointerCapture(e.pointerId))
                slide(e.currentTarget, e.clientY);
            }}
            onLostPointerCapture={release}
          >
            {PENTATONIC_NOTES.map((n, i) => (
              <div
                key={n.name}
                className={`flex h-9 items-center justify-between border-b border-white/10 px-4 font-mono ${i === zone ? "bg-indigo-400 text-slate-950" : "bg-indigo-950"}`}
              >
                {n.name}
                <span className="mx-4 h-px grow bg-current opacity-25" />
                {"ASDFG"[i]}
              </div>
            ))}
          </div>
        </div>
      </div>
      <div className="mt-5 flex flex-wrap items-center gap-3 border-t border-white/15 pt-4 text-sm">
        <button
          className="rounded-lg bg-rose-950 px-3 py-1 text-rose-100"
          onClick={() => {
            setCamera(false);
            stop();
            panic();
          }}
        >
          全停 Esc
        </button>
        <label>
          鼓点 {drums}%{" "}
          <input
            className="w-20 accent-teal-300"
            type="range"
            min={0}
            max={100}
            value={drums}
            onChange={(e) => setDrums(Number(e.target.value))}
          />
        </label>
        <label>
          <input
            type="checkbox"
            checked={pulse !== null}
            onChange={(e) => setPulse(e.target.checked ? 80 : null)}
          />{" "}
          模拟心率
        </label>
        <input
          type="range"
          aria-label="模拟心率值"
          disabled={pulse === null}
          min={50}
          max={150}
          value={pulse ?? 80}
          onChange={(e) => setPulse(Number(e.target.value))}
          className="accent-rose-300"
        />
        <span>{pulse ?? "—"} bpm</span>
        <span className="text-xs text-slate-300">
          影响鼓点力度与 AI 层次，不改变速度
        </span>
      </div>
    </section>
  );
}

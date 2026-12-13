import { useEffect, useRef, useState } from "react";

import { LiveKeys } from "../logic/LiveKeys";

const pitches = [60, 62, 64, 65, 67, 69, 71, 72, 74, 76];
const labels = ["哆", "来", "咪", "发", "嗦", "啦", "西", "哆⁺", "来⁺", "咪⁺"];
const keys = "QWERTYUIOP".split("");
const melody = keys.map((key, i) => ({ key, label: labels[i], tones: [pitches[i]] }));
// Close voicings keep the bass part mostly below the melody.
const chords = [
  { key: "A", label: "C", tones: [48, 52, 55] },
  { key: "S", label: "G", tones: [47, 50, 55] },
  { key: "D", label: "Am", tones: [48, 52, 57] },
  { key: "F", label: "F", tones: [48, 53, 57] },
  { key: "G", label: "Dm", tones: [50, 53, 57] },
  { key: "H", label: "Em", tones: [52, 55, 59] },
  { key: "J", label: "G7", tones: [47, 50, 53, 55] },
  { key: "K", label: "C△7", tones: [48, 52, 55, 59] },
  { key: "L", label: "Am7", tones: [45, 48, 52, 55] },
];
const bindings = new Map([...melody, ...chords].map(item => ["Key" + item.key, item.tones]));
const initialPrompt = "warm piano, soft bass, mellow jazz";

function playStream(mix: { current: number }, read: () => string, status: (s: string) => void, ended: () => void) {
  const audio = new AudioContext();
  const backing = audio.createGain();
  backing.gain.value = mix.current;
  backing.connect(audio.destination);
  const socket = new WebSocket("ws://" + location.host + "/mrt");
  socket.binaryType = "arraybuffer";
  let timer = 0;
  let next = 0;
  let outstanding = 0;
  let stopped = false;
  const stop = () => {
    if (stopped) return;
    stopped = true;
    clearTimeout(timer);
    socket.close();
    void audio.close();
  };
  const request = () => {
    if (socket.readyState !== WebSocket.OPEN || stopped) return;
    if (backing.gain.value !== mix.current) {
      backing.gain.setTargetAtTime(mix.current, audio.currentTime, 0.015);
    }
    // Include in-flight chunks in the playback horizon, so input stays responsive.
    while (outstanding < 4 && Math.max(0, next - audio.currentTime) + outstanding * 0.2 < 0.76) {
      socket.send(read());
      outstanding++;
    }
    timer = window.setTimeout(request, 25);
  };
  socket.onopen = async () => {
    await audio.resume();
    request();
  };
  socket.onclose = (event) => {
    if (stopped) return;
    stop();
    status(event.code === 1013 ? "已有演奏进行中" : "连接中断，请重新开始");
    ended();
  };
  socket.onmessage = ({ data }) => {
    if (stopped) return;
    outstanding--;
    const pcm = new Int16Array(data);
    const buffer = audio.createBuffer(2, pcm.length / 2, 48000);
    for (let channel = 0; channel < 2; channel++) {
      const output = buffer.getChannelData(channel);
      for (let i = 0; i < output.length; i++) output[i] = pcm[i * 2 + channel] / 32768;
    }
    const source = audio.createBufferSource();
    source.buffer = buffer;
    source.connect(backing);
    if (next <= audio.currentTime) next = audio.currentTime + 0.4;
    source.start(next);
    next += buffer.duration;
    status("合奏中");

  };
  return stop;
}

export default function LivePage() {
  const [status, setStatus] = useState("准备就绪");
  const [playing, setPlaying] = useState(false);
  const [draft, setDraft] = useState("");
  const [prompt, setPrompt] = useState(initialPrompt);
  const [queued, setQueued] = useState(0);
  const queue = useRef<string[]>([]);
  const currentPrompt = useRef(initialPrompt);
  const [attention, setAttention] = useState(50);
  const [meditation, setMeditation] = useState(50);
  const [sensor, setSensor] = useState("手动模拟");
  const [sensorError, setSensorError] = useState(false);
  const [midi, setMidi] = useState("连接 MIDI");
  const [active, setActive] = useState<number[][]>([]);
  const instrument = useRef<LiveKeys | null>(null);
  const [volume, setVolume] = useState(80);
  const keyLevel = useRef(0.8);
  const [backing, setBacking] = useState(55);
  const mix = useRef(0.55);
  useEffect(() => {
    mix.current = backing / 100 * (active.length ? 0.65 : 1);
  }, [active, backing]);
  const controls = useRef(new Map<string, number[]>());
  const pending = useRef(new Set<number>());
  const stop = useRef<() => void>(() => {});
  const disconnectMidi = useRef<() => void>(() => {});
  const connection = useRef<WebSocket | null>(null);
  const mood = attention - meditation > 20 ? "energetic, rhythmic, upbeat"
    : meditation - attention > 20 ? "peaceful, spacious, slow" : "steady, flowing";
  const style = useRef("");
  useEffect(() => { style.current = mood; }, [mood]);
  const attentionRef = useRef(attention);
  const meditationRef = useRef(meditation);
  useEffect(() => {
    attentionRef.current = attention;
    meditationRef.current = meditation;
  }, [attention, meditation]);

  function sendPrompt() {
    const text = draft.trim();
    if (!text) return;
    queue.current.push(text);
    setQueued(queue.current.length);
    setDraft("");
  }

  function note(key: string, tones?: number[], velocity = 100) {
    // Give each input independent voices even when chords share a pitch.
    for (const pitch of controls.current.get(key) ?? []) {
      instrument.current?.release(key + ":" + pitch);
    }
    if (!tones) {
      controls.current.delete(key);
    } else {
      instrument.current ??= new LiveKeys(keyLevel.current);
      controls.current.set(key, tones);
      for (const pitch of tones) {
        instrument.current.press(key + ":" + pitch, pitch, velocity / tones.length);
        pending.current.add(pitch);
      }
    }
    setActive([...controls.current.values()]);
  }

  useEffect(() => {
    const blur = () => {
      instrument.current?.silence();
      controls.current.clear();
      pending.current.clear();
      setActive([]);
    };
    const keyDown = (event: KeyboardEvent) => {
      if (event.repeat || event.isComposing || event.ctrlKey || event.metaKey || event.altKey) return;
      const target = event.target;
      if (target instanceof HTMLElement && (target.isContentEditable ||
          target.matches("textarea, select, input:not([type=range])"))) return;
      const tones = bindings.get(event.code);
      if (tones) note(event.code, tones);
    };
    const keyUp = (event: KeyboardEvent) => {
      if (controls.current.has(event.code)) note(event.code);
    };
    window.addEventListener("keydown", keyDown);
    window.addEventListener("keyup", keyUp);
    window.addEventListener("blur", blur);
    return () => {
      window.removeEventListener("keydown", keyDown);
      window.removeEventListener("keyup", keyUp);
      window.removeEventListener("blur", blur);
      stop.current();
      disconnectMidi.current();
      instrument.current?.close();
      instrument.current = null;
      connection.current?.close();
    };
  }, []);

  async function connectMidi() {
    try {
      const access = await navigator.requestMIDIAccess();
      const inputs = Array.from(access.inputs.values());
      if (!inputs.length) return setMidi("未找到 MIDI · 重试");
      inputs.forEach(input => {
        input.onmidimessage = event => {
          if (!event.data) return;
          const [command, pitch, velocity] = event.data;
          const type = command >> 4;
          const id = "midi:" + input.id + ":" + (command & 15) + ":" + pitch;
          if (type === 9 && velocity) note(id, [pitch], velocity);
          else if (type === 8 || type === 9) note(id);
        };
      });
      disconnectMidi.current = () => {
        inputs.forEach(input => { input.onmidimessage = null; });
        for (const key of controls.current.keys()) if (key.startsWith("midi:")) note(key);
        setMidi("连接 MIDI");
      };
      setMidi("断开 MIDI");
    } catch { setMidi("MIDI 不可用 · 重试"); }
  }

  function connectSensor() {
    if (connection.current) {
      connection.current.close();
      return;
    }
    setSensorError(false);
    const ws = new WebSocket("ws://127.0.0.1:5501/ws");
    connection.current = ws;
    setSensor("等待数据");
    ws.onmessage = ({data}) => {
      let frame;
      try { frame = JSON.parse(data); } catch { return; }
      if (!frame || typeof frame !== "object") return;
      const valid = (value: number) => Number.isFinite(value) && value >= 0 && value <= 100;
      if (valid(frame.attention)) setAttention(Math.round(frame.attention));
      if (valid(frame.meditation)) setMeditation(Math.round(frame.meditation));
      if (valid(frame.attention) || valid(frame.meditation)) setSensor("脑电已接入");
    };
    ws.onerror = () => setSensorError(true);
    ws.onclose = () => {
      connection.current = null;
      setSensor("手动模拟");
    };
  }

  function toggle() {
    if (playing) {
      stop.current();
      setPlaying(false);
      setStatus("已停止");
      return;
    }
    pending.current.clear();
    setPlaying(true);
    setStatus("正在生成…");
    stop.current = playStream(mix, () => {
      const notes = [...new Set([...[...controls.current.values()].flat(), ...pending.current])];
      pending.current.clear();
      const next = queue.current.shift();
      if (next) {
        currentPrompt.current = next;
        setPrompt(next);
        setQueued(queue.current.length);
      }
      return JSON.stringify({
        prompt: currentPrompt.current,
        notes,
        attention: attentionRef.current,
        meditation: meditationRef.current,
      });
    }, setStatus, () => setPlaying(false));
  }

  return <main className="absolute inset-0 overflow-y-auto text-slate-900">
    <div className="mx-auto max-w-2xl px-5 py-8 sm:py-14">
      <div className="flex justify-between text-sm"><a href="#/">← 首页</a><span role="status">{status}</span></div>
      <h1 className="mt-8 mb-6 text-3xl font-semibold">实时 AI 合奏</h1>
      <section className="space-y-5 rounded-3xl bg-white/65 p-5 shadow-lg sm:p-8">
        <form onSubmit={event => { event.preventDefault(); sendPrompt(); }}>
          <div className="flex justify-between font-medium">
            <label htmlFor="style">音乐风格</label>
            {queued > 0 && <span className="text-sm text-indigo-700">待发送 {queued} 条</span>}
          </div>
          <p className="mt-1 break-words text-sm text-slate-600" aria-live="polite">当前 · {prompt}</p>
          <div className="mt-3 flex gap-2">
            <input id="style" value={draft} maxLength={200} placeholder="输入下一条 Prompt，回车发送"
              onKeyDown={e => {
                if (e.key === "Enter" && e.nativeEvent.isComposing) e.preventDefault();
              }}
              onChange={e => setDraft(e.target.value)}
              className="min-w-0 flex-1 rounded-xl bg-white p-3 text-sm outline-indigo-400" />
            <button disabled={!draft.trim()} className="cursor-pointer rounded-xl bg-indigo-600 px-4 text-white disabled:opacity-50">发送</button>
          </div>
        </form>
        <div className="flex items-center justify-between text-sm"><span>{sensor}</span>
          <button className="cursor-pointer text-indigo-800" onClick={connectSensor}>{sensor === "手动模拟" ? "接入脑电" : "断开脑电"}</button>
        </div>
        {sensorError && <p className="text-sm text-red-800">无法连接本机 5501 端口的脑电服务，当前使用模拟值。</p>}
        <div className="grid grid-cols-2 gap-6">
          {[{title:"专注", value:attention, set:setAttention}, {title:"放松", value:meditation, set:setMeditation}].map(item =>
            <label key={item.title}>{item.title} · {item.value}
              <input className="mt-2 block w-full accent-indigo-600" type="range" value={item.value} disabled={sensor === "脑电已接入"}
                onChange={e => item.set(+e.target.value)} />
            </label>)}
        </div>
        <div className="flex justify-between text-sm"><span>{mood}</span>
          <button className="cursor-pointer text-indigo-800" onClick={() => midi === "断开 MIDI" ? disconnectMidi.current() : void connectMidi()}>{midi}</button>
        </div>
        { [melody, chords].map(row => (
          <div key={row[0].key} role="group" aria-label={row === melody ? "旋律" : "和弦"}
            className="flex gap-0.5 sm:gap-1.5">
            {row.map(({ key, label, tones }) => {
              const pressed = active.includes(tones) || (row === melody && active.some(notes => notes.length === 1 && notes[0] === tones[0]));
              const color = row === melody ? "h-24 bg-white" : "h-16 bg-slate-800 text-white";
              return <button key={key} aria-pressed={pressed}
                className={`min-w-0 flex-1 touch-none cursor-pointer select-none rounded-lg shadow-sm ${color} aria-pressed:translate-y-1 aria-pressed:bg-indigo-600 aria-pressed:text-white`}
                onPointerDown={e => {
                  e.currentTarget.setPointerCapture(e.pointerId);
                  note("pointer" + e.pointerId, tones);
                }}
                onLostPointerCapture={e => note("pointer" + e.pointerId)}
                onKeyDown={e => {
                  if (e.key === " " && !e.repeat) note("space" + key, tones);
                }}
                onKeyUp={e => { if (e.key === " ") note("space" + key); }}
                onBlur={() => note("space" + key)}>
                <kbd className="block font-semibold">{key}</kbd>
                <span className="mt-1 block whitespace-nowrap text-[10px] sm:text-sm">{label}</span>
              </button>;
            })}
          </div>
        ))}
        <div className="grid grid-cols-2 gap-6 text-sm">
          <label>我的琴声 · {volume}%
            <input className="mt-2 block w-full accent-indigo-600" type="range" value={volume}
              onChange={e => {
                setVolume(+e.target.value);
                keyLevel.current = +e.target.value / 100;
                instrument.current?.setVolume(keyLevel.current);
              }} />
          </label>
          <label>AI 伴奏 · {backing}%
            <input className="mt-2 block w-full accent-indigo-600" type="range" value={backing}
              onChange={e => setBacking(+e.target.value)} />
          </label>
        </div>
        <button onClick={toggle} className="w-full cursor-pointer rounded-2xl bg-slate-900 py-4 text-lg font-medium text-white">{playing ? "停止合奏" : "开始合奏"}</button>
      </section>
    </div>
  </main>;
}

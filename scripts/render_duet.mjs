#!/usr/bin/env node
import { spawn } from "node:child_process";
import fs from "node:fs";
import http from "node:http";
import { createRequire } from "node:module";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const SAMPLE_RATE = 48000;
const CHANNELS = 2;
const DURATION_S = 15;
const TOTAL_FRAMES = SAMPLE_RATE * DURATION_S;

const DEFAULT_LEAD_VOLUME = 0.8;
const DEFAULT_AI_VOLUME = 0.65;
const DEFAULT_REPLY_LEVEL = 0.55;

const DEFAULT_NOTE_SCHEDULE = [
  { t: 0, note: "C4" },
  { t: 3, note: "E4" },
  { t: 6, note: "G4" },
  { t: 9, note: "A4" },
  { t: 9.25, note: "G4" },
  { t: 9.5, note: "E4" },
  { t: 9.75, note: "D4" },
  { t: 10, note: "C4" },
  { t: 10.5, note: null },
  { t: 13, note: "G4" },
  { t: 14.5, note: null },
];

const STRESS_NOTE_SCHEDULE = [
  { t: 0, note: "C4" },
  { t: 2.5, note: null },
  { t: 5.0, note: "G4" },
  { t: 5.6, note: null },
  { t: 5.72, note: "G4" },
  { t: 6.3, note: "G4" },
  { t: 7.0, note: "C4" },
  { t: 7.12, note: "D4" },
  { t: 7.24, note: "E4" },
  { t: 7.36, note: "G4" },
  { t: 7.48, note: "A4" },
  { t: 7.6, note: "E4" },
  { t: 7.72, note: "D4" },
  { t: 7.84, note: "D4" },
  { t: 7.96, note: null },
  { t: 8.1, note: "A4" },
  { t: 11.5, note: null },
  { t: 11.65, note: "A4" },
  { t: 12.5, note: "G4" },
  { t: 12.62, note: "E4" },
  { t: 12.74, note: "E4" },
  { t: 12.86, note: "C4" },
  { t: 12.98, note: null },
];

const DEFAULT_DIFF_WINDOWS = [
  { label: "0.00-0.25s (C4 atk)", startS: 0, endS: 0.25 },
  { label: "3.00-3.25s (E4 atk)", startS: 3, endS: 3.25 },
  { label: "6.00-6.25s (G4 atk)", startS: 6, endS: 6.25 },
  { label: "9.00-10.10s (rapid)", startS: 9, endS: 10.1 },
  { label: "10.50-11.00s (rel)", startS: 10.5, endS: 11.0 },
  { label: "13.00-13.25s (G4 atk)", startS: 13, endS: 13.25 },
  { label: "14.50-15.00s (rel)", startS: 14.5, endS: 15.0 },
];

const STRESS_DIFF_WINDOWS = [
  { label: "0.00-2.50s (hold C4)", startS: 0, endS: 2.5 },
  { label: "2.50-5.00s (pause)", startS: 2.5, endS: 5.0 },
  { label: "5.00-7.00s (re+dup)", startS: 5.0, endS: 7.0 },
  { label: "7.00-8.10s (0.12s)", startS: 7.0, endS: 8.1 },
  { label: "8.10-11.50s (hold A4)", startS: 8.1, endS: 11.5 },
  { label: "11.50-12.50s (re+hld)", startS: 11.5, endS: 12.5 },
  { label: "12.50-13.20s (0.12s)", startS: 12.5, endS: 13.2 },
  { label: "13.20-15.00s (tail)", startS: 13.2, endS: 15.0 },
];

const SCRIPT_DIR = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(SCRIPT_DIR, "..");
const BEFORE_TS_PATH = path.join(REPO_ROOT, "runs", "duet", "before.ts");
const AFTER_TS_PATH = path.join(REPO_ROOT, "frontend", "src", "logic", "HybridAudioEngine.ts");
const DEFAULT_OUTPUT_DIR = path.join(REPO_ROOT, "runs", "duet");
const DEFAULT_WAV_PATH = path.join(REPO_ROOT, "runs", "duet", "performance.wav");
const TS_MODULE_PATH = path.join(REPO_ROOT, "frontend", "node_modules", "typescript", "lib", "typescript.js");

const ALLOWED_OUTPUTS = new Set(["before_mix", "before_ai", "after_mix", "after_ai"]);

function assertRuntime() {
  const major = Number(process.versions.node.split(".")[0]);
  if (typeof globalThis.WebSocket !== "function") {
    throw new Error(
      `Global WebSocket is required (Node 22+/24). Current Node: ${process.version} (${process.execPath})`,
    );
  }
  if (!Number.isFinite(major) || major < 22) {
    console.warn(`[warn] Expected Node 24, running ${process.version}`);
  }
}

function resolveBackingWavPath() {
  const envPath = process.env.DUET_WAV?.trim();
  if (!envPath) return DEFAULT_WAV_PATH;
  return path.isAbsolute(envPath) ? envPath : path.resolve(process.cwd(), envPath);
}

function resolveOutputDir() {
  const envOut = process.env.DUET_OUT?.trim();
  if (!envOut) return DEFAULT_OUTPUT_DIR;
  return path.isAbsolute(envOut) ? envOut : path.resolve(process.cwd(), envOut);
}

function resolveReplyLevel() {
  const raw = process.env.DUET_REPLY?.trim();
  if (raw === undefined || raw === "") return DEFAULT_REPLY_LEVEL;
  const value = Number(raw);
  if (!Number.isFinite(value) || value < 0 || value > 1) {
    throw new Error(`Invalid DUET_REPLY="${raw}": expected a number in [0, 1]`);
  }
  return value;
}

function resolveStressMode() {
  return process.env.DUET_STRESS?.trim() === "1";
}

function loadTypeScript() {
  if (!fs.existsSync(TS_MODULE_PATH)) {
    throw new Error(`TypeScript not found at ${TS_MODULE_PATH}`);
  }
  const require = createRequire(import.meta.url);
  return require(TS_MODULE_PATH);
}

function transpileTsFile(ts, filePath) {
  if (!fs.existsSync(filePath)) {
    throw new Error(`Source file not found: ${filePath}`);
  }
  const source = fs.readFileSync(filePath, "utf8");
  const result = ts.transpileModule(source, {
    fileName: path.basename(filePath),
    compilerOptions: {
      target: ts.ScriptTarget.ES2022,
      module: ts.ModuleKind.ES2022,
      isolatedModules: true,
      sourceMap: false,
      removeComments: false,
    },
    reportDiagnostics: true,
  });

  const diagnostics = result.diagnostics ?? [];
  const errors = diagnostics.filter((d) => d.category === ts.DiagnosticCategory.Error);
  if (errors.length > 0) {
    const formatted = errors
      .map((d) => ts.flattenDiagnosticMessageText(d.messageText, "\n"))
      .join("\n");
    throw new Error(`TypeScript transpile failed for ${filePath}:\n${formatted}`);
  }
  return { source, code: result.outputText };
}

function buildHtmlPage() {
  return `<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>Duet Offline Render</title>
</head>
<body>
<script>
window.__renderDuetAll = async function __renderDuetAll(config) {
  const { sampleRate, channels, totalFrames, schedule, leadVolume, aiVolume, replyLevel } = config;

  const backingResp = await fetch("/backing.wav");
  if (!backingResp.ok) {
    throw new Error("Failed to fetch /backing.wav: HTTP " + backingResp.status);
  }
  const backingBytes = await backingResp.arrayBuffer();

  const decodeCtx = new OfflineAudioContext(channels, 128, sampleRate);
  const decodedBacking = await decodeCtx.decodeAudioData(backingBytes.slice(0));
  const backingInfo = {
    sampleRate: decodedBacking.sampleRate,
    channels: decodedBacking.numberOfChannels,
    length: decodedBacking.length,
    durationS: decodedBacking.duration,
  };

  function encodeWavInt16(audioBuffer) {
    const numChannels = audioBuffer.numberOfChannels;
    const numFrames = audioBuffer.length;
    const sr = audioBuffer.sampleRate;
    const blockAlign = numChannels * 2;
    const dataSize = numFrames * blockAlign;
    const buf = new ArrayBuffer(44 + dataSize);
    const view = new DataView(buf);

    const writeStr = (offset, str) => {
      for (let i = 0; i < str.length; i++) view.setUint8(offset + i, str.charCodeAt(i));
    };

    writeStr(0, "RIFF");
    view.setUint32(4, 36 + dataSize, true);
    writeStr(8, "WAVE");
    writeStr(12, "fmt ");
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);
    view.setUint16(22, numChannels, true);
    view.setUint32(24, sr, true);
    view.setUint32(28, sr * blockAlign, true);
    view.setUint16(32, blockAlign, true);
    view.setUint16(34, 16, true);
    writeStr(36, "data");
    view.setUint32(40, dataSize, true);

    const chData = [];
    for (let ch = 0; ch < numChannels; ch++) chData.push(audioBuffer.getChannelData(ch));

    let offset = 44;
    let sumSq = 0;
    let peak = 0;
    let clipped = 0;
    for (let i = 0; i < numFrames; i++) {
      for (let ch = 0; ch < numChannels; ch++) {
        let s = chData[ch][i];
        if (!Number.isFinite(s)) s = 0;
        const abs = Math.abs(s);
        if (abs > peak) peak = abs;
        if (abs > 1.0) clipped++;
        sumSq += s * s;
        const clamped = Math.max(-1, Math.min(1, s));
        view.setInt16(offset, Math.round(clamped * 32767), true);
        offset += 2;
      }
    }

    return {
      buffer: buf,
      rms: Math.sqrt(sumSq / (numFrames * numChannels)),
      peak,
      clipped,
    };
  }

  function makeBackingCopy(targetCtx, srcBuffer) {
    const copy = targetCtx.createBuffer(
      srcBuffer.numberOfChannels,
      srcBuffer.length,
      srcBuffer.sampleRate,
    );
    for (let ch = 0; ch < srcBuffer.numberOfChannels; ch++) {
      copy.getChannelData(ch).set(srcBuffer.getChannelData(ch));
    }
    return copy;
  }

  async function renderVariant(variant) {
    const mod = await import(variant.moduleUrl);
    if (typeof mod.HybridAudioEngine !== "function") {
      throw new Error(variant.name + ": missing HybridAudioEngine export");
    }
    if (!Array.isArray(mod.PENTATONIC_NOTES)) {
      throw new Error(variant.name + ": missing PENTATONIC_NOTES export");
    }

    const noteFreqs = new Map();
    for (const item of mod.PENTATONIC_NOTES) {
      noteFreqs.set(item.name, item.freqHz);
    }

    const resolvedSchedule = schedule.map((ev) => {
      if (ev.note === null) return { t: ev.t, note: null, freqHz: null };
      if (!noteFreqs.has(ev.note)) {
        throw new Error(variant.name + ": unknown note " + ev.note);
      }
      return { t: ev.t, note: ev.note, freqHz: noteFreqs.get(ev.note) };
    });

    const offlineCtx = new OfflineAudioContext(channels, totalFrames, sampleRate);
    const realResume = offlineCtx.resume.bind(offlineCtx);

    let engineResumeCalls = 0;
    let realResumeCalls = 0;
    offlineCtx.resume = function guardedResume() {
      engineResumeCalls += 1;
      return Promise.resolve();
    };

    const OriginalAudioContext = window.AudioContext;
    let injectedCalls = 0;
    window.AudioContext = function InjectedOfflineAudioContext() {
      injectedCalls += 1;
      return offlineCtx;
    };
    if (OriginalAudioContext && OriginalAudioContext.prototype) {
      window.AudioContext.prototype = OriginalAudioContext.prototype;
    }

    const trace = [];
    const suspendErrors = [];

    try {
      const engine = new mod.HybridAudioEngine(
        () => ({
          prompt: "warm ambient piano and soft strings",
          role: "bass+drums+other",
          musiccocaCfg: 3.0,
          audioCfg: 3.0,
          roleCfg: 1.5,
          stepFrames: 5,
          eegEnabled: false,
          expressive: true,
          replyLevel,
        }),
        () => {},
      );

      // Apply mixer before ensureAudioContext so leadGain initializes cleanly to 0 for *_ai.wav
      engine.setMixer(leadVolume, aiVolume, variant.leadMuted, false);
      const ctx = engine.ensureAudioContext();
      if (ctx !== offlineCtx) {
        throw new Error(variant.name + ": ensureAudioContext did not use injected OfflineAudioContext");
      }
      if (injectedCalls !== 1) {
        throw new Error(variant.name + ": expected 1 AudioContext construction, got " + injectedCalls);
      }
      if (!engine.aiInput) {
        throw new Error(variant.name + ": engine.aiInput is missing; refusing to bypass EQ via aiGain");
      }

      const eqNodesPresent = {
        aiInput: Boolean(engine.aiInput),
        aiSubEq: Boolean(engine.aiSubEq),
        aiHarmEq: Boolean(engine.aiHarmEq),
        aiOverEq: Boolean(engine.aiOverEq),
        aiAirEq: Boolean(engine.aiAirEq),
        aiExprTrim: Boolean(engine.aiExprTrim),
        aiGain: Boolean(engine.aiGain),
      };

      // Route backing audio into engine.aiInput so it traverses the full expressive EQ chain
      const backingSrc = ctx.createBufferSource();
      backingSrc.buffer = makeBackingCopy(ctx, decodedBacking);
      backingSrc.connect(engine.aiInput);
      backingSrc.start(0);

      // Snapshot t=0 note before starting offline render
      const zeroEvents = resolvedSchedule.filter((ev) => ev.t === 0);
      const timedEvents = resolvedSchedule
        .filter((ev) => ev.t > 0 && ev.t < totalFrames / sampleRate)
        .sort((a, b) => a.t - b.t);

      for (const ev of zeroEvents) {
        const beforeResumes = engineResumeCalls;
        engine.setLeadNote(ev.freqHz);
        trace.push({
          t: ev.t,
          actualTime: offlineCtx.currentTime,
          note: ev.note,
          freqHz: ev.freqHz,
          stateBeforeResume: offlineCtx.state,
          engineResumeTriggered: engineResumeCalls > beforeResumes,
          subEqFreq: engine.aiSubEq?.frequency?.value ?? null,
          subEqGain: engine.aiSubEq?.gain?.value ?? null,
          harmEqGain: engine.aiHarmEq?.gain?.value ?? null,
          overEqGain: engine.aiOverEq?.gain?.value ?? null,
          exprTrimGain: engine.aiExprTrim?.gain?.value ?? null,
        });
      }

      const suspendPromises = timedEvents.map((ev) =>
        offlineCtx.suspend(ev.t).then(async () => {
          const beforeResumes = engineResumeCalls;
          const stateAtSuspend = offlineCtx.state;
          try {
            if (stateAtSuspend !== "suspended") {
              throw new Error(
                variant.name + ": expected suspended state at t=" + ev.t + ", got " + stateAtSuspend,
              );
            }
            engine.setLeadNote(ev.freqHz);
            trace.push({
              t: ev.t,
              actualTime: offlineCtx.currentTime,
              note: ev.note,
              freqHz: ev.freqHz,
              stateBeforeResume: stateAtSuspend,
              engineResumeTriggered: engineResumeCalls > beforeResumes,
              subEqFreq: engine.aiSubEq?.frequency?.value ?? null,
              subEqGain: engine.aiSubEq?.gain?.value ?? null,
              harmEqGain: engine.aiHarmEq?.gain?.value ?? null,
              overEqGain: engine.aiOverEq?.gain?.value ?? null,
              exprTrimGain: engine.aiExprTrim?.gain?.value ?? null,
            });
          } catch (err) {
            suspendErrors.push(err instanceof Error ? err.message : String(err));
          } finally {
            realResumeCalls += 1;
            await realResume();
          }
        }),
      );

      const tStart = performance.now();
      const rendered = await offlineCtx.startRendering();
      await Promise.all(suspendPromises);
      const renderMs = Math.round(performance.now() - tStart);

      if (suspendErrors.length > 0) {
        throw new Error(variant.name + ": suspend errors: " + suspendErrors.join("; "));
      }
      if (realResumeCalls !== timedEvents.length) {
        throw new Error(
          variant.name + ": expected " + timedEvents.length + " real resumes, got " + realResumeCalls,
        );
      }
      if (rendered.length !== totalFrames || rendered.numberOfChannels !== channels) {
        throw new Error(
          variant.name +
            ": unexpected rendered shape " +
            rendered.numberOfChannels +
            "ch x " +
            rendered.length,
        );
      }

      const encoded = encodeWavInt16(rendered);
      const uploadResp = await fetch("/upload/" + variant.name, {
        method: "POST",
        headers: { "Content-Type": "audio/wav" },
        body: encoded.buffer,
      });
      if (!uploadResp.ok) {
        throw new Error(variant.name + ": upload failed HTTP " + uploadResp.status);
      }

      return {
        name: variant.name,
        leadMuted: variant.leadMuted,
        renderMs,
        rms: encoded.rms,
        peak: encoded.peak,
        clipped: encoded.clipped,
        engineResumeCalls,
        realResumeCalls,
        eqNodesPresent,
        trace,
      };
    } finally {
      offlineCtx.resume = realResume;
      window.AudioContext = OriginalAudioContext;
    }
  }

  const variants = [
    { name: "before_mix", moduleUrl: "/before.js", leadMuted: false },
    { name: "before_ai", moduleUrl: "/before.js", leadMuted: true },
    { name: "after_mix", moduleUrl: "/after.js", leadMuted: false },
    { name: "after_ai", moduleUrl: "/after.js", leadMuted: true },
  ];

  const results = [];
  for (const variant of variants) {
    results.push(await renderVariant(variant));
  }
  return { backingInfo, results };
};
</script>
</body>
</html>
`;
}

function startLocalServer(files, outputDir) {
  return new Promise((resolve, reject) => {
    const server = http.createServer((req, res) => {
      const reqUrl = new URL(req.url || "/", "http://127.0.0.1");

      if (req.method === "GET" && reqUrl.pathname === "/") {
        res.writeHead(200, { "Content-Type": "text/html; charset=utf-8" });
        res.end(files.html);
        return;
      }
      if (req.method === "GET" && reqUrl.pathname === "/before.js") {
        res.writeHead(200, { "Content-Type": "application/javascript; charset=utf-8" });
        res.end(files.beforeJs);
        return;
      }
      if (req.method === "GET" && reqUrl.pathname === "/after.js") {
        res.writeHead(200, { "Content-Type": "application/javascript; charset=utf-8" });
        res.end(files.afterJs);
        return;
      }
      if (req.method === "GET" && reqUrl.pathname === "/backing.wav") {
        res.writeHead(200, {
          "Content-Type": "audio/wav",
          "Content-Length": String(files.backingWav.byteLength),
        });
        res.end(files.backingWav);
        return;
      }
      if (req.method === "POST" && reqUrl.pathname.startsWith("/upload/")) {
        const name = reqUrl.pathname.slice("/upload/".length);
        if (!ALLOWED_OUTPUTS.has(name)) {
          res.writeHead(400, { "Content-Type": "text/plain; charset=utf-8" });
          res.end("Invalid output name");
          return;
        }
        const chunks = [];
        req.on("data", (chunk) => chunks.push(chunk));
        req.on("end", () => {
          const data = Buffer.concat(chunks);
          if (
            data.length <= 44 ||
            data.toString("ascii", 0, 4) !== "RIFF" ||
            data.toString("ascii", 8, 12) !== "WAVE"
          ) {
            res.writeHead(400, { "Content-Type": "text/plain; charset=utf-8" });
            res.end("Invalid WAV payload");
            return;
          }
          fs.mkdirSync(outputDir, { recursive: true });
          const outPath = path.join(outputDir, `${name}.wav`);
          fs.writeFileSync(outPath, data);
          res.writeHead(200, { "Content-Type": "text/plain; charset=utf-8" });
          res.end("ok");
        });
        req.on("error", (err) => {
          res.writeHead(500, { "Content-Type": "text/plain; charset=utf-8" });
          res.end(String(err));
        });
        return;
      }

      res.writeHead(404, { "Content-Type": "text/plain; charset=utf-8" });
      res.end("Not found");
    });

    server.on("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const addr = server.address();
      if (!addr || typeof addr === "string") {
        reject(new Error("Failed to bind loopback server"));
        return;
      }
      resolve({ server, url: `http://127.0.0.1:${addr.port}/` });
    });
  });
}

function launchChromeHeadless(userDataDir) {
  const chromeBin = process.env.CHROME_BIN || "google-chrome";
  const args = [
    "--headless=new",
    "--disable-gpu",
    "--mute-audio",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-extensions",
    "--disable-sync",
    "--disable-background-networking",
    "--disable-component-update",
    "--disable-default-apps",
    "--autoplay-policy=no-user-gesture-required",
    "--remote-debugging-port=0",
    "--remote-debugging-address=127.0.0.1",
    `--user-data-dir=${userDataDir}`,
    "about:blank",
  ];

  const proc = spawn(chromeBin, args, {
    stdio: ["ignore", "pipe", "pipe"],
  });

  return new Promise((resolve, reject) => {
    let stderrBuf = "";
    let settled = false;

    const timer = setTimeout(() => {
      if (!settled) {
        settled = true;
        reject(new Error(`Timed out waiting for Chrome CDP endpoint.\nStderr:\n${stderrBuf}`));
      }
    }, 15000);

    const onChunk = (chunk) => {
      const text = chunk.toString("utf8");
      stderrBuf += text;
      const match = stderrBuf.match(/DevTools listening on (ws:\/\/127\.0\.0\.1:\d+\/[^\s]+)/);
      if (match && !settled) {
        settled = true;
        clearTimeout(timer);
        resolve({ proc, wsUrl: match[1] });
      }
    };

    proc.stderr.on("data", onChunk);
    proc.stdout.on("data", onChunk);
    proc.once("error", (err) => {
      if (!settled) {
        settled = true;
        clearTimeout(timer);
        reject(new Error(`Failed to spawn ${chromeBin}: ${err.message}`));
      }
    });
    proc.once("exit", (code, signal) => {
      if (!settled) {
        settled = true;
        clearTimeout(timer);
        reject(
          new Error(
            `Chrome exited early (code=${code}, signal=${signal}).\nStderr:\n${stderrBuf}`,
          ),
        );
      }
    });
  });
}

class CdpClient {
  constructor(wsUrl) {
    this.ws = new globalThis.WebSocket(wsUrl);
    this.nextId = 1;
    this.pending = new Map();
    this.eventListeners = new Map();
  }

  async connect(timeoutMs = 10000) {
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error("CDP WebSocket connect timeout")), timeoutMs);
      this.ws.addEventListener("open", () => {
        clearTimeout(timer);
        resolve();
      }, { once: true });
      this.ws.addEventListener("error", () => {
        clearTimeout(timer);
        reject(new Error("CDP WebSocket connection error"));
      }, { once: true });
    });

    this.ws.addEventListener("message", (event) => {
      const msg = JSON.parse(String(event.data));
      if (typeof msg.id === "number") {
        const entry = this.pending.get(msg.id);
        if (!entry) return;
        this.pending.delete(msg.id);
        clearTimeout(entry.timer);
        if (msg.error) {
          entry.reject(new Error(`CDP ${entry.method} failed: ${msg.error.message}`));
        } else {
          entry.resolve(msg.result);
        }
        return;
      }
      if (msg.method) {
        const key = `${msg.sessionId || ""}:${msg.method}`;
        const listeners = this.eventListeners.get(key);
        if (listeners) {
          for (const fn of [...listeners]) fn(msg.params);
        }
      }
    });

    this.ws.addEventListener("close", () => {
      for (const entry of this.pending.values()) {
        clearTimeout(entry.timer);
        entry.reject(new Error(`CDP socket closed while waiting for ${entry.method}`));
      }
      this.pending.clear();
    });
  }

  send(method, params = {}, sessionId, timeoutMs = 120000) {
    const id = this.nextId++;
    const payload = sessionId ? { id, method, params, sessionId } : { id, method, params };
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new Error(`CDP ${method} timed out after ${timeoutMs}ms`));
      }, timeoutMs);
      this.pending.set(id, { resolve, reject, timer, method });
      this.ws.send(JSON.stringify(payload));
    });
  }

  on(method, sessionId, handler) {
    const key = `${sessionId || ""}:${method}`;
    let list = this.eventListeners.get(key);
    if (!list) {
      list = new Set();
      this.eventListeners.set(key, list);
    }
    list.add(handler);
    return () => list.delete(handler);
  }

  waitForEvent(method, sessionId, timeoutMs = 15000) {
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        off();
        reject(new Error(`Timed out waiting for CDP event ${method}`));
      }, timeoutMs);
      const off = this.on(method, sessionId, (params) => {
        clearTimeout(timer);
        off();
        resolve(params);
      });
    });
  }

  close() {
    try {
      this.ws.close();
    } catch {
      // ignore
    }
  }
}

function readWavInt16(filePath) {
  const buf = fs.readFileSync(filePath);
  if (buf.length < 44 || buf.toString("ascii", 0, 4) !== "RIFF" || buf.toString("ascii", 8, 12) !== "WAVE") {
    throw new Error(`Invalid WAV file: ${filePath}`);
  }
  let offset = 12;
  let audioFormat = 0;
  let channels = 0;
  let sampleRate = 0;
  let bitsPerSample = 0;
  let dataOffset = -1;
  let dataSize = 0;

  while (offset + 8 <= buf.length) {
    const id = buf.toString("ascii", offset, offset + 4);
    const size = buf.readUInt32LE(offset + 4);
    const bodyStart = offset + 8;
    if (id === "fmt ") {
      audioFormat = buf.readUInt16LE(bodyStart);
      channels = buf.readUInt16LE(bodyStart + 2);
      sampleRate = buf.readUInt32LE(bodyStart + 4);
      bitsPerSample = buf.readUInt16LE(bodyStart + 14);
    } else if (id === "data") {
      dataOffset = bodyStart;
      dataSize = size;
      break;
    }
    offset = bodyStart + size + (size % 2);
  }

  if (audioFormat !== 1 || bitsPerSample !== 16 || dataOffset < 0) {
    throw new Error(
      `Unsupported WAV format in ${filePath} (fmt=${audioFormat}, bits=${bitsPerSample})`,
    );
  }
  const sampleCount = Math.floor(dataSize / 2);
  const samples = new Int16Array(sampleCount);
  for (let i = 0; i < sampleCount; i++) {
    samples[i] = buf.readInt16LE(dataOffset + i * 2);
  }
  return { channels, sampleRate, frames: Math.floor(sampleCount / channels), samples };
}

function toDb(linear) {
  return linear > 0 ? `${(20 * Math.log10(linear)).toFixed(2)} dBFS` : "-inf dBFS";
}

function computeStats(wav) {
  let sumSq = 0;
  let peak = 0;
  for (let i = 0; i < wav.samples.length; i++) {
    const s = wav.samples[i] / 32768;
    sumSq += s * s;
    const a = Math.abs(s);
    if (a > peak) peak = a;
  }
  return { rms: Math.sqrt(sumSq / wav.samples.length), peak };
}

function compareWavs(label, beforePath, afterPath, diffWindows) {
  const a = readWavInt16(beforePath);
  const b = readWavInt16(afterPath);
  if (a.channels !== b.channels || a.sampleRate !== b.sampleRate || a.frames !== b.frames) {
    throw new Error(
      `WAV shape mismatch for ${label}: before=${a.channels}ch/${a.sampleRate}Hz/${a.frames} vs after=${b.channels}ch/${b.sampleRate}Hz/${b.frames}`,
    );
  }
  const aStats = computeStats(a);
  const bStats = computeStats(b);

  let sumSq = 0;
  let maxDiff = 0;
  let changed = 0;
  for (let i = 0; i < a.samples.length; i++) {
    const dInt = b.samples[i] - a.samples[i];
    if (dInt !== 0) changed += 1;
    const d = dInt / 32768;
    sumSq += d * d;
    const ad = Math.abs(d);
    if (ad > maxDiff) maxDiff = ad;
  }
  const diffRms = Math.sqrt(sumSq / a.samples.length);

  console.log(`\n[diff] ${label}`);
  console.log(
    `  before: rms=${aStats.rms.toFixed(6)} (${toDb(aStats.rms)}), peak=${aStats.peak.toFixed(6)} (${toDb(aStats.peak)})`,
  );
  console.log(
    `  after : rms=${bStats.rms.toFixed(6)} (${toDb(bStats.rms)}), peak=${bStats.peak.toFixed(6)} (${toDb(bStats.peak)})`,
  );
  console.log(
    `  delta : rms=${diffRms.toFixed(6)} (${toDb(diffRms)}), max=${maxDiff.toFixed(6)} (${toDb(maxDiff)}), changed=${changed}/${a.samples.length}`,
  );

  if (changed > 0) {
    for (const w of diffWindows) {
      const start = Math.max(0, Math.floor(w.startS * a.sampleRate) * a.channels);
      const end = Math.min(a.samples.length, Math.floor(w.endS * a.sampleRate) * a.channels);
      let wSumSq = 0;
      let wMax = 0;
      for (let i = start; i < end; i++) {
        const d = (b.samples[i] - a.samples[i]) / 32768;
        wSumSq += d * d;
        const ad = Math.abs(d);
        if (ad > wMax) wMax = ad;
      }
      const wRms = Math.sqrt(wSumSq / Math.max(1, end - start));
      console.log(
        `    ${w.label.padEnd(22)} rms=${wRms.toFixed(6)} (${toDb(wRms)}), max=${wMax.toFixed(6)}`,
      );
    }
  }
  return { changed, diffRms, maxDiff };
}

async function main() {
  assertRuntime();

  const backingWavPath = resolveBackingWavPath();
  const outputDir = resolveOutputDir();
  const replyLevel = resolveReplyLevel();
  const stressMode = resolveStressMode();
  const noteSchedule = stressMode ? STRESS_NOTE_SCHEDULE : DEFAULT_NOTE_SCHEDULE;
  const diffWindows = stressMode ? STRESS_DIFF_WINDOWS : DEFAULT_DIFF_WINDOWS;

  if (!fs.existsSync(backingWavPath)) {
    throw new Error(`Backing WAV not found: ${backingWavPath}`);
  }
  const backingWav = fs.readFileSync(backingWavPath);

  const ts = loadTypeScript();
  const before = transpileTsFile(ts, BEFORE_TS_PATH);
  const after = transpileTsFile(ts, AFTER_TS_PATH);
  const sourcesIdentical = before.source === after.source;

  console.log(`[duet] before: ${path.relative(REPO_ROOT, BEFORE_TS_PATH)}`);
  console.log(`[duet] after : ${path.relative(REPO_ROOT, AFTER_TS_PATH)}`);
  console.log(`[duet] wav   : ${backingWavPath} (${backingWav.byteLength} bytes)`);
  console.log(`[duet] out   : ${outputDir}`);
  console.log(`[duet] reply : ${replyLevel}`);
  console.log(`[duet] mode  : ${stressMode ? "stress" : "default"} (${noteSchedule.length} events)`);
  if (sourcesIdentical) {
    console.log("[warn] before.ts and HybridAudioEngine.ts are currently byte-identical.");
  }

  const { server, url } = await startLocalServer(
    {
      html: buildHtmlPage(),
      beforeJs: before.code,
      afterJs: after.code,
      backingWav,
    },
    outputDir,
  );

  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), "eeg-duet-cdp-"));
  let chromeProc = null;
  let cdp = null;

  try {
    const launched = await launchChromeHeadless(userDataDir);
    chromeProc = launched.proc;
    cdp = new CdpClient(launched.wsUrl);
    await cdp.connect();

    const { targetId } = await cdp.send("Target.createTarget", { url: "about:blank" });
    const { sessionId } = await cdp.send("Target.attachToTarget", {
      targetId,
      flatten: true,
    });

    await cdp.send("Page.enable", {}, sessionId);
    await cdp.send("Runtime.enable", {}, sessionId);

    const pageErrors = [];
    cdp.on("Runtime.exceptionThrown", sessionId, (params) => {
      const desc =
        params?.exceptionDetails?.exception?.description ||
        params?.exceptionDetails?.text ||
        "Unknown browser exception";
      pageErrors.push(desc);
    });
    cdp.on("Runtime.consoleAPICalled", sessionId, (params) => {
      if (params?.type === "error") {
        const text = (params.args || []).map((a) => a.value ?? a.description ?? "").join(" ");
        pageErrors.push(`console.error: ${text}`);
      }
    });

    const loaded = cdp.waitForEvent("Page.loadEventFired", sessionId, 15000);
    await cdp.send("Page.navigate", { url }, sessionId);
    await loaded;

    const evalExpr = `window.__renderDuetAll(${JSON.stringify({
      sampleRate: SAMPLE_RATE,
      channels: CHANNELS,
      totalFrames: TOTAL_FRAMES,
      schedule: noteSchedule,
      leadVolume: DEFAULT_LEAD_VOLUME,
      aiVolume: DEFAULT_AI_VOLUME,
      replyLevel,
    })})`;

    const evalResp = await cdp.send(
      "Runtime.evaluate",
      {
        expression: evalExpr,
        awaitPromise: true,
        returnByValue: true,
      },
      sessionId,
      120000,
    );

    if (evalResp.exceptionDetails) {
      const msg =
        evalResp.exceptionDetails.exception?.description ||
        evalResp.exceptionDetails.text ||
        "Runtime.evaluate failed";
      throw new Error(`Browser render failed:\n${msg}`);
    }
    if (pageErrors.length > 0) {
      console.warn(`[warn] browser errors observed:\n${pageErrors.join("\n")}`);
    }

    const { backingInfo, results } = evalResp.result.value;
    console.log(
      `[backing] decoded ${backingInfo.channels}ch @ ${backingInfo.sampleRate} Hz, ${backingInfo.length} frames (${backingInfo.durationS.toFixed(3)}s)`,
    );
    if (Math.abs(backingInfo.durationS - DURATION_S) > 0.1) {
      console.warn(
        `[warn] backing duration is ${backingInfo.durationS.toFixed(3)}s (expected ~${DURATION_S}s)`,
      );
    }

    for (const r of results) {
      const outPath = path.join(outputDir, `${r.name}.wav`);
      console.log(
        `\n[render] ${r.name} -> ${outPath} (${r.renderMs}ms, leadMuted=${r.leadMuted})`,
      );
      console.log(
        `  float32: rms=${r.rms.toFixed(6)} (${toDb(r.rms)}), peak=${r.peak.toFixed(6)} (${toDb(r.peak)}), clipped=${r.clipped}`,
      );
      console.log(
        `  resume : engineCalls=${r.engineResumeCalls} (guarded), realResumes=${r.realResumeCalls}`,
      );
      const eqFlags = Object.entries(r.eqNodesPresent)
        .map(([k, v]) => `${k}=${v ? "yes" : "no"}`)
        .join(" ");
      console.log(`  graph  : ${eqFlags}`);
      for (const ev of r.trace) {
        const dtMs = ((ev.actualTime - ev.t) * 1000).toFixed(2);
        const label = ev.note ?? "RELEASE";
        const subF = ev.subEqFreq === null ? "-" : ev.subEqFreq.toFixed(1);
        const subG = ev.subEqGain === null ? "-" : ev.subEqGain.toFixed(2);
        const trimG = ev.exprTrimGain === null ? "-" : ev.exprTrimGain.toFixed(3);
        console.log(
          `    t=${ev.t.toFixed(2).padStart(5)}s (actual=${ev.actualTime.toFixed(4)}s, +${dtMs}ms) ${label.padEnd(7)} state=${ev.stateBeforeResume} engResume=${ev.engineResumeTriggered} subEq=${subF}Hz/${subG}dB trim=${trimG}`,
        );
      }
    }

    const aiDiff = compareWavs(
      "before_ai vs after_ai",
      path.join(outputDir, "before_ai.wav"),
      path.join(outputDir, "after_ai.wav"),
      diffWindows,
    );
    const mixDiff = compareWavs(
      "before_mix vs after_mix",
      path.join(outputDir, "before_mix.wav"),
      path.join(outputDir, "after_mix.wav"),
      diffWindows,
    );
    const beforeLeadCheck = compareWavs(
      "before_ai vs before_mix (lead check)",
      path.join(outputDir, "before_ai.wav"),
      path.join(outputDir, "before_mix.wav"),
      diffWindows,
    );
    const afterLeadCheck = compareWavs(
      "after_ai vs after_mix (lead check)",
      path.join(outputDir, "after_ai.wav"),
      path.join(outputDir, "after_mix.wav"),
      diffWindows,
    );

    if (beforeLeadCheck.changed === 0 || afterLeadCheck.changed === 0) {
      console.warn("[warn] lead stem appears identical to ai stem (leadMuted check failed?)");
    }
    if (!sourcesIdentical && aiDiff.changed === 0 && mixDiff.changed === 0) {
      console.warn(
        "[warn] before.ts and HybridAudioEngine.ts differ, yet rendered WAVs are bit-identical!",
      );
    }
    console.log(`\n[done] Wrote ${outputDir}/{before,after}_{mix,ai}.wav`);
  } finally {
    if (cdp) cdp.close();
    if (chromeProc && !chromeProc.killed) {
      chromeProc.kill("SIGTERM");
    }
    await new Promise((resolve) => server.close(() => resolve()));
    try {
      fs.rmSync(userDataDir, { recursive: true, force: true });
    } catch {
      // ignore temp cleanup failure
    }
  }
}

main().catch((err) => {
  console.error(`[error] ${err instanceof Error ? err.stack || err.message : String(err)}`);
  process.exitCode = 1;
});

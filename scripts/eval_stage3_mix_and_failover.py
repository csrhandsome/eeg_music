"""Stage 3A end-to-end dual-path mixing, logging, and WS failover evaluation.

Spawns a real local aiohttp ``/hybrid_mrt`` WebSocket server serving real Stage 2
MRT3 ``ai_only.wav`` chunks, forcibly disconnects the server between t=6.0s and
t=10.0s, and verifies:
- 0 dropped local lead samples
- Smooth click-free AI fade-out on disconnect and fade-in on reconnect
- Sample-aligned 3-stem WAVs (user_lead.wav, ai_backing.wav, mix.wav)
- Distinct t_capture / t_generate / t_play timestamps in events.jsonl

Run with:
    .venv/bin/python scripts/eval_stage3_mix_and_failover.py
"""

from __future__ import annotations

import asyncio
import json
import math
import socket
import sys
import time
import wave
from pathlib import Path
from typing import Any

import numpy as np
from aiohttp import web

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from eeg_music.hybrid.engine import HybridInstrumentEngine, RemoteAccompanimentClient  # noqa: E402
from eeg_music.hybrid.height_controller import HeightZoneConfig, HeightZoneController  # noqa: E402
from eeg_music.hybrid.lead_sampler import LocalLeadSampler, load_wav_float32, write_wav_pcm16  # noqa: E402
from eeg_music.hybrid.mixer import DualPathMixer, DualPathMixerConfig  # noqa: E402
from eeg_music.hybrid.session_logger import EEG_BAND_KEYS, SessionLogger  # noqa: E402
from eeg_music.server.hybrid_live import BLOCK_SAMPLES, SAMPLE_RATE, create_hybrid_app  # noqa: E402

STAGE2_AI_WAV = REPO_ROOT / "runs" / "hybrid_stage2" / "p0_s0" / "lead_guided" / "ai_only.wav"
OUT_DIR = REPO_ROOT / "runs" / "hybrid_stage3"
SEQUENCE_NOTES = ("C4", "E4", "G4", "A4", "C4")
NOTE_DURATION_S = 3.0
NUM_CHUNKS = 75  # 75 * 200 ms = 15.0 s
DISCONNECT_CHUNK = 30  # t = 6.0 s
RECONNECT_CHUNK = 50   # t = 10.0 s


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _load_ai_chunks(total_chunks: int = NUM_CHUNKS) -> tuple[list[np.ndarray], str]:
    if STAGE2_AI_WAV.is_file():
        sr, audio = load_wav_float32(STAGE2_AI_WAV)
        if sr != SAMPLE_RATE:
            raise ValueError(f"Expected {SAMPLE_RATE} Hz WAV, got {sr}")
        chunks: list[np.ndarray] = []
        for i in range(total_chunks):
            start = (i * BLOCK_SAMPLES) % max(1, audio.shape[0] - BLOCK_SAMPLES + 1)
            if audio.shape[0] >= (i + 1) * BLOCK_SAMPLES:
                start = i * BLOCK_SAMPLES
            chunks.append(np.ascontiguousarray(audio[start : start + BLOCK_SAMPLES], dtype=np.float32))
        return chunks, str(STAGE2_AI_WAV)

    # Graceful synthetic fallback if Stage 2 WAV is absent
    chunks = []
    freqs = (261.63, 329.63, 392.00, 440.00, 261.63)
    for i in range(total_chunks):
        f = freqs[min(len(freqs) - 1, i // 15)]
        t = (i * BLOCK_SAMPLES + np.arange(BLOCK_SAMPLES, dtype=np.float32)) / float(SAMPLE_RATE)
        w = (0.12 * np.sin(2.0 * np.pi * f * t)).astype(np.float32)
        chunks.append(np.repeat(w[:, None], 2, axis=1))
    return chunks, "synthetic_fallback"


class _ReplayHybridBackend:
    """Serves real Stage 2 MRT3 chunks indexed by chunk_index."""

    def __init__(self, chunks: list[np.ndarray]) -> None:
        self._chunks = chunks
        self.reset_calls = 0

    def reset(self) -> None:
        self.reset_calls += 1

    def process_chunk(
        self,
        header: dict[str, Any],
        lead_audio: np.ndarray,
        step_frames: int,
    ) -> tuple[np.ndarray, dict[str, Any]]:
        t0 = time.time()
        idx = int(header.get("chunk_index", 0)) % len(self._chunks)
        # Tiny simulated compute delay so t_generate_start < t_generate_end distinctly
        time.sleep(0.002)
        t1 = time.time()
        return self._chunks[idx].copy(), {
            "t_generate_start": t0,
            "t_generate_end": t1,
            "generate_ms": round(1000.0 * (t1 - t0), 2),
            "step_frames": step_frames,
        }


def _zone_center(cfg: HeightZoneConfig, note: str) -> float:
    width = (cfg.max_cm - cfg.min_cm) / len(cfg.notes)
    for idx, (name, _, _) in enumerate(cfg.notes):
        if name == note:
            return cfg.min_cm + (idx + 0.5) * width
    raise KeyError(note)


def _wav_frame_count(path: Path) -> int:
    with wave.open(str(path), "rb") as wf:
        return wf.getnframes()


async def run_failover_eval(out_dir: Path = OUT_DIR) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    session_dir = out_dir / "session"
    ai_chunks, source_label = _load_ai_chunks(NUM_CHUNKS)
    port = _free_port()
    ws_url = f"ws://127.0.0.1:{port}/hybrid_mrt"

    backend = _ReplayHybridBackend(ai_chunks)
    runner_holder: dict[str, web.AppRunner | None] = {"runner": None}

    async def start_server() -> None:
        app = create_hybrid_app(backend=backend, default_step_frames=5)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", port)
        await site.start()
        runner_holder["runner"] = runner

    async def stop_server() -> None:
        r = runner_holder["runner"]
        if r is not None:
            await r.cleanup()
            runner_holder["runner"] = None

    cfg = HeightZoneConfig()
    distances: list[float | None] = []
    eeg_samples: list[dict[str, Any]] = []
    for i in range(NUM_CHUNKS):
        note_idx = min(len(SEQUENCE_NOTES) - 1, i // 15)
        distances.append(_zone_center(cfg, SEQUENCE_NOTES[note_idx]))
        eeg_samples.append(
            {
                "bands": {k: round(1000.0 + 100.0 * math.sin(i * 0.2 + j), 2) for j, k in enumerate(EEG_BAND_KEYS)},
                "attention": 55.0 + 10.0 * math.sin(i * 0.1),
                "meditation": 62.0 + 8.0 * math.cos(i * 0.1),
                "poorSignal": 0,
            }
        )

    def mock_policy(obs: dict[str, Any]) -> dict[str, Any]:
        return {
            "action_id": 0,
            "action_params": {"ai_gain": 0.65, "audio_cfg": 1.5},
            "action_prob": 0.85,
            "all_probs": [0.85, 0.15],
            "obs_summary": obs,
        }

    client = RemoteAccompanimentClient(
        ws_url,
        sample_rate=SAMPLE_RATE,
        block_samples=BLOCK_SAMPLES,
        request_timeout_s=0.35,
        reconnect_delay_s=0.05,
        step_frames=5,
    )
    logger = SessionLogger(session_dir, sample_rate=SAMPLE_RATE)
    mixer = DualPathMixer(DualPathMixerConfig(sample_rate=SAMPLE_RATE))
    sampler = LocalLeadSampler(instrument="violin", sample_rate=SAMPLE_RATE, match_target_pitch=True)
    engine = HybridInstrumentEngine(
        controller=HeightZoneController(cfg),
        sampler=sampler,
        mixer=mixer,
        logger=logger,
        ai_client=client,
        policy_fn=mock_policy,
        block_samples=BLOCK_SAMPLES,
        sample_rate=SAMPLE_RATE,
    )

    async def on_chunk_hook(i: int) -> None:
        if i == DISCONNECT_CHUNK:
            print(f"[stage3] chunk={i} (t={i*0.2:.1f}s) -> FORCING WS SERVER DISCONNECT", flush=True)
            await stop_server()
        elif i == RECONNECT_CHUNK:
            print(f"[stage3] chunk={i} (t={i*0.2:.1f}s) -> RESTARTING WS SERVER FOR RECONNECT", flush=True)
            await start_server()
            await asyncio.sleep(0.06)

    await start_server()
    try:
        results = await engine.run_trajectory_async(
            distances,
            eeg_samples=eeg_samples,
            on_chunk_hook=on_chunk_hook,
        )
        # Log a subjective rating covering the full 15s take
        logger.log_rating(
            segment_start_s=0.0,
            segment_end_s=15.0,
            enjoyment=4.5,
            control=5.0,
            collaboration=4.0,
            notes="Stage 3 automated failover verification",
        )
    finally:
        await client.close()
        await stop_server()

    manifest = logger.finalize()

    # Assemble waveforms for detailed failover metrics
    lead_full = np.concatenate([r["lead_block"] for r in results], axis=0)
    ai_eff_full = np.concatenate([r["ai_effective"] for r in results], axis=0)
    mix_full = np.concatenate([r["mix_block"] for r in results], axis=0)
    mix_path = write_wav_pcm16(out_dir / "failover_mix.wav", SAMPLE_RATE, mix_full)

    # Check stem alignment directly from disk
    stem_counts = {
        name: _wav_frame_count(session_dir / f"{name}.wav")
        for name in ("user_lead", "ai_backing", "mix")
    }
    expected_samples = NUM_CHUNKS * BLOCK_SAMPLES
    stems_aligned = all(v == expected_samples for v in stem_counts.values())

    # Check dropped local lead samples during disconnect (chunks 30..49)
    disc_lead_blocks = [results[i]["lead_block"] for i in range(DISCONNECT_CHUNK, RECONNECT_CHUNK)]
    disc_lead_rms = [float(np.sqrt(np.mean(b.astype(np.float64) ** 2))) for b in disc_lead_blocks]
    dropped_lead_samples = int(sum(1 for r in disc_lead_rms if r < 1e-3) * BLOCK_SAMPLES)

    # Check AI fade-out during disconnect and fade-in on reconnect
    disc_ai_rms = [
        float(np.sqrt(np.mean(results[i]["ai_effective"].astype(np.float64) ** 2)))
        for i in range(DISCONNECT_CHUNK + 1, RECONNECT_CHUNK)
    ]
    disconnect_ai_rms_floor = float(min(disc_ai_rms)) if disc_ai_rms else 0.0
    reconnected_chunks = sum(
        1
        for i in range(RECONNECT_CHUNK, NUM_CHUNKS)
        if not results[i]["mixer_status"]["underrun"]
    )
    active_duck_dbs = [
        r["mixer_status"]["duck_gain_db"]
        for r in results
        if r["mixer_status"]["lead_rms"] > 0.02
    ]
    duck_gain_db_mean = float(np.mean(active_duck_dbs)) if active_duck_dbs else 0.0

    # Measure sample step discontinuities specifically at fade-out (chunk 30) and fade-in (chunk 50/51)
    ai_mono = ai_eff_full.mean(axis=1).astype(np.float64)
    ai_diffs = np.abs(np.diff(ai_mono))
    p99_ai = float(np.percentile(ai_diffs[ai_mono[:-1] != 0], 99)) + 1e-12
    fade_out_idx = DISCONNECT_CHUNK * BLOCK_SAMPLES
    fade_out_max_step = float(np.max(ai_diffs[fade_out_idx - 16 : fade_out_idx + 2400]))
    first_reconn = next(
        (i for i in range(RECONNECT_CHUNK, NUM_CHUNKS) if not results[i]["mixer_status"]["underrun"]),
        RECONNECT_CHUNK,
    )
    fade_in_idx = first_reconn * BLOCK_SAMPLES
    fade_in_max_step = float(np.max(ai_diffs[fade_in_idx - 16 : fade_in_idx + 2400]))

    # Verify distinct timestamps in events.jsonl
    events_path = session_dir / "events.jsonl"
    ai_events = [
        json.loads(line)
        for line in events_path.read_text(encoding="utf-8").splitlines()
        if line.strip() and json.loads(line).get("type") == "ai_chunk"
    ]
    distinct_ts_ok = all(
        ev["t_generate_start"] is not None
        and ev["t_generate_end"] is not None
        and ev["t_capture"] <= ev["t_generate_start"] < ev["t_generate_end"] < ev["t_play"]
        for ev in ai_events
        if ev["connected"] and not ev["underrun"]
    )

    report = {
        "ai_audio_source": source_label,
        "sample_rate": SAMPLE_RATE,
        "num_chunks": NUM_CHUNKS,
        "expected_samples": expected_samples,
        "disconnect_window_s": [DISCONNECT_CHUNK * 0.2, RECONNECT_CHUNK * 0.2],
        "dropped_lead_samples": dropped_lead_samples,
        "lead_min_rms_during_disconnect": round(min(disc_lead_rms), 6),
        "disconnect_ai_rms_floor": round(disconnect_ai_rms_floor, 8),
        "reconnected_chunks_received": int(reconnected_chunks),
        "reconnect_count": int(client.reconnect_count),
        "duck_gain_db_mean_active": round(duck_gain_db_mean, 3),
        "fade_out_max_step": round(fade_out_max_step, 5),
        "fade_in_max_step": round(fade_in_max_step, 5),
        "ai_steady_p99_step": round(p99_ai, 5),
        "fade_out_to_p99_ratio": round(fade_out_max_step / p99_ai, 3),
        "fade_in_to_p99_ratio": round(fade_in_max_step / p99_ai, 3),
        "stems_aligned": stems_aligned,
        "stem_samples_on_disk": stem_counts,
        "distinct_timestamps_verified": distinct_ts_ok,
        "event_counts": manifest["event_counts"],
        "has_nan_or_inf": not bool(np.all(np.isfinite(mix_full))),
        "wav_paths": {
            "failover_mix": str(mix_path),
            "user_lead": str(session_dir / "user_lead.wav"),
            "ai_backing": str(session_dir / "ai_backing.wav"),
            "session_mix": str(session_dir / "mix.wav"),
        },
        "session_dir": str(session_dir),
    }

    report_path = out_dir / "failover_report.json"
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    return report


def main() -> None:
    report = asyncio.run(run_failover_eval())
    print(f"[stage3] Report -> {OUT_DIR / 'failover_report.json'}")
    print(f"[stage3] Source -> {report['ai_audio_source']}")
    print(
        f"  dropped_lead_samples={report['dropped_lead_samples']} "
        f"lead_min_rms_disc={report['lead_min_rms_during_disconnect']} "
        f"disc_ai_floor={report['disconnect_ai_rms_floor']} "
        f"reconnected_chunks={report['reconnected_chunks_received']}"
    )
    print(
        f"  duck_mean_db={report['duck_gain_db_mean_active']} "
        f"fade_out/p99={report['fade_out_to_p99_ratio']} "
        f"fade_in/p99={report['fade_in_to_p99_ratio']} "
        f"stems_aligned={report['stems_aligned']} "
        f"distinct_ts={report['distinct_timestamps_verified']}"
    )
    for k, v in report["wav_paths"].items():
        print(f"  WAV {k}: {v}")


if __name__ == "__main__":
    main()

"""Generate 15 s stereo MRT3 accompaniment from ``runs/duet/guide.f32`` on GPU.

Run on a6000 after generating ``runs/duet/guide.f32`` with ``scripts/duet_guide.mjs``:
    XLA_PYTHON_CLIENT_PREALLOCATE=false JAX_PLATFORMS=cuda \
      ../magenta-realtime/.venv/bin/python scripts/eval_duet.py
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from eeg_music.hybrid.lead_sampler import write_wav_pcm16  # noqa: E402
from eeg_music.server.hybrid_live import (  # noqa: E402
    BLOCK_SAMPLES,
    DEFAULT_PROMPT,
    SAMPLE_RATE,
    MRT3HybridBackend,
)

DEFAULT_GUIDE = Path("runs/duet/guide.f32")
DEFAULT_WAV = Path("runs/duet/performance.wav")
DEFAULT_TIMINGS = Path("runs/duet/timings.json")
DEFAULT_SEED = 0
DEFAULT_STEP_FRAMES = 1
DEFAULT_MUSICCOCA_CFG = 2.2
DEFAULT_AUDIO_CFG = 3.0
DEFAULT_ROLE_CFG = 1.0
DEFAULT_ROLE = "bass+other"


def _load_guide_mono(path: Path) -> np.ndarray:
    if not path.is_file():
        raise FileNotFoundError(f"Guide file not found: {path}")
    lead = np.fromfile(path, dtype="<f4")
    if lead.size == 0 or lead.size % BLOCK_SAMPLES != 0:
        raise ValueError(
            f"Expected non-empty guide length divisible by {BLOCK_SAMPLES}, got {lead.size}"
        )
    if not np.all(np.isfinite(lead)):
        raise ValueError("Guide audio contains non-finite values")
    return np.ascontiguousarray(lead, dtype=np.float32)


def run_duet(
    *,
    guide_path: Path = DEFAULT_GUIDE,
    out_wav: Path = DEFAULT_WAV,
    out_timings: Path = DEFAULT_TIMINGS,
    prompt: str = DEFAULT_PROMPT,
    role: str = DEFAULT_ROLE,
    musiccoca_cfg: float = DEFAULT_MUSICCOCA_CFG,
    audio_cfg: float = DEFAULT_AUDIO_CFG,
    role_cfg: float = DEFAULT_ROLE_CFG,
    seed: int = DEFAULT_SEED,
    step_frames: int = DEFAULT_STEP_FRAMES,
) -> dict[str, Any]:
    if step_frames not in (1, 5):
        raise ValueError(f"Unsupported step_frames={step_frames}; expected 1 or 5")

    lead_mono = _load_guide_mono(guide_path)
    n_blocks = lead_mono.size // BLOCK_SAMPLES
    block_duration_s = BLOCK_SAMPLES / SAMPLE_RATE
    budget_ms = round(1000.0 * block_duration_s, 2)

    backend = MRT3HybridBackend(seed=int(seed))
    backend.reset()

    ai_blocks: list[np.ndarray] = []
    chunk_records: list[dict[str, Any]] = []
    gen_ms_list: list[float] = []
    wall_ms_list: list[float] = []

    for idx in range(n_blocks):
        s0 = idx * BLOCK_SAMPLES
        s1 = s0 + BLOCK_SAMPLES
        mono_chunk = np.ascontiguousarray(lead_mono[s0:s1], dtype=np.float32)
        header: dict[str, Any] = {
            "chunk_index": idx,
            "source": "user_lead",
            "prompt": prompt,
            "role": role,
            "musiccoca_cfg": float(musiccoca_cfg),
            "audio_cfg": float(audio_cfg),
            "role_cfg": float(role_cfg),
            "lead_channels": 1,
            "lead_samples": BLOCK_SAMPLES,
            "step_frames": int(step_frames),
        }

        t0 = time.perf_counter()
        pcm, meta = backend.process_chunk(header, mono_chunk, step_frames=int(step_frames))
        wall_ms = round(1000.0 * (time.perf_counter() - t0), 2)

        ai_chunk = np.asarray(pcm, dtype=np.float32)
        if ai_chunk.shape != (BLOCK_SAMPLES, 2) or not np.all(np.isfinite(ai_chunk)):
            raise RuntimeError(
                f"Invalid backend output at chunk {idx}: shape={ai_chunk.shape}"
            )

        gen_ms = float(meta.get("generate_ms", wall_ms))
        lead_rms = float(np.sqrt(np.mean(mono_chunk * mono_chunk)))
        ai_rms = float(np.sqrt(np.mean(ai_chunk * ai_chunk)))

        ai_blocks.append(ai_chunk)
        gen_ms_list.append(round(gen_ms, 2))
        wall_ms_list.append(wall_ms)
        chunk_records.append(
            {
                "chunk_index": idx,
                "t_start_s": round(idx * block_duration_s, 3),
                "t_end_s": round((idx + 1) * block_duration_s, 3),
                "generate_ms": round(gen_ms, 2),
                "wall_ms": wall_ms,
                "guide_masked_frac": meta.get("guide_masked_frac"),
                "lead_rms": round(lead_rms, 6),
                "ai_rms": round(ai_rms, 6),
            }
        )
        print(
            f"[{idx + 1:02d}/{n_blocks:02d}] t={idx * block_duration_s:4.1f}s "
            f"gen={gen_ms:7.2f}ms wall={wall_ms:7.2f}ms "
            f"masked={meta.get('guide_masked_frac')} lead_rms={lead_rms:.4f} ai_rms={ai_rms:.4f}",
            flush=True,
        )

    ai_stereo = np.ascontiguousarray(np.concatenate(ai_blocks, axis=0), dtype=np.float32)
    write_wav_pcm16(out_wav, SAMPLE_RATE, ai_stereo)

    steady = gen_ms_list[1:] if len(gen_ms_list) > 1 else gen_ms_list
    summary = {
        "n_blocks": n_blocks,
        "duration_s": round(n_blocks * block_duration_s, 3),
        "sample_rate": SAMPLE_RATE,
        "block_samples": BLOCK_SAMPLES,
        "realtime_budget_ms": budget_ms,
        "first_chunk_ms": gen_ms_list[0],
        "steady_mean_ms": round(float(np.mean(steady)), 2),
        "steady_p50_ms": round(float(np.percentile(steady, 50)), 2),
        "steady_p95_ms": round(float(np.percentile(steady, 95)), 2),
        "steady_max_ms": round(float(np.max(steady)), 2),
        "all_mean_ms": round(float(np.mean(gen_ms_list)), 2),
        "all_p95_ms": round(float(np.percentile(gen_ms_list, 95)), 2),
        "all_max_ms": round(float(np.max(gen_ms_list)), 2),
        "total_generate_ms": round(float(np.sum(gen_ms_list)), 2),
        "total_wall_ms": round(float(np.sum(wall_ms_list)), 2),
        "over_budget_chunks_after_warmup": int(sum(ms > budget_ms for ms in gen_ms_list[1:])),
    }
    report: dict[str, Any] = {
        "config": {
            "guide_path": str(guide_path),
            "out_wav": str(out_wav),
            "prompt": prompt,
            "role": role,
            "musiccoca_cfg": float(musiccoca_cfg),
            "audio_cfg": float(audio_cfg),
            "role_cfg": float(role_cfg),
            "seed": int(seed),
            "step_frames": int(step_frames),
            "input_channels": 1,
            "output_channels": 2,
        },
        "summary": summary,
        "gen_ms": gen_ms_list,
        "wall_ms": wall_ms_list,
        "chunks": chunk_records,
    }

    out_timings.parent.mkdir(parents=True, exist_ok=True)
    out_timings.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Saved stereo accompaniment -> {out_wav}", flush=True)
    print(f"Saved timings -> {out_timings}", flush=True)
    print(json.dumps(summary, indent=2), flush=True)
    return report


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run MRT3HybridBackend on runs/duet/guide.f32 and record per-block timings."
    )
    parser.add_argument("--guide", type=Path, default=DEFAULT_GUIDE)
    parser.add_argument("--out-wav", type=Path, default=DEFAULT_WAV)
    parser.add_argument("--out-timings", type=Path, default=DEFAULT_TIMINGS)
    parser.add_argument("--prompt", type=str, default=DEFAULT_PROMPT)
    parser.add_argument("--role", type=str, default=DEFAULT_ROLE)
    parser.add_argument("--musiccoca-cfg", type=float, default=DEFAULT_MUSICCOCA_CFG)
    parser.add_argument("--audio-cfg", type=float, default=DEFAULT_AUDIO_CFG)
    parser.add_argument("--role-cfg", type=float, default=DEFAULT_ROLE_CFG)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--step-frames", type=int, choices=(1, 5), default=DEFAULT_STEP_FRAMES)
    return parser


def main(argv: list[str] | None = None) -> None:
    args = _build_parser().parse_args(argv)
    run_duet(
        guide_path=args.guide,
        out_wav=args.out_wav,
        out_timings=args.out_timings,
        prompt=args.prompt,
        role=args.role,
        musiccoca_cfg=args.musiccoca_cfg,
        audio_cfg=args.audio_cfg,
        role_cfg=args.role_cfg,
        seed=args.seed,
        step_frames=args.step_frames,
    )


if __name__ == "__main__":
    main()

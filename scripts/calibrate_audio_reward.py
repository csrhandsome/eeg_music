"""Calibrate AudioRewardEvaluator quantiles and target speeds (delta_z, delta_a) on real MRT audio.

Usage on a6000:
    .venv/bin/python -u scripts/calibrate_audio_reward.py --mrt-model mrt3_base \
        --out data/models/audio_reward_calibration.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
from scipy.io import wavfile

from eeg_music.rl.envs.steering_control import DEFAULT_STYLE_ANCHORS, normalize_vec
from eeg_music.rl.rewards.audio_reward import (
    AudioRewardConfig,
    AudioRewardEvaluator,
    SeamQuantiles,
    compute_seam_metrics,
    extract_timbre_features,
)
from eeg_music.rl.train.train_latent_steering import _create_mrt_evaluator


def _load_wav(path: Path) -> tuple[int, np.ndarray]:
    sr, data = wavfile.read(str(path))
    if data.dtype == np.int16:
        pcm = data.astype(np.float32) / 32768.0
    elif data.dtype == np.int32:
        pcm = data.astype(np.float32) / 2147483648.0
    else:
        pcm = data.astype(np.float32)
    return int(sr), pcm


def _calibrate_seam_from_continuous(
    pcm: np.ndarray, sample_rate: int, chunk_sec: float = 0.2
) -> SeamQuantiles:
    chunk_len = max(int(round(chunk_sec * sample_rate)), 1)
    cfg = AudioRewardConfig(sample_rate=sample_rate)
    clicks, levels, specs, harms = [], [], [], []

    for start in range(chunk_len, len(pcm) - chunk_len + 1, chunk_len):
        prev_c = pcm[start - chunk_len : start]
        curr_c = pcm[start : start + chunk_len]
        _, raw, valid = compute_seam_metrics(prev_c, curr_c, sample_rate, cfg)
        if not valid:
            continue
        clicks.append(raw["click"])
        levels.append(raw["level"])
        specs.append(raw["spec"])
        if raw["harm_valid"] > 0.5:
            harms.append(raw["harm"])

    def q75_q95(vals: list[float], d75: float, d95: float) -> tuple[float, float]:
        if len(vals) < 4:
            return d75, d95
        return float(np.percentile(vals, 75)), float(np.percentile(vals, 95))

    c75, c95 = q75_q95(clicks, 1.2, 3.5)
    l75, l95 = q75_q95(levels, 1.5, 6.0)
    s75, s95 = q75_q95(specs, 0.6, 1.8)
    h75, h95 = q75_q95(harms, 0.15, 0.55)
    return SeamQuantiles(
        click_q75=c75,
        click_q95=max(c95, c75 + 1e-3),
        level_q75=l75,
        level_q95=max(l95, l75 + 1e-3),
        spec_q75=s75,
        spec_q95=max(s95, s75 + 1e-3),
        harm_q75=h75,
        harm_q95=max(h95, h75 + 1e-3),
    )


def _measure_speed_profile(
    evaluator,
    anchors: np.ndarray,
    mode: str,
    seconds: int = 16,
    sample_rate: int = 48000,
) -> tuple[float, float, list[np.ndarray]]:
    """Run a 16s controlled trajectory (5 frames = 0.2s per step -> 5 steps/sec)."""
    evaluator.reset()
    steps_per_sec = 5
    total_steps = seconds * steps_per_sec
    z0, z1 = anchors[0], anchors[1]
    z_slices, f_slices, chunks = [], [], []
    sec_pcm_buf = []
    prev_pcm = None

    for step in range(total_steps):
        frac = step / max(total_steps - 1, 1)
        if mode == "static":
            alpha = 0.0
        elif mode == "slow":
            alpha = 0.35 * frac
        elif mode == "medium":
            alpha = 1.0 * frac
        elif mode == "fast":
            alpha = 1.0 if (step // 10) % 2 == 1 else 0.0
        else:
            alpha = 0.5 * frac

        z = normalize_vec((1.0 - alpha) * z0 + alpha * z1)
        pcm, _ = evaluator(z, 2.5, 1.0, prev_pcm)
        prev_pcm = pcm
        chunks.append(pcm)
        mono = pcm.mean(axis=1) if pcm.ndim == 2 else pcm
        sec_pcm_buf.append(mono)

        if len(sec_pcm_buf) == steps_per_sec:
            sec_audio = np.concatenate(sec_pcm_buf)
            sec_pcm_buf.clear()
            z_slices.append(z)
            f_slices.append(extract_timbre_features(sec_audio, sample_rate=sample_rate))

    dz = float(
        np.mean([np.linalg.norm(z_slices[i] - z_slices[i - 1]) for i in range(1, len(z_slices))])
    )
    da = float(
        np.median(
            [np.sqrt(np.mean((f_slices[i] - f_slices[i - 1]) ** 2)) for i in range(1, len(f_slices))]
        )
    )
    return dz, da, chunks


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mrt-model", default="mrt3_base", help="MagentaRTJax model size (default: mrt3_base)")
    parser.add_argument("--mrt-python", default=None)
    parser.add_argument("--wav", default=None, help="Optional existing continuous WAV to calibrate seam quantiles")
    parser.add_argument("--seconds", type=int, default=16)
    parser.add_argument("--out", default="data/models/audio_reward_calibration.json")
    args = parser.parse_args()

    qt = SeamQuantiles()
    delta_z = 0.25
    delta_a = 1.20
    profiles: dict[str, dict[str, float]] = {}

    if args.wav and Path(args.wav).is_file():
        sr, wav_pcm = _load_wav(Path(args.wav))
        qt = _calibrate_seam_from_continuous(wav_pcm, sample_rate=sr)
        print(f"Calibrated SeamQuantiles from {args.wav}: {qt}")

    if args.mrt_model:
        ev = _create_mrt_evaluator(args.mrt_model, mrt_python=args.mrt_python, frames=5)
        try:
            anchors = ev.embed_anchors(DEFAULT_STYLE_ANCHORS)
            all_chunks = []
            for mode in ("static", "slow", "medium", "fast"):
                dz, da, chunks = _measure_speed_profile(
                    ev, anchors, mode=mode, seconds=args.seconds
                )
                profiles[mode] = {"d_z": dz, "d_a": da}
                print(f"Profile [{mode:6s}]: d_z={dz:.4f}, d_a={da:.4f}")
                if mode == "medium":
                    all_chunks.extend(chunks)
            if not args.wav and all_chunks:
                qt = _calibrate_seam_from_continuous(np.concatenate(all_chunks, axis=0), 48000)
                print(f"Calibrated SeamQuantiles from medium MRT rollout: {qt}")
            delta_z = max(profiles["medium"]["d_z"], 0.05)
            delta_a = max(profiles["medium"]["d_a"], 0.20)
        finally:
            if hasattr(ev, "close"):
                ev.close()

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "seam_quantiles": qt.__dict__,
        "delta_z": delta_z,
        "delta_a": delta_a,
        "profiles": profiles,
    }
    out_path.write_text(json.dumps(payload, indent=2))
    print(f"Saved calibration to {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

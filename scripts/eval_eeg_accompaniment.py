"""Paired real-MRT3 EEG-modulation and lead-responsiveness evaluation on GPU.

Tests two core questions on the exact same fixed user lead melody
(C4 -> E4 -> G4 -> A4 -> C4, 3.0 s/note = 15.0 s, real violin LocalLeadSampler):

1. Does simulated EEG meaningfully change the AI accompaniment feel while
   keeping the user's fixed lead melody invariant and harmonically supported?
   Conditions:
     - ``calm``        (high alpha / high meditation / low attention)
     - ``neutral``     (balanced baseline)
     - ``focus``       (high beta / high attention / low meditation)
     - ``poor_signal`` (poorSignal=80 -> must match ``neutral`` bit-identically)
     - ``calm_to_focus`` (mid-song dynamic switch at 7.5 s)

2. Why did lead note changes feel subtle in live auditioning?
   Compares ``lead_cfg15_step5`` (legacy default) vs ``lead_cfg24_causal``
   against a ``fixed_c4_guide`` control to measure pitch-following sensitivity.

Run on a6000:
    XLA_PYTHON_CLIENT_PREALLOCATE=false JAX_PLATFORMS=cuda \
      ../magenta-realtime/.venv/bin/python scripts/eval_eeg_accompaniment.py \
      --out runs/eeg_accompaniment_eval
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

from eeg_music.hybrid.eeg_modulation import (  # noqa: E402
    DEFAULT_BASE_PROMPT,
    EEG_PRESETS,
    EegModulationResult,
    compute_accompaniment_acoustic_profile,
    resolve_eeg_modulation,
)
from eeg_music.hybrid.lead_sampler import (  # noqa: E402
    LocalLeadSampler,
    note_name_to_midi,
    write_wav_pcm16,
)
from eeg_music.hybrid.mixer import DualPathMixer, DualPathMixerConfig  # noqa: E402
from eeg_music.hybrid.mrt_accompaniment import (  # noqa: E402
    compute_accompaniment_seam_metrics,
    harmonic_compatibility_report,
    load_audio_reward_config,
)
from eeg_music.server.hybrid_live import (  # noqa: E402
    BLOCK_SAMPLES,
    SAMPLE_RATE,
    MRT3HybridBackend,
)

DEFAULT_NOTES: tuple[str, ...] = ("C4", "E4", "G4", "A4", "C4")
NOTE_DURATION_S = 3.0


def render_fixed_lead(
    notes: tuple[str, ...] = DEFAULT_NOTES,
    note_duration_s: float = NOTE_DURATION_S,
    sample_rate: int = SAMPLE_RATE,
) -> np.ndarray:
    """Render clean stereo violin lead sequence via LocalLeadSampler."""
    sampler = LocalLeadSampler(instrument="violin", sample_rate=sample_rate)
    blocks_per_note = int(round((note_duration_s * sample_rate) / BLOCK_SAMPLES))
    chunks: list[np.ndarray] = []
    for note_name in notes:
        sampler.note_on(note_name_to_midi(note_name))
        for _ in range(blocks_per_note):
            chunks.append(sampler.render_block(BLOCK_SAMPLES))
    return np.ascontiguousarray(np.concatenate(chunks, axis=0), dtype=np.float32)


def run_condition(
    backend: MRT3HybridBackend,
    lead_audio: np.ndarray,
    *,
    name: str,
    schedule: list[tuple[EegModulationResult, int]],
    seed: int = 0,
    audio_cfg_override: float | None = None,
    musiccoca_cfg_override: float | None = None,
    guide_override: np.ndarray | None = None,
) -> dict[str, Any]:
    """Run one paired 15 s rollout with deterministic reset and DualPathMixer."""
    n_blocks = lead_audio.shape[0] // BLOCK_SAMPLES
    assert len(schedule) == n_blocks

    backend._seed = int(seed)
    backend.reset()
    mixer = DualPathMixer(DualPathMixerConfig(sample_rate=SAMPLE_RATE))

    ai_raw_blocks: list[np.ndarray] = []
    ai_eff_blocks: list[np.ndarray] = []
    mix_blocks: list[np.ndarray] = []
    gen_ms: list[float] = []
    regimes: list[str] = []

    guide_source = guide_override if guide_override is not None else lead_audio

    for idx in range(n_blocks):
        mod, step_frames = schedule[idx]
        s0 = idx * BLOCK_SAMPLES
        s1 = s0 + BLOCK_SAMPLES
        lead_blk = lead_audio[s0:s1]
        guide_blk = guide_source[s0:s1]

        header: dict[str, Any] = {
            "chunk_index": idx,
            "source": "user_lead",
            "prompt": mod.effective_prompt,
            "role": mod.role,
            "musiccoca_cfg": (
                musiccoca_cfg_override
                if musiccoca_cfg_override is not None
                else mod.musiccoca_cfg
            ),
            "audio_cfg": (
                audio_cfg_override
                if audio_cfg_override is not None
                else mod.audio_cfg
            ),
            "role_cfg": mod.role_cfg,
            "lead_channels": 2,
            "lead_samples": BLOCK_SAMPLES,
            "step_frames": step_frames,
        }

        ai_blk, meta = backend.process_chunk(header, guide_blk, step_frames)
        gen_ms.append(float(meta["generate_ms"]))
        regimes.append(mod.regime)

        # Apply EEG-modulated gain & ducking without ever touching lead_gain/pitch
        old = mixer.config
        mixer.config = DualPathMixerConfig(
            sample_rate=old.sample_rate,
            lead_gain=old.lead_gain,
            ai_gain=mod.ai_gain,
            duck_db=mod.duck_db,
            duck_attack_ms=old.duck_attack_ms,
            duck_release_ms=old.duck_release_ms,
            ai_fade_ms=old.ai_fade_ms,
            limiter_ceiling=old.limiter_ceiling,
            lead_activity_rms=old.lead_activity_rms,
        )
        mix_blk, ai_eff, _ = mixer.mix_block(lead_blk, ai_blk)
        ai_raw_blocks.append(ai_blk.astype(np.float32))
        ai_eff_blocks.append(ai_eff.astype(np.float32))
        mix_blocks.append(mix_blk.astype(np.float32))

    ai_raw = np.concatenate(ai_raw_blocks, axis=0)
    ai_eff_full = np.concatenate(ai_eff_blocks, axis=0)
    mix_full = np.concatenate(mix_blocks, axis=0)
    return {
        "name": name,
        "ai_raw": ai_raw,
        "ai_eff": ai_eff_full,
        "mix": mix_full,
        "gen_ms": gen_ms,
        "regimes": regimes,
    }


def _save_concat(path: Path, clips: list[np.ndarray], gap_s: float = 1.0) -> None:
    gap = np.zeros((int(round(gap_s * SAMPLE_RATE)), 2), dtype=np.float32)
    parts: list[np.ndarray] = []
    for i, c in enumerate(clips):
        if i > 0:
            parts.append(gap)
        parts.append(c)
    write_wav_pcm16(path, SAMPLE_RATE, np.concatenate(parts, axis=0))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out", type=Path, default=REPO_ROOT / "runs" / "eeg_accompaniment_eval"
    )
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--base-prompt", default=DEFAULT_BASE_PROMPT)
    parser.add_argument("--step-frames", type=int, choices=(1, 5), default=1)
    args = parser.parse_args()

    out_dir = args.out
    out_dir.mkdir(parents=True, exist_ok=True)
    reward_cfg = load_audio_reward_config()

    lead_audio = render_fixed_lead(DEFAULT_NOTES, NOTE_DURATION_S, SAMPLE_RATE)
    fixed_c4_audio = render_fixed_lead(("C4",) * len(DEFAULT_NOTES), NOTE_DURATION_S, SAMPLE_RATE)
    n_blocks = lead_audio.shape[0] // BLOCK_SAMPLES

    backend = MRT3HybridBackend(seed=args.seed)
    backend.reset()
    # Warm up JIT
    for _ in range(3):
        backend.process_chunk({}, np.zeros(BLOCK_SAMPLES, np.float32), args.step_frames)
    if args.step_frames != 5:
        for _ in range(2):
            backend.process_chunk({}, np.zeros(BLOCK_SAMPLES, np.float32), 5)

    mod_calm = resolve_eeg_modulation(EEG_PRESETS["calm"], base_prompt=args.base_prompt)
    mod_neutral = resolve_eeg_modulation(EEG_PRESETS["neutral"], base_prompt=args.base_prompt)
    mod_focus = resolve_eeg_modulation(EEG_PRESETS["focus"], base_prompt=args.base_prompt)
    mod_poor = resolve_eeg_modulation(EEG_PRESETS["poor_signal"], base_prompt=args.base_prompt)

    half = n_blocks // 2
    conditions: list[dict[str, Any]] = [
        {
            "name": "calm",
            "schedule": [(mod_calm, args.step_frames)] * n_blocks,
            "mod_meta": mod_calm.to_dict(),
        },
        {
            "name": "neutral",
            "schedule": [(mod_neutral, args.step_frames)] * n_blocks,
            "mod_meta": mod_neutral.to_dict(),
        },
        {
            "name": "focus",
            "schedule": [(mod_focus, args.step_frames)] * n_blocks,
            "mod_meta": mod_focus.to_dict(),
        },
        {
            "name": "poor_signal",
            "schedule": [(mod_poor, args.step_frames)] * n_blocks,
            "mod_meta": mod_poor.to_dict(),
        },
        {
            "name": "calm_to_focus",
            "schedule": (
                [(mod_calm, args.step_frames)] * half
                + [(mod_focus, args.step_frames)] * (n_blocks - half)
            ),
            "mod_meta": {
                "first_half": mod_calm.to_dict(),
                "second_half": mod_focus.to_dict(),
                "switch_s": round(half * BLOCK_SAMPLES / float(SAMPLE_RATE), 2),
            },
        },
        # Lead responsiveness ablation: legacy audio_cfg=1.5 step_frames=5 vs causal audio_cfg=2.5
        {
            "name": "ablation_legacy_cfg15_step5",
            "schedule": [(mod_neutral, 5)] * n_blocks,
            "audio_cfg_override": 1.5,
            "musiccoca_cfg_override": 3.0,
            "mod_meta": {"note": "Legacy live defaults: audio_cfg=1.5, musiccoca_cfg=3.0, step_frames=5"},
        },
        {
            "name": "ablation_strong_lead_cfg25",
            "schedule": [(mod_neutral, 1)] * n_blocks,
            "audio_cfg_override": 2.5,
            "musiccoca_cfg_override": 2.4,
            "mod_meta": {"note": "Stronger lead following: audio_cfg=2.5, musiccoca_cfg=2.4, causal 5-frame guide"},
        },
        {
            "name": "ablation_fixed_c4_cfg25",
            "schedule": [(mod_neutral, 1)] * n_blocks,
            "audio_cfg_override": 2.5,
            "musiccoca_cfg_override": 2.4,
            "guide_override": fixed_c4_audio,
            "mod_meta": {"note": "Control: fixed C4 guide with audio_cfg=2.5, musiccoca_cfg=2.4"},
        },
    ]

    results: dict[str, dict[str, Any]] = {}
    metrics_by_cond: dict[str, dict[str, Any]] = {}

    for spec in conditions:
        t0 = time.perf_counter()
        res = run_condition(
            backend,
            lead_audio,
            name=spec["name"],
            schedule=spec["schedule"],
            seed=args.seed,
            audio_cfg_override=spec.get("audio_cfg_override"),
            musiccoca_cfg_override=spec.get("musiccoca_cfg_override"),
            guide_override=spec.get("guide_override"),
        )
        elapsed_s = time.perf_counter() - t0
        results[spec["name"]] = res

        cdir = out_dir / spec["name"]
        cdir.mkdir(parents=True, exist_ok=True)
        write_wav_pcm16(cdir / "user_lead.wav", SAMPLE_RATE, lead_audio)
        write_wav_pcm16(cdir / "ai_raw.wav", SAMPLE_RATE, res["ai_raw"])
        write_wav_pcm16(cdir / "ai_only.wav", SAMPLE_RATE, res["ai_eff"])
        write_wav_pcm16(cdir / "mix.wav", SAMPLE_RATE, res["mix"])

        acoustic_raw = compute_accompaniment_acoustic_profile(
            res["ai_raw"], lead_audio, sample_rate=SAMPLE_RATE
        )
        acoustic_eff = compute_accompaniment_acoustic_profile(
            res["ai_eff"], lead_audio, sample_rate=SAMPLE_RATE
        )
        harm = harmonic_compatibility_report(
            res["ai_eff"],
            segment_notes=DEFAULT_NOTES,
            segment_duration_s=NOTE_DURATION_S,
            sr=SAMPLE_RATE,
        )
        seams = compute_accompaniment_seam_metrics(
            res["ai_eff"], sr=SAMPLE_RATE, block_samples=BLOCK_SAMPLES, cfg=reward_cfg
        )

        entry: dict[str, Any] = {
            "condition": spec["name"],
            "elapsed_s": round(elapsed_s, 2),
            "generate_ms_mean": round(float(np.mean(res["gen_ms"])), 2),
            "generate_ms_p95": round(float(np.percentile(res["gen_ms"][1:], 95)), 2),
            "modulation": spec["mod_meta"],
            "acoustic_ai_raw": acoustic_raw,
            "acoustic_ai_effective": acoustic_eff,
            "harmonic_summary": harm["summary"],
            "harmonic_segments": harm["segments"],
            "seam_metrics": seams,
        }

        if spec["name"] == "calm_to_focus":
            split = half * BLOCK_SAMPLES
            h1 = compute_accompaniment_acoustic_profile(
                res["ai_eff"][:split], lead_audio[:split], sample_rate=SAMPLE_RATE
            )
            h2 = compute_accompaniment_acoustic_profile(
                res["ai_eff"][split:], lead_audio[split:], sample_rate=SAMPLE_RATE
            )
            entry["dynamic_split"] = {
                "first_half_calm": h1,
                "second_half_focus": h2,
                "delta_focus_minus_calm": {
                    "rms_db": round(h2["rms_db"] - h1["rms_db"], 2),
                    "onset_hz": round(h2["onset_hz"] - h1["onset_hz"], 3),
                    "spectral_centroid_hz": round(
                        h2["spectral_centroid_hz"] - h1["spectral_centroid_hz"], 1
                    ),
                    "spectral_flux_mean": round(
                        h2["spectral_flux_mean"] - h1["spectral_flux_mean"], 5
                    ),
                    "ai_to_lead_rms_ratio": round(
                        h2["ai_to_lead_rms_ratio"] - h1["ai_to_lead_rms_ratio"], 4
                    ),
                },
            }

        (cdir / "metrics.json").write_text(
            json.dumps(entry, indent=2, ensure_ascii=False) + "\n"
        )
        metrics_by_cond[spec["name"]] = entry
        print(
            f"[{spec['name']:26s}] gen_mean={entry['generate_ms_mean']:6.2f}ms "
            f"rms={acoustic_eff['rms_db']:6.2f}dB onset={acoustic_eff['onset_hz']:5.2f}Hz "
            f"cent={acoustic_eff['spectral_centroid_hz']:6.1f}Hz "
            f"triad={harm['summary']['mean_target_triad_energy_frac']:.3f}",
            flush=True,
        )

    # Save concatenated A/B/C listening files: Calm | Neutral | Focus
    _save_concat(
        out_dir / "comparison_calm_neutral_focus_ai.wav",
        [results["calm"]["ai_eff"], results["neutral"]["ai_eff"], results["focus"]["ai_eff"]],
    )
    _save_concat(
        out_dir / "comparison_calm_neutral_focus_mix.wav",
        [results["calm"]["mix"], results["neutral"]["mix"], results["focus"]["mix"]],
    )

    # Compute key verification assertions & pairwise contrasts
    calm_eff = metrics_by_cond["calm"]["acoustic_ai_effective"]
    neut_eff = metrics_by_cond["neutral"]["acoustic_ai_effective"]
    foc_eff = metrics_by_cond["focus"]["acoustic_ai_effective"]
    calm_raw = metrics_by_cond["calm"]["acoustic_ai_raw"]
    foc_raw = metrics_by_cond["focus"]["acoustic_ai_raw"]

    poor_exact_ai = bool(
        np.array_equal(results["poor_signal"]["ai_eff"], results["neutral"]["ai_eff"])
    )
    poor_exact_mix = bool(
        np.array_equal(results["poor_signal"]["mix"], results["neutral"]["mix"])
    )

    def _corr(a: np.ndarray, b: np.ndarray) -> float:
        x = a.mean(axis=1).astype(np.float64)
        y = b.mean(axis=1).astype(np.float64)
        nx = float(np.linalg.norm(x))
        ny = float(np.linalg.norm(y))
        return round(float(np.dot(x, y) / max(nx * ny, 1e-12)), 4)

    summary = {
        "seed": args.seed,
        "notes": list(DEFAULT_NOTES),
        "note_duration_s": NOTE_DURATION_S,
        "base_prompt": args.base_prompt,
        "step_frames": args.step_frames,
        "eeg_contrast_focus_minus_calm": {
            "effective_rms_db": round(foc_eff["rms_db"] - calm_eff["rms_db"], 2),
            "raw_rms_db": round(foc_raw["rms_db"] - calm_raw["rms_db"], 2),
            "onset_hz": round(foc_eff["onset_hz"] - calm_eff["onset_hz"], 3),
            "spectral_flux_mean": round(
                foc_eff["spectral_flux_mean"] - calm_eff["spectral_flux_mean"], 5
            ),
            "spectral_centroid_hz": round(
                foc_eff["spectral_centroid_hz"] - calm_eff["spectral_centroid_hz"], 1
            ),
            "low_band_frac": round(
                foc_eff["low_band_frac"] - calm_eff["low_band_frac"], 4
            ),
            "high_band_frac": round(
                foc_eff["high_band_frac"] - calm_eff["high_band_frac"], 4
            ),
            "ai_to_lead_rms_ratio": round(
                foc_eff["ai_to_lead_rms_ratio"] - calm_eff["ai_to_lead_rms_ratio"], 4
            ),
            "waveform_corr_calm_vs_focus": _corr(
                results["calm"]["ai_eff"], results["focus"]["ai_eff"]
            ),
            "waveform_corr_calm_vs_neutral": _corr(
                results["calm"]["ai_eff"], results["neutral"]["ai_eff"]
            ),
        },
        "poor_signal_gate_verified": {
            "ai_bit_identical_to_neutral": poor_exact_ai,
            "mix_bit_identical_to_neutral": poor_exact_mix,
        },
        "lead_responsiveness_ablation": {
            "legacy_cfg15_step5": metrics_by_cond["ablation_legacy_cfg15_step5"][
                "harmonic_summary"
            ],
            "strong_lead_cfg25": metrics_by_cond["ablation_strong_lead_cfg25"][
                "harmonic_summary"
            ],
            "fixed_c4_cfg25": metrics_by_cond["ablation_fixed_c4_cfg25"][
                "harmonic_summary"
            ],
            "delta_triad_strong_minus_fixed_c4": round(
                metrics_by_cond["ablation_strong_lead_cfg25"]["harmonic_summary"][
                    "mean_target_triad_energy_frac"
                ]
                - metrics_by_cond["ablation_fixed_c4_cfg25"]["harmonic_summary"][
                    "mean_target_triad_energy_frac"
                ],
                4,
            ),
            "delta_note_strong_minus_legacy": round(
                metrics_by_cond["ablation_strong_lead_cfg25"]["harmonic_summary"][
                    "mean_target_note_energy_frac"
                ]
                - metrics_by_cond["ablation_legacy_cfg15_step5"]["harmonic_summary"][
                    "mean_target_note_energy_frac"
                ],
                4,
            ),
        },
        "dynamic_calm_to_focus": metrics_by_cond["calm_to_focus"]["dynamic_split"],
        "conditions": {
            k: {
                "generate_ms_mean": v["generate_ms_mean"],
                "generate_ms_p95": v["generate_ms_p95"],
                "acoustic_ai_raw": v["acoustic_ai_raw"],
                "acoustic_ai_effective": v["acoustic_ai_effective"],
                "harmonic_summary": v["harmonic_summary"],
            }
            for k, v in metrics_by_cond.items()
        },
    }
    (out_dir / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n"
    )
    print(f"\n[done] Summary written to {out_dir / 'summary.json'}", flush=True)


if __name__ == "__main__":
    main()

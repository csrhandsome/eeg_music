"""Stage 2A paired MRT3 accompaniment verification script.

Evaluates the exact goal.md progression (C4 -> E4 -> G4 -> A4 -> C4, 3.0s each)
across paired controls: ``lead_guided``, ``no_guide``, and ``fixed_guide`` (C4).

Run on GPU (a6000) via:
    scripts/run_hybrid_stage2.sh
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from eeg_music.hybrid.lead_sampler import LocalLeadSampler  # noqa: E402
from eeg_music.hybrid.mrt_accompaniment import (  # noqa: E402
    ACCOMPANIMENT_MODES,
    AccompanimentConfig,
    AccompanimentResult,
    build_mode_metrics,
    compute_response_lags,
    load_audio_reward_config,
    render_accompaniment_sequence,
    write_mode_artifacts,
)

DEFAULT_NOTES: tuple[str, ...] = ("C4", "E4", "G4", "A4", "C4")
DEFAULT_NOTE_DURATION_S = 3.0
DEFAULT_PROMPTS: tuple[str, ...] = (
    "warm ambient piano and soft strings",
    "gentle acoustic chamber ensemble",
)
SAMPLE_RATE = 48000


def render_lead_progression(
    notes: tuple[str, ...] | list[str] = DEFAULT_NOTES,
    note_duration_s: float = DEFAULT_NOTE_DURATION_S,
    sample_rate: int = SAMPLE_RATE,
    instrument: str = "violin",
    block_samples: int = 960,
    sampler: LocalLeadSampler | None = None,
) -> np.ndarray:
    """Render clean user lead progression through Stage 1 ``LocalLeadSampler``."""
    lead_sampler = (
        sampler
        if sampler is not None
        else LocalLeadSampler(
            instrument=instrument, sample_rate=sample_rate, match_target_pitch=True
        )
    )
    lead_sampler.reset()
    seg_samples = int(round(note_duration_s * sample_rate))
    chunks: list[np.ndarray] = []
    for note in notes:
        lead_sampler.note_on(note)
        done = 0
        while done < seg_samples:
            take = min(block_samples, seg_samples - done)
            chunks.append(lead_sampler.render_block(take))
            done += take
    return np.ascontiguousarray(np.concatenate(chunks, axis=0), dtype=np.float32)


def run_paired_matrix(
    out_dir: Path,
    prompts: list[str],
    seeds: list[int],
    live: Any,
    encoder: Any,
    *,
    role: str = "bass+drums+other",
    audio_cfg: float = 1.5,
    musiccoca_cfg: float = 3.0,
    role_cfg: float = 1.0,
    notes: tuple[str, ...] = DEFAULT_NOTES,
    note_duration_s: float = DEFAULT_NOTE_DURATION_S,
    lead_audio: np.ndarray | None = None,
    fixed_lead_audio: np.ndarray | None = None,
    init_state_fn: Any = None,
    calibration_path: Path | None = Path("data/models/audio_reward_calibration.json"),
) -> dict[str, Any]:
    """Run paired (lead_guided, no_guide, fixed_guide) matrix and save artifacts."""
    out_dir.mkdir(parents=True, exist_ok=True)
    reward_cfg = load_audio_reward_config(calibration_path)

    if lead_audio is None or fixed_lead_audio is None:
        sampler = LocalLeadSampler(
            instrument="violin", sample_rate=SAMPLE_RATE, match_target_pitch=True
        )
        if lead_audio is None:
            lead_audio = render_lead_progression(
                notes=notes, note_duration_s=note_duration_s, sampler=sampler
            )
        if fixed_lead_audio is None:
            fixed_lead_audio = render_lead_progression(
                notes=("C4",) * len(notes), note_duration_s=note_duration_s, sampler=sampler
            )

    transition_times = tuple(
        round(i * note_duration_s, 3) for i in range(1, len(notes))
    )
    pair_summaries: list[dict[str, Any]] = []

    for p_idx, prompt in enumerate(prompts):
        for seed in seeds:
            pair_dir = out_dir / f"p{p_idx}_s{seed}"
            pair_dir.mkdir(parents=True, exist_ok=True)
            cfg = AccompanimentConfig(
                prompt=prompt,
                seed=int(seed),
                role=role,
                musiccoca_cfg=float(musiccoca_cfg),
                audio_cfg=float(audio_cfg),
                role_cfg=float(role_cfg),
                sample_rate=SAMPLE_RATE,
            )

            results: dict[str, AccompanimentResult] = {}
            mode_metrics: dict[str, dict[str, Any]] = {}

            for mode in ACCOMPANIMENT_MODES:
                print(
                    f"[stage2] p{p_idx}_s{seed} mode={mode} prompt={prompt!r} seed={seed}",
                    flush=True,
                )
                res = render_accompaniment_sequence(
                    lead_audio=lead_audio,
                    mode=mode,
                    config=cfg,
                    live=live,
                    encoder=encoder if mode in ("lead_guided", "fixed_guide") else None,
                    fixed_lead_audio=fixed_lead_audio if mode == "fixed_guide" else None,
                    init_state_fn=init_state_fn,
                )
                m = build_mode_metrics(
                    res,
                    segment_notes=notes,
                    segment_duration_s=note_duration_s,
                    reward_cfg=reward_cfg,
                )
                write_mode_artifacts(pair_dir / mode, res, m)
                results[mode] = res
                mode_metrics[mode] = m

                hs = m["harmonic_compatibility"]["summary"]
                print(
                    f"  done: note_frac={hs['mean_target_note_energy_frac']:.3f} "
                    f"triad_frac={hs['mean_target_triad_energy_frac']:.3f} "
                    f"pent_frac={hs['mean_pentatonic_energy_frac']:.3f} "
                    f"diat_frac={hs['mean_diatonic_energy_frac']:.3f} "
                    f"block_p95={m['block_ms_p95']}ms "
                    f"ai_rms={m['ai_rms']:.4f}",
                    flush=True,
                )

            lag_vs_fixed = compute_response_lags(
                results["lead_guided"],
                results["fixed_guide"],
                transition_times_s=transition_times,
            )
            lag_vs_noguide = compute_response_lags(
                results["lead_guided"],
                results["no_guide"],
                transition_times_s=transition_times,
            )

            pair_report = {
                "prompt_index": p_idx,
                "prompt": prompt,
                "seed": int(seed),
                "role": role,
                "cfg": {
                    "musiccoca": musiccoca_cfg,
                    "audio": audio_cfg,
                    "role": role_cfg,
                },
                "notes": list(notes),
                "note_duration_s": note_duration_s,
                "modes": {
                    mode: {
                        "harmonic_summary": mode_metrics[mode]["harmonic_compatibility"]["summary"],
                        "seam_metrics": mode_metrics[mode]["seam_metrics"],
                        "block_ms_p95": mode_metrics[mode]["block_ms_p95"],
                        "ai_rms": mode_metrics[mode]["ai_rms"],
                        "mix_peak": mode_metrics[mode]["mix_peak"],
                        "guide_token_masked_frac": mode_metrics[mode]["guide_token_masked_frac"],
                    }
                    for mode in ACCOMPANIMENT_MODES
                },
                "lead_vs_fixed_guide": lag_vs_fixed,
                "lead_vs_no_guide": lag_vs_noguide,
                "delta_target_triad_lead_minus_fixed": round(
                    mode_metrics["lead_guided"]["harmonic_compatibility"]["summary"][
                        "mean_target_triad_energy_frac"
                    ]
                    - mode_metrics["fixed_guide"]["harmonic_compatibility"]["summary"][
                        "mean_target_triad_energy_frac"
                    ],
                    4,
                ),
                "delta_target_triad_lead_minus_noguide": round(
                    mode_metrics["lead_guided"]["harmonic_compatibility"]["summary"][
                        "mean_target_triad_energy_frac"
                    ]
                    - mode_metrics["no_guide"]["harmonic_compatibility"]["summary"][
                        "mean_target_triad_energy_frac"
                    ],
                    4,
                ),
            }
            (pair_dir / "pair_metrics.json").write_text(
                json.dumps(pair_report, indent=2, ensure_ascii=False) + "\n"
            )
            pair_summaries.append(pair_report)

    def _agg(mode: str, metric_key: str) -> float:
        vals = [p["modes"][mode]["harmonic_summary"][metric_key] for p in pair_summaries]
        return round(float(np.mean(vals)), 4) if vals else 0.0

    summary = {
        "notes": list(notes),
        "note_duration_s": note_duration_s,
        "prompts": prompts,
        "seeds": seeds,
        "role": role,
        "cfg": {
            "musiccoca": musiccoca_cfg,
            "audio": audio_cfg,
            "role": role_cfg,
        },
        "num_pairs": len(pair_summaries),
        "mode_means": {
            mode: {
                "mean_target_note_energy_frac": _agg(mode, "mean_target_note_energy_frac"),
                "mean_target_triad_energy_frac": _agg(mode, "mean_target_triad_energy_frac"),
                "mean_pentatonic_energy_frac": _agg(mode, "mean_pentatonic_energy_frac"),
                "mean_diatonic_energy_frac": _agg(mode, "mean_diatonic_energy_frac"),
                "mean_note_cosine_sim": _agg(mode, "mean_note_cosine_sim"),
                "mean_triad_cosine_sim": _agg(mode, "mean_triad_cosine_sim"),
            }
            for mode in ACCOMPANIMENT_MODES
        },
        "pairs": pair_summaries,
    }
    (out_dir / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n"
    )
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prompts", nargs="+", default=list(DEFAULT_PROMPTS))
    parser.add_argument("--seeds", nargs="+", type=int, default=[0, 1])
    parser.add_argument("--role", default="bass+drums+other")
    parser.add_argument("--audio-cfg", type=float, default=1.5)
    parser.add_argument("--musiccoca-cfg", type=float, default=3.0)
    parser.add_argument("--role-cfg", type=float, default=1.0)
    parser.add_argument("--out", type=Path, default=Path("runs/hybrid_stage2"))
    args = parser.parse_args()

    # Lazy import GPU/JAX stack so unit tests and offline analysis never need JAX/GPU
    from eeg_music.rl.mrt_replay import GuideEncoder
    from eeg_music.server import mrt_live as live

    print("[stage2] Initializing MRT3 model and SpectroStream GuideEncoder...", flush=True)
    live.initialize_model()
    if not live.MODEL_SIZE.startswith("mrt3"):
        raise RuntimeError(f"Expected MRT3 model, got {live.MODEL_SIZE!r}")
    encoder = GuideEncoder(live)

    summary = run_paired_matrix(
        out_dir=args.out,
        prompts=list(args.prompts),
        seeds=list(args.seeds),
        live=live,
        encoder=encoder,
        role=args.role,
        audio_cfg=args.audio_cfg,
        musiccoca_cfg=args.musiccoca_cfg,
        role_cfg=args.role_cfg,
    )
    print(f"[stage2] Complete -> {args.out / 'summary.json'}", flush=True)
    for mode, stats in summary["mode_means"].items():
        print(
            f"  {mode:12s}: note={stats['mean_target_note_energy_frac']:.3f} "
            f"triad={stats['mean_target_triad_energy_frac']:.3f} "
            f"pent={stats['mean_pentatonic_energy_frac']:.3f} "
            f"diat={stats['mean_diatonic_energy_frac']:.3f}",
            flush=True,
        )


if __name__ == "__main__":
    main()

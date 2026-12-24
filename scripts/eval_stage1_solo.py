"""Scripted Stage 1 solo acceptance evaluation for the hybrid air instrument.

Run with:
    .venv/bin/python scripts/eval_stage1_solo.py
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from typing import Any

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from eeg_music.hybrid.height_controller import (  # noqa: E402
    HeightZoneConfig,
    HeightZoneController,
    NoteEvent,
)
from eeg_music.hybrid.lead_sampler import (  # noqa: E402
    LocalLeadSampler,
    estimate_f0_hz,
    measure_harmonic_balance,
    write_wav_pcm16,
)

OUT_DIR = REPO_ROOT / "runs" / "hybrid_stage1"
SAMPLE_RATE = 48000
FRAME_HZ = 50.0  # 20 ms sensor frame cadence
BLOCK_SAMPLES = int(round(SAMPLE_RATE / FRAME_HZ))  # 960 samples


def _zone_center(cfg: HeightZoneConfig, note: str) -> float:
    width = (cfg.max_cm - cfg.min_cm) / len(cfg.notes)
    for idx, (name, _, _) in enumerate(cfg.notes):
        if name == note:
            return cfg.min_cm + (idx + 0.5) * width
    raise KeyError(note)


def _build_trajectory(
    cfg: HeightZoneConfig,
) -> tuple[list[tuple[float, float | None, str]], dict[str, tuple[float, float]]]:
    """Build deterministic acceptance trajectory at 50 Hz."""
    frames: list[tuple[float, float | None, str]] = []
    segments: dict[str, tuple[float, float]] = {}
    t = 0.0
    dt = 1.0 / FRAME_HZ

    def push(duration_s: float, label: str, fn: Any) -> None:
        nonlocal t
        t0 = t
        n = int(round(duration_s * FRAME_HZ))
        for i in range(n):
            frames.append((t, fn(i, i * dt), label))
            t += dt
        segments[label] = (t0, t)

    # 1. Brief silence before entering
    push(0.20, "pre_silence", lambda i, s: 60.0)

    # 2. Hover sustain on G4 (3.0 s)
    g4 = _zone_center(cfg, "G4")
    push(3.00, "hover_g4", lambda i, s: g4)

    # 3. Cross-zone transitions covering all 5 pentatonic notes + return to C4
    for note in ("C4", "D4", "E4", "G4", "A4", "C4"):
        c = _zone_center(cfg, note)
        push(1.50, f"zone_{note}", lambda i, s, val=c: val)

    # 4. Boundary jitter +/-1.5 cm around each of the 4 internal zone boundaries
    width = (cfg.max_cm - cfg.min_cm) / len(cfg.notes)
    boundaries = [cfg.min_cm + k * width for k in range(1, len(cfg.notes))]
    for b_idx, b_cm in enumerate(boundaries):
        # Stabilize inside lower zone first so starting zone is unambiguous
        stab = b_cm - 0.5 * width
        push(0.30, f"jitter_setup_{b_idx}", lambda i, s, val=stab: val)
        # Alternating +/-1.5 cm jitter around boundary (realistic rapid hand tremor)
        push(
            1.20,
            f"jitter_boundary_{b_idx}",
            lambda i, s, b=b_cm: b + (1.5 if (i % 2 == 0) else -1.5),
        )

    # 5. Brief 80 ms invalid dropout while holding G4 (must hold sustain!)
    push(0.80, "pre_dropout_g4", lambda i, s: g4)
    push(0.08, "brief_dropout_80ms", lambda i, s: None)
    push(0.80, "post_dropout_g4", lambda i, s: g4)

    # 6. True exit (400 ms outside range) + re-entry to E4
    e4 = _zone_center(cfg, "E4")
    push(0.40, "exit_400ms", lambda i, s: 58.0)
    push(1.00, "reentry_e4", lambda i, s: e4)

    # 7. Final release tail
    push(0.40, "final_exit", lambda i, s: 58.0)

    return frames, segments


def run_evaluation(out_dir: Path = OUT_DIR) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    cfg = HeightZoneConfig()
    controller = HeightZoneController(cfg)
    sampler = LocalLeadSampler(instrument="violin", sample_rate=SAMPLE_RATE)

    frames, segments = _build_trajectory(cfg)
    audio_blocks: list[np.ndarray] = []
    events: list[tuple[NoteEvent, str]] = []
    block_rms: list[float] = []
    block_labels: list[str] = []

    for timestamp_s, distance_cm, label in frames:
        ev = controller.update(distance_cm, timestamp_s)
        if ev.kind == "note_on" and ev.midi is not None:
            sampler.note_on(ev.midi)
            events.append((ev, label))
        elif ev.kind == "note_change" and ev.midi is not None:
            sampler.note_on(ev.midi)
            events.append((ev, label))
        elif ev.kind == "note_off":
            sampler.note_off()
            events.append((ev, label))

        blk = sampler.render_block(BLOCK_SAMPLES)
        audio_blocks.append(blk)
        block_rms.append(float(np.sqrt(np.mean(blk.astype(np.float64) ** 2))))
        block_labels.append(label)

    audio = np.concatenate(audio_blocks, axis=0)
    mono = audio.mean(axis=1).astype(np.float64)
    has_nan_or_inf = not bool(np.all(np.isfinite(audio)))

    # Helper to slice audio by segment label
    def seg_slice(label: str) -> np.ndarray:
        t0, t1 = segments[label]
        i0 = max(0, int(round(t0 * SAMPLE_RATE)))
        i1 = min(mono.shape[0], int(round(t1 * SAMPLE_RATE)))
        return mono[i0:i1]

    # 1. Hover sustain checks
    hover_events = [ev for ev, lbl in events if lbl == "hover_g4"]
    hover_retriggers = sum(1 for ev in hover_events if ev.kind in ("note_on", "note_change")) - 1
    hover_audio = seg_slice("hover_g4")
    hover_steady = hover_audio[int(0.4 * SAMPLE_RATE) :]
    hover_steady_rms = float(np.sqrt(np.mean(hover_steady * hover_steady)))

    # Attack latency: time from first note_on frame to audio reaching 10% and 50% of steady RMS
    hover_t0 = segments["hover_g4"][0]
    win = max(16, int(round(0.005 * SAMPLE_RATE)))
    sq = hover_audio * hover_audio
    csum = np.concatenate([[0.0], np.cumsum(sq)])
    env = np.sqrt((csum[win:] - csum[:-win]) / win)
    first_note_on = next(ev for ev, lbl in events if lbl == "hover_g4" and ev.kind == "note_on")
    onset_offset_s = first_note_on.timestamp_s - hover_t0
    idx_10 = np.flatnonzero(env >= 0.10 * hover_steady_rms)
    idx_50 = np.flatnonzero(env >= 0.50 * hover_steady_rms)
    attack_10_ms = (
        1000.0 * (float(idx_10[0]) / SAMPLE_RATE - onset_offset_s) if idx_10.size else float("nan")
    )
    attack_50_ms = (
        1000.0 * (float(idx_50[0]) / SAMPLE_RATE - onset_offset_s) if idx_50.size else float("nan")
    )

    # 2. Boundary jitter false triggers (target: 0)
    jitter_events = [
        ev
        for ev, lbl in events
        if lbl.startswith("jitter_boundary_") and ev.kind != "none"
    ]
    false_triggers_under_jitter = len(jitter_events)

    # 3. Brief 80 ms dropout checks (target: 0 dropouts)
    dropout_events = [ev for ev, lbl in events if lbl == "brief_dropout_80ms"]
    sustain_dropouts_during_brief = sum(1 for ev in dropout_events if ev.kind == "note_off")
    pre_drop_rms = float(np.sqrt(np.mean(seg_slice("pre_dropout_g4")[int(0.3 * SAMPLE_RATE) :] ** 2)))
    during_drop_rms = [r for r, lbl in zip(block_rms, block_labels) if lbl == "brief_dropout_80ms"]
    min_drop_rms_ratio = min(during_drop_rms) / (pre_drop_rms + 1e-12) if during_drop_rms else 0.0

    # 4. Exit and re-entry latency
    exit_t0 = segments["exit_400ms"][0]
    exit_note_offs = [ev for ev, lbl in events if lbl == "exit_400ms" and ev.kind == "note_off"]
    exit_latency_ms = (
        1000.0 * (exit_note_offs[0].timestamp_s - exit_t0) if exit_note_offs else float("nan")
    )
    exit_tail_rms = float(np.sqrt(np.mean(seg_slice("exit_400ms")[-int(0.10 * SAMPLE_RATE) :] ** 2)))

    reentry_t0 = segments["reentry_e4"][0]
    reentry_ons = [ev for ev, lbl in events if lbl == "reentry_e4" and ev.kind == "note_on"]
    reentry_latency_ms = (
        1000.0 * (reentry_ons[0].timestamp_s - reentry_t0) if reentry_ons else float("nan")
    )

    # 5. Click / discontinuity analysis across full acceptance render
    diffs = np.abs(np.diff(mono))
    max_sample_step = float(np.max(diffs))
    max_step_time_s = float(np.argmax(diffs)) / SAMPLE_RATE
    steady_diffs = np.abs(np.diff(hover_steady))
    p99_steady_diff = float(np.percentile(steady_diffs, 99)) + 1e-12
    med_steady_diff = float(np.median(steady_diffs)) + 1e-12
    max_click_to_p99_ratio = max_sample_step / p99_steady_diff
    max_click_to_median_ratio = max_sample_step / med_steady_diff

    # 6. Pitch accuracy (cents) & harmonic balance for C4/D4/E4/G4/A4 measured from rendered audio
    #    using wide octave-safe range (never clamped to target_hz!).
    pitch_accuracy: dict[str, dict[str, float]] = {}
    for note, _, target_hz in cfg.notes:
        seg = seg_slice(f"zone_{note}")
        stable = seg[int(0.25 * SAMPLE_RATE) : int(1.35 * SAMPLE_RATE)]
        f0 = estimate_f0_hz(
            stable,
            SAMPLE_RATE,
            fmin=80.0,
            fmax=4000.0,
        )
        harm = measure_harmonic_balance(stable, SAMPLE_RATE, target_hz, max_harmonics=8)
        cents = 1200.0 * math.log2(f0 / target_hz) if f0 > 0 else float("nan")
        pitch_accuracy[note] = {
            "target_hz": target_hz,
            "measured_hz": round(f0, 3),
            "cents_error": round(cents, 2) if math.isfinite(cents) else float("nan"),
            "h1_vs_h2_db": harm["h1_vs_h2_db"],
            "odd_vs_even_db": harm["odd_vs_even_db"],
        }

    # Loop seam step ratios for each pentatonic sample
    seam_ratios: dict[str, float] = {}
    for note, midi, _ in cfg.notes:
        s = sampler.samples[midi]
        sm = s.buffer.mean(axis=1).astype(np.float64)
        body_diffs = np.abs(np.diff(sm[s.loop_start : s.loop_end]))
        seam_step = float(abs(sm[s.loop_start] - sm[s.loop_end - 1]))
        seam_ratios[note] = round(seam_step / (float(np.percentile(body_diffs, 99)) + 1e-12), 3)

    wav_path = write_wav_pcm16(out_dir / "solo_acceptance.wav", SAMPLE_RATE, audio)

    report = {
        "sample_rate": SAMPLE_RATE,
        "sensor_rate_hz": FRAME_HZ,
        "duration_s": round(audio.shape[0] / float(SAMPLE_RATE), 3),
        "wav_path": str(wav_path),
        "has_nan_or_inf": has_nan_or_inf,
        "event_count": len(events),
        "hover_retriggers": int(hover_retriggers),
        "attack_latency_ms": {
            "controller_trigger_ms": 0.0,
            "audio_10pct_rms_ms": round(attack_10_ms, 2),
            "audio_50pct_rms_ms": round(attack_50_ms, 2),
        },
        "false_triggers_under_jitter": int(false_triggers_under_jitter),
        "sustain_dropouts_during_brief_dropout": int(sustain_dropouts_during_brief),
        "brief_dropout_min_rms_ratio": round(min_drop_rms_ratio, 3),
        "exit_note_off_latency_ms": round(exit_latency_ms, 2),
        "exit_tail_rms": round(exit_tail_rms, 6),
        "reentry_note_on_latency_ms": round(reentry_latency_ms, 2),
        "click_metrics": {
            "max_sample_step": round(max_sample_step, 5),
            "max_step_time_s": round(max_step_time_s, 4),
            "steady_p99_step": round(p99_steady_diff, 5),
            "max_click_to_p99_ratio": round(max_click_to_p99_ratio, 3),
            "max_click_to_median_ratio": round(max_click_to_median_ratio, 3),
            "loop_seam_to_p99_ratio_by_note": seam_ratios,
        },
        "pitch_accuracy": pitch_accuracy,
        "max_abs_cents_error": round(
            max(abs(v["cents_error"]) for v in pitch_accuracy.values()), 2
        ),
        "events": [
            {
                "t": round(ev.timestamp_s, 4),
                "kind": ev.kind,
                "note": ev.note,
                "midi": ev.midi,
                "zone": ev.zone_index,
                "distance_cm": ev.distance_cm,
                "segment": lbl,
            }
            for ev, lbl in events
        ],
    }

    report_path = out_dir / "solo_report.json"
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    return report


def main() -> None:
    report = run_evaluation()
    print(f"Solo acceptance report -> {OUT_DIR / 'solo_report.json'}")
    print(f"Solo acceptance WAV    -> {report['wav_path']}")
    print(
        f"  hover_retriggers={report['hover_retriggers']} "
        f"jitter_false_triggers={report['false_triggers_under_jitter']} "
        f"brief_dropouts={report['sustain_dropouts_during_brief_dropout']} "
        f"(min_rms_ratio={report['brief_dropout_min_rms_ratio']})"
    )
    print(
        f"  attack_10%={report['attack_latency_ms']['audio_10pct_rms_ms']}ms "
        f"attack_50%={report['attack_latency_ms']['audio_50pct_rms_ms']}ms "
        f"exit_off={report['exit_note_off_latency_ms']}ms "
        f"reentry_on={report['reentry_note_on_latency_ms']}ms"
    )
    print(
        f"  max_step={report['click_metrics']['max_sample_step']} "
        f"(max/p99={report['click_metrics']['max_click_to_p99_ratio']}) "
        f"max|cents|={report['max_abs_cents_error']}"
    )
    for note, info in report["pitch_accuracy"].items():
        print(
            f"  pitch {note}: {info['measured_hz']:.2f} Hz "
            f"(target {info['target_hz']:.2f}, {info['cents_error']:+.2f} cents, "
            f"h1-h2={info['h1_vs_h2_db']:+.1f}dB, odd-even={info['odd_vs_even_db']:+.1f}dB)"
        )


if __name__ == "__main__":
    main()

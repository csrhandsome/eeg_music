"""Audit instrument WAV samples and render Stage 1 violin audition clips.

Run with:
    .venv/bin/python -m eeg_music.hybrid.sample_audit
"""

from __future__ import annotations

import json
import math
import warnings
from pathlib import Path
from typing import Any

import numpy as np
from scipy.io import wavfile

from .lead_sampler import (
    DEFAULT_DATA_DIR,
    LocalLeadSampler,
    estimate_f0_hz,
    find_onset_and_sustain,
    freq_to_midi,
    load_wav_float32,
    measure_harmonic_balance,
    midi_to_note_name,
    resample_audio,
    write_wav_pcm16,
)

DEFAULT_AUDIT_DIR = Path(__file__).resolve().parents[2] / "runs" / "hybrid_stage1" / "audit"


def _inspect_raw_wav_info(path: Path) -> dict[str, Any]:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", wavfile.WavFileWarning)
        sr, data = wavfile.read(str(path))
    channels = 1 if data.ndim == 1 else int(data.shape[1])
    return {
        "orig_sample_rate": int(sr),
        "channels": channels,
        "dtype": str(data.dtype),
        "frames": int(data.shape[0]),
        "duration_s": round(data.shape[0] / float(sr), 4),
    }


def measure_loop_seam_metrics(sample: Any) -> dict[str, float]:
    """Measure sample discontinuity and RMS variation across the baked loop seam."""
    buf = sample.buffer
    ls = sample.loop_start
    le = sample.loop_end
    mono = buf.mean(axis=1).astype(np.float64)

    loop_body = mono[ls:le]
    diffs = np.abs(np.diff(loop_body))
    med_diff = float(np.median(diffs)) + 1e-12
    p99_diff = float(np.percentile(diffs, 99)) + 1e-12
    seam_step = float(abs(mono[ls] - mono[le - 1]))
    seam_step_ratio = seam_step / med_diff
    seam_p99_ratio = seam_step / p99_diff

    # Also compute RMS CV in 100 ms chunks across 2.5 loop iterations (or 6s)
    chunk = max(128, int(round(0.10 * sample.sample_rate)))
    loop_len = le - ls
    total_len = min(max(2 * loop_len, 4 * sample.sample_rate), 8 * sample.sample_rate)
    idx = (np.arange(total_len, dtype=np.int64) % loop_len) + ls
    looped = mono[idx]
    n_chunks = total_len // chunk
    chunk_rms = np.sqrt(np.mean(looped[: n_chunks * chunk].reshape(n_chunks, chunk) ** 2, axis=1))
    rms_cv = float(np.std(chunk_rms) / (np.mean(chunk_rms) + 1e-12))

    # Measure RMS across the xfade window vs adjacent windows
    xf = sample.loop_xfade_samples
    if le - ls > 2 * xf and ls >= xf:
        xf_rms = float(np.sqrt(np.mean(mono[le - xf : le] ** 2)))
        pre_rms = float(np.sqrt(np.mean(mono[le - 2 * xf : le - xf] ** 2)))
        post_rms = float(np.sqrt(np.mean(mono[ls : ls + xf] ** 2)))
        adj_avg = 0.5 * (pre_rms + post_rms) + 1e-12
        xf_bump_db = 20.0 * math.log10(max(xf_rms, 1e-12) / adj_avg)
    else:
        xf_bump_db = 0.0

    return {
        "seam_step": round(seam_step, 6),
        "median_step": round(med_diff, 6),
        "seam_to_median_step_ratio": round(seam_step_ratio, 3),
        "seam_to_p99_step_ratio": round(seam_p99_ratio, 3),
        "loop_rms_cv": round(rms_cv, 4),
        "xfade_level_bump_db": round(xf_bump_db, 3),
    }


def summarize_instrument_directory(
    instrument: str,
    data_dir: Path = DEFAULT_DATA_DIR,
    target_sr: int = 48000,
) -> dict[str, Any]:
    inst_dir = data_dir / instrument
    if not inst_dir.is_dir():
        return {"instrument": instrument, "present": False}

    wav_paths = sorted(inst_dir.glob("*.wav"))
    files_report: list[dict[str, Any]] = []
    seen_hashes: dict[tuple[int, float, float], str] = {}
    duplicates: list[dict[str, str]] = []
    renamed_whitespace: list[str] = []

    for p in wav_paths:
        stem = p.stem
        if stem != stem.strip():
            renamed_whitespace.append(p.name)
        try:
            target_hz = float(stem.strip())
        except ValueError:
            continue

        raw_info = _inspect_raw_wav_info(p)
        orig_sr, raw = load_wav_float32(p)
        orig_rms = float(np.sqrt(np.mean(raw.astype(np.float64) ** 2)))
        orig_peak = float(np.max(np.abs(raw)))
        orig_dc = float(np.mean(raw))

        sig_key = (raw_info["frames"], round(orig_rms, 6), round(orig_peak, 6))
        if sig_key in seen_hashes:
            duplicates.append({"file": p.name, "duplicate_of": seen_hashes[sig_key]})
        else:
            seen_hashes[sig_key] = p.name

        centered = raw - np.mean(raw, axis=0, keepdims=True)
        audio_48k = resample_audio(centered, orig_sr, target_sr)
        onset_idx, attack_end_idx, sustain_start, sustain_end = find_onset_and_sustain(
            audio_48k, target_sr
        )
        attack_ms = 1000.0 * max(0, attack_end_idx - onset_idx) / float(target_sr)
        sustain_dur_s = max(0, sustain_end - sustain_start) / float(target_sr)

        # Estimate true F0 honestly with wide octave-safe range (never trust filename octave!)
        mono = audio_48k.mean(axis=1)
        f_win_start = onset_idx + int(round(0.05 * target_sr))
        f_win_end = min(mono.shape[0], sustain_end)
        if f_win_end - f_win_start < int(round(0.15 * target_sr)):
            f_win_start, f_win_end = 0, mono.shape[0]
        f0 = estimate_f0_hz(
            mono[f_win_start:f_win_end],
            target_sr,
            fmin=80.0,
            fmax=4000.0,
        )
        harm_at_target = measure_harmonic_balance(
            mono[f_win_start:f_win_end], target_sr, target_hz, max_harmonics=8
        )
        harm_at_f0 = (
            measure_harmonic_balance(mono[f_win_start:f_win_end], target_sr, f0, max_harmonics=8)
            if f0 > 0
            else {"h1_vs_h2_db": None, "odd_vs_even_db": None}
        )
        cents_err = 1200.0 * math.log2(f0 / target_hz) if f0 > 0 else float("nan")
        midi = int(round(freq_to_midi(target_hz)))

        # Sustain decay check: ratio of RMS in [1.5s, 2.5s] to [0.0s, 0.5s]
        def _band_rms(t0: float, t1: float) -> float:
            i0 = min(mono.shape[0], int(round(t0 * target_sr)))
            i1 = min(mono.shape[0], int(round(t1 * target_sr)))
            if i1 <= i0:
                return 0.0
            return float(np.sqrt(np.mean(mono[i0:i1] ** 2)))

        head_rms = _band_rms(0.0, 0.5) + 1e-12
        body_rms = _band_rms(1.5, 2.5)
        sustain_retention = body_rms / head_rms

        files_report.append(
            {
                "file": p.name,
                "note_name": midi_to_note_name(midi),
                "midi": midi,
                "target_freq_hz": round(target_hz, 3),
                "measured_freq_hz": round(f0, 3),
                "cents_error": round(cents_err, 2) if math.isfinite(cents_err) else None,
                "h1_vs_h2_db_at_target": harm_at_target["h1_vs_h2_db"],
                "odd_vs_even_db_at_target": harm_at_target["odd_vs_even_db"],
                "h1_vs_h2_db_at_f0": harm_at_f0["h1_vs_h2_db"],
                "odd_vs_even_db_at_f0": harm_at_f0["odd_vs_even_db"],
                **raw_info,
                "orig_rms": round(orig_rms, 6),
                "orig_peak": round(orig_peak, 6),
                "orig_dc": round(orig_dc, 8),
                "attack_time_ms": round(attack_ms, 1),
                "sustain_region_s": [
                    round(sustain_start / float(target_sr), 3),
                    round(sustain_end / float(target_sr), 3),
                ],
                "sustain_duration_s": round(sustain_dur_s, 3),
                "sustain_retention_1p5_2p5_vs_head": round(sustain_retention, 3),
            }
        )

    rms_vals = [f["orig_rms"] for f in files_report]
    peak_vals = [f["orig_peak"] for f in files_report]
    cents_vals = [abs(f["cents_error"]) for f in files_report if f["cents_error"] is not None]
    retention_vals = [f["sustain_retention_1p5_2p5_vs_head"] for f in files_report]
    return {
        "instrument": instrument,
        "present": True,
        "file_count": len(files_report),
        "sample_rates": sorted({f["orig_sample_rate"] for f in files_report}),
        "channels": sorted({f["channels"] for f in files_report}),
        "dtypes": sorted({f["dtype"] for f in files_report}),
        "duration_range_s": [
            min(f["duration_s"] for f in files_report),
            max(f["duration_s"] for f in files_report),
        ]
        if files_report
        else [],
        "rms_range": [min(rms_vals), max(rms_vals)] if rms_vals else [],
        "peak_range": [min(peak_vals), max(peak_vals)] if peak_vals else [],
        "median_abs_cents_error": round(float(np.median(cents_vals)), 2) if cents_vals else None,
        "max_abs_cents_error": round(float(np.max(cents_vals)), 2) if cents_vals else None,
        "median_sustain_retention": round(float(np.median(retention_vals)), 3)
        if retention_vals
        else None,
        "suspected_duplicate_files": duplicates,
        "whitespace_filenames": renamed_whitespace,
        "notes_available": [f["note_name"] for f in files_report],
        "files": files_report,
    }


def render_violin_auditions(
    sampler: LocalLeadSampler,
    out_dir: Path,
) -> dict[str, str]:
    sr = sampler.sample_rate
    block = 512

    def _render_duration(duration_s: float) -> list[np.ndarray]:
        total = int(round(duration_s * sr))
        chunks: list[np.ndarray] = []
        done = 0
        while done < total:
            take = min(block, total - done)
            chunks.append(sampler.render_block(take))
            done += take
        return chunks

    # 1. C4 -> D4 -> E4 -> G4 -> A4 -> C4 (3s each, 18s total)
    sampler.reset()
    seq_chunks: list[np.ndarray] = []
    for note in ("C4", "D4", "E4", "G4", "A4", "C4"):
        sampler.note_on(note)
        seq_chunks.extend(_render_duration(3.0))
    seq_audio = np.concatenate(seq_chunks, axis=0)
    seq_path = write_wav_pcm16(out_dir / "violin_pentatonic_raw_sustain.wav", sr, seq_audio)

    # 2. 6-second continuous G4 hover sustain stress test
    sampler.reset()
    sampler.note_on("G4")
    g4_audio = np.concatenate(_render_duration(6.0), axis=0)
    g4_path = write_wav_pcm16(out_dir / "violin_g4_6s_loop.wav", sr, g4_audio)

    # 3. Rapid legato switching + release + re-entry clip
    sampler.reset()
    tr_chunks: list[np.ndarray] = []
    for note, dur in (
        ("C4", 0.35),
        ("D4", 0.30),
        ("E4", 0.30),
        ("G4", 0.30),
        ("A4", 0.35),
        ("G4", 0.25),
        ("E4", 0.25),
        ("D4", 0.25),
        ("C4", 0.45),
    ):
        sampler.note_on(note)
        tr_chunks.extend(_render_duration(dur))
    sampler.note_off()
    tr_chunks.extend(_render_duration(0.45))
    for note, dur in (
        ("E4", 0.40),
        ("A4", 0.35),
        ("G4", 0.60),
    ):
        sampler.note_on(note)
        tr_chunks.extend(_render_duration(dur))
    sampler.note_off()
    tr_chunks.extend(_render_duration(0.35))
    tr_audio = np.concatenate(tr_chunks, axis=0)
    tr_path = write_wav_pcm16(out_dir / "violin_transitions.wav", sr, tr_audio)

    return {
        "pentatonic_sustain": str(seq_path),
        "g4_6s_loop": str(g4_path),
        "transitions": str(tr_path),
    }


def run_sample_audit(
    data_dir: Path = DEFAULT_DATA_DIR,
    out_dir: Path = DEFAULT_AUDIT_DIR,
    sample_rate: int = 48000,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    sampler = LocalLeadSampler(instrument="violin", sample_rate=sample_rate, data_dir=data_dir)

    violin_raw = summarize_instrument_directory("violin", data_dir=data_dir, target_sr=sample_rate)
    piano_summary = summarize_instrument_directory("piano", data_dir=data_dir, target_sr=sample_rate)
    trumpet_summary = summarize_instrument_directory(
        "trumpet", data_dir=data_dir, target_sr=sample_rate
    )

    violin_loop_details: list[dict[str, Any]] = []
    for midi in sorted(sampler.samples.keys()):
        sample = sampler.samples[midi]
        meta = sample.to_metadata()
        meta["seam_metrics"] = measure_loop_seam_metrics(sample)
        violin_loop_details.append(meta)

    wav_paths = render_violin_auditions(sampler, out_dir)

    pentatonic_subset = [
        m for m in violin_loop_details if m["note_name"] in {"C4", "D4", "E4", "G4", "A4"}
    ]
    report = {
        "sample_rate": sample_rate,
        "violin_raw_audit": violin_raw,
        "violin_loop_details": violin_loop_details,
        "violin_pentatonic_summary": {
            "notes": [m["note_name"] for m in pentatonic_subset],
            "raw_max_abs_cents_error": max(abs(m["raw_cents_error"]) for m in pentatonic_subset),
            "post_max_abs_cents_error": max(abs(m["cents_error"]) for m in pentatonic_subset),
            "max_abs_cents_error": max(abs(m["cents_error"]) for m in pentatonic_subset),
            "min_post_h1_vs_h2_db": min(m["post_h1_vs_h2_db"] for m in pentatonic_subset),
            "max_raw_h1_vs_h2_db": max(m["raw_h1_vs_h2_db"] for m in pentatonic_subset),
            "min_loop_correlation": min(m["loop_correlation"] for m in pentatonic_subset),
            "max_seam_to_p99_step_ratio": max(
                m["seam_metrics"]["seam_to_p99_step_ratio"] for m in pentatonic_subset
            ),
            "max_xfade_level_bump_db": max(
                abs(m["seam_metrics"]["xfade_level_bump_db"]) for m in pentatonic_subset
            ),
        },
        "other_instruments": {
            "piano": {k: v for k, v in piano_summary.items() if k != "files"},
            "trumpet": {k: v for k, v in trumpet_summary.items() if k != "files"},
        },
        "piano_files": piano_summary.get("files", []),
        "trumpet_files": trumpet_summary.get("files", []),
        "audition_wavs": wav_paths,
    }

    report_path = out_dir / "sample_audit.json"
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    return report


def main() -> None:
    report = run_sample_audit()
    p = report["violin_pentatonic_summary"]
    print(f"Audit complete -> {DEFAULT_AUDIT_DIR / 'sample_audit.json'}")
    print(
        "Violin pentatonic:",
        p["notes"],
        f"raw_max|cents|={p['raw_max_abs_cents_error']:.1f}",
        f"post_max|cents|={p['post_max_abs_cents_error']:.2f}",
        f"raw_max_h1-h2={p['max_raw_h1_vs_h2_db']:.1f}dB",
        f"post_min_h1-h2={p['min_post_h1_vs_h2_db']:.1f}dB",
        f"min_loop_corr={p['min_loop_correlation']:.4f}",
        f"max_seam/p99={p['max_seam_to_p99_step_ratio']:.3f}",
        f"max|xfade_bump_dB|={p['max_xfade_level_bump_db']:.3f}",
    )
    for m in report["violin_loop_details"]:
        if m["note_name"] in {"C4", "D4", "E4", "G4", "A4"}:
            print(
                f"  {m['note_name']}: raw={m['raw_f0_hz']:.2f}Hz ({m['raw_cents_error']:+.1f}c, h1-h2={m['raw_h1_vs_h2_db']:+.1f}dB) "
                f"-> ratio={m['pitch_ratio_applied']:.5f} "
                f"-> post={m['post_f0_hz']:.2f}Hz ({m['cents_error']:+.2f}c, h1-h2={m['post_h1_vs_h2_db']:+.1f}dB)"
            )
    for inst in ("piano", "trumpet"):
        s = report["other_instruments"][inst]
        if s.get("present"):
            print(
                f"{inst.capitalize()}: {s['file_count']} files, "
                f"rms={s['rms_range']}, "
                f"median_sustain_retention={s['median_sustain_retention']}, "
                f"max|cents|={s['max_abs_cents_error']}, "
                f"duplicates={len(s['suspected_duplicate_files'])}"
            )
    for k, v in report["audition_wavs"].items():
        print(f"  WAV {k}: {v}")


if __name__ == "__main__":
    main()

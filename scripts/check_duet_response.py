"""Objective waveform comparison for duet before/after mix and AI accompaniment WAVs.

Usage:
    python scripts/check_duet_response.py runs/duet_group_a [runs/duet_group_b ...] [--out report.json]

Each directory must contain 48 kHz stereo PCM WAV files:
    before_mix.wav, after_mix.wav, before_ai.wav, after_ai.wav

Timeline follows ``scripts/duet_guide.mjs`` (15.0 s). Metrics are strictly
non-subjective and clamped to a finite dB floor (no ``inf`` / ``nan``).
"""

from __future__ import annotations

import argparse
import json
import math
import wave
from pathlib import Path
from typing import Any

import numpy as np

SAMPLE_RATE = 48000
CHANNELS = 2
REQUIRED_FILES = ("before_mix.wav", "after_mix.wav", "before_ai.wav", "after_ai.wav")
FLOOR_DB = -120.0
EPS = 1e-12

# Standard 15 s duet timeline matching scripts/duet_guide.mjs
WINDOWS: tuple[tuple[str, float, float], ...] = (
    ("c4_0_3", 0.0, 3.0),
    ("e4_3_6", 3.0, 6.0),
    ("g4_6_9", 6.0, 9.0),
    ("g_to_a_9_9p25", 9.0, 9.25),
    ("rapid_9_10", 9.0, 10.0),
    ("c4_10_10p5", 10.0, 10.5),
    ("pause_10p5_13", 10.5, 13.0),
    ("pause_tail_11p5_13", 11.5, 13.0),
    ("g4_13_14p5", 13.0, 14.5),
    ("end_release_14p5_15", 14.5, 15.0),
)
TARGET_FREQS_HZ: tuple[float, ...] = (220.0, 392.0, 440.0)
BAND_HALF_WIDTH_HZ = 12.0


def _r(value: float, digits: int = 3) -> float:
    if not math.isfinite(value):
        return FLOOR_DB
    return round(float(value), digits)


def _amp_to_dbfs(amp: float) -> float:
    if not math.isfinite(amp) or amp <= 0.0:
        return FLOOR_DB
    return max(FLOOR_DB, 20.0 * math.log10(amp))


def _power_to_dbfs(power: float) -> float:
    if not math.isfinite(power) or power <= 0.0:
        return FLOOR_DB
    return max(FLOOR_DB, 10.0 * math.log10(power))


def _rms_dbfs(x: np.ndarray) -> float:
    if x.size == 0:
        return FLOOR_DB
    power = float(np.mean(x * x))
    return _power_to_dbfs(power)


def _peak(x: np.ndarray) -> float:
    if x.size == 0:
        return 0.0
    val = float(np.max(np.abs(x)))
    return val if math.isfinite(val) else 0.0


def _max_jump(x: np.ndarray) -> float:
    if x.shape[0] < 2:
        return 0.0
    val = float(np.max(np.abs(np.diff(x, axis=0))))
    return val if math.isfinite(val) else 0.0


def _read_wav_stereo_48k(path: Path) -> np.ndarray:
    if not path.is_file():
        raise FileNotFoundError(f"Missing WAV file: {path}")
    with wave.open(str(path), "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        n_frames = wf.getnframes()
        raw = wf.readframes(n_frames)
    if sr != SAMPLE_RATE:
        raise ValueError(f"Expected {SAMPLE_RATE} Hz for {path}, got {sr} Hz")
    if ch != CHANNELS:
        raise ValueError(f"Expected {CHANNELS} channels for {path}, got {ch}")
    if n_frames == 0:
        raise ValueError(f"Empty WAV file: {path}")

    if sw == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    elif sw == 4:
        data = np.frombuffer(raw, dtype="<i4").astype(np.float64) / 2147483648.0
    elif sw == 3:
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        signed = (
            b[:, 0].astype(np.int32)
            | (b[:, 1].astype(np.int32) << 8)
            | (b[:, 2].astype(np.int32) << 16)
        )
        signed = np.where(signed & 0x800000, signed - 0x1000000, signed)
        data = signed.astype(np.float64) / 8388608.0
    else:
        raise ValueError(f"Unsupported sample width {sw} bytes in {path}")

    stereo = data.reshape(n_frames, CHANNELS)
    if not np.all(np.isfinite(stereo)):
        raise ValueError(f"Non-finite samples in {path}")
    return stereo


def _window_slice(n_frames: int, t0: float, t1: float) -> slice:
    s0 = max(0, min(n_frames, int(round(t0 * SAMPLE_RATE))))
    s1 = max(s0, min(n_frames, int(round(t1 * SAMPLE_RATE))))
    return slice(s0, s1)


def _band_energies_dbfs(
    segment: np.ndarray,
    freqs_hz: tuple[float, ...] = TARGET_FREQS_HZ,
    half_width_hz: float = BAND_HALF_WIDTH_HZ,
) -> dict[float, float]:
    """Compute Parseval-normalized stereo-mean band energy in dBFS."""
    n = segment.shape[0]
    if n < 2:
        return {f: FLOOR_DB for f in freqs_hz}
    window = np.hanning(n)
    w_sq = float(np.sum(window * window))
    denom = max(n * w_sq, EPS)
    spec = np.fft.rfft(segment * window[:, None], axis=0)
    power = (np.abs(spec) ** 2) / denom
    if n % 2 == 0:
        if power.shape[0] > 2:
            power[1:-1] *= 2.0
    elif power.shape[0] > 1:
        power[1:] *= 2.0
    mono_power = np.mean(power, axis=1)
    bins_hz = np.fft.rfftfreq(n, d=1.0 / SAMPLE_RATE)

    out: dict[float, float] = {}
    for target in freqs_hz:
        mask = np.abs(bins_hz - target) <= half_width_hz
        band_power = float(np.sum(mono_power[mask])) if np.any(mask) else 0.0
        out[target] = _power_to_dbfs(band_power)
    return out


def analyze_group(group_dir: Path) -> dict[str, Any]:
    tracks = {name[:-4]: _read_wav_stereo_48k(group_dir / name) for name in REQUIRED_FILES}
    lengths = {k: v.shape[0] for k, v in tracks.items()}
    if len(set(lengths.values())) != 1:
        raise ValueError(f"Mismatched WAV lengths in {group_dir}: {lengths}")

    before_mix = tracks["before_mix"]
    after_mix = tracks["after_mix"]
    before_ai = tracks["before_ai"]
    after_ai = tracks["after_ai"]
    n_frames = before_mix.shape[0]

    response = after_ai - before_ai
    lead_est = before_mix - before_ai

    track_stats = {}
    for name, arr in tracks.items():
        pk = _peak(arr)
        track_stats[name] = {
            "peak": _r(pk, 5),
            "peak_dbfs": _r(_amp_to_dbfs(pk)),
            "max_jump": _r(_max_jump(arr), 5),
            "rms_dbfs": _r(_rms_dbfs(arr)),
        }

    before_mix_rms = _rms_dbfs(before_mix)
    after_mix_rms = _rms_dbfs(after_mix)
    before_mix_pk = _amp_to_dbfs(_peak(before_mix))
    after_mix_pk = _amp_to_dbfs(_peak(after_mix))
    mix_level_diff = {
        "rms_db": _r(after_mix_rms - before_mix_rms),
        "peak_db": _r(after_mix_pk - before_mix_pk),
        "lead_est_rms_dbfs": _r(_rms_dbfs(lead_est)),
    }

    windows_out: dict[str, dict[str, Any]] = {}
    for label, t0, t1 in WINDOWS:
        sl = _window_slice(n_frames, t0, t1)
        b_ai_db = _rms_dbfs(before_ai[sl])
        a_ai_db = _rms_dbfs(after_ai[sl])
        resp_db = _rms_dbfs(response[sl])
        lead_db = _rms_dbfs(lead_est[sl])
        windows_out[label] = {
            "t": [t0, t1],
            "before_ai_dbfs": _r(b_ai_db),
            "after_ai_dbfs": _r(a_ai_db),
            "ai_delta_db": _r(a_ai_db - b_ai_db),
            "response_dbfs": _r(resp_db),
            "lead_est_dbfs": _r(lead_db),
            "response_vs_lead_db": _r(resp_db - lead_db),
        }

    sl_ga = _window_slice(n_frames, 9.0, 9.25)
    b_bands = _band_energies_dbfs(before_ai[sl_ga])
    a_bands = _band_energies_dbfs(after_ai[sl_ga])
    r_bands = _band_energies_dbfs(response[sl_ga])
    ga_bands: dict[str, Any] = {"bandwidth_hz": 2.0 * BAND_HALF_WIDTH_HZ}
    for f in TARGET_FREQS_HZ:
        key = str(int(f))
        ga_bands[key] = {
            "before_ai": _r(b_bands[f]),
            "after_ai": _r(a_bands[f]),
            "delta_db": _r(a_bands[f] - b_bands[f]),
            "response": _r(r_bands[f]),
        }

    sl_pause = _window_slice(n_frames, 11.5, 13.0)
    sl_g4 = _window_slice(n_frames, 6.0, 9.0)
    p_b_rms = _rms_dbfs(before_ai[sl_pause])
    p_a_rms = _rms_dbfs(after_ai[sl_pause])
    p_b_pk = _amp_to_dbfs(_peak(before_ai[sl_pause]))
    p_a_pk = _amp_to_dbfs(_peak(after_ai[sl_pause]))
    p_r_rms = _rms_dbfs(response[sl_pause])
    p_r_pk = _amp_to_dbfs(_peak(response[sl_pause]))
    g4_b_rms = _rms_dbfs(before_ai[sl_g4])
    g4_a_rms = _rms_dbfs(after_ai[sl_g4])
    pause_residual = {
        "before_ai_rms_dbfs": _r(p_b_rms),
        "after_ai_rms_dbfs": _r(p_a_rms),
        "ai_delta_db": _r(p_a_rms - p_b_rms),
        "before_ai_peak_dbfs": _r(p_b_pk),
        "after_ai_peak_dbfs": _r(p_a_pk),
        "response_rms_dbfs": _r(p_r_rms),
        "response_peak_dbfs": _r(p_r_pk),
        "lead_est_rms_dbfs": _r(_rms_dbfs(lead_est[sl_pause])),
        "before_vs_g4_6_9_db": _r(p_b_rms - g4_b_rms),
        "after_vs_g4_6_9_db": _r(p_a_rms - g4_a_rms),
    }

    return {
        "duration_s": _r(n_frames / SAMPLE_RATE, 4),
        "n_frames": n_frames,
        "tracks": track_stats,
        "mix_level_diff": mix_level_diff,
        "windows": windows_out,
        "g_to_a_9_9p25_bands_dbfs": ga_bands,
        "pause_residual_11p5_13": pause_residual,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Compare before/after duet WAV pairs using objective numpy+wave metrics."
    )
    parser.add_argument("dirs", nargs="+", type=Path, help="One or more directories with WAV pairs.")
    parser.add_argument("--out", type=Path, default=None, help="Optional JSON output path.")
    return parser


def main(argv: list[str] | None = None) -> None:
    args = _build_parser().parse_args(argv)
    groups: dict[str, Any] = {}
    for d in args.dirs:
        key = str(d)
        if key in groups:
            raise ValueError(f"Duplicate directory argument: {key}")
        groups[key] = analyze_group(d)

    report: dict[str, Any] = {
        "note": "Objective waveform metrics only; non-subjective.",
        "sample_rate": SAMPLE_RATE,
        "floor_db": FLOOR_DB,
        "groups": groups,
    }
    text = json.dumps(report, indent=2, allow_nan=False) + "\n"
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
    print(text, end="")


if __name__ == "__main__":
    main()

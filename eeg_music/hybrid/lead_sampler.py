"""Stateful local lead sampler with octave-safe pitch matching and seamless looping."""

from __future__ import annotations

import math
import re
import threading
import warnings
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

import numpy as np
from scipy.io import wavfile
from scipy.ndimage import gaussian_filter1d
from scipy.signal import resample_poly

_NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
_NOTE_OFFSETS = {
    "C": 0,
    "D": 2,
    "E": 4,
    "F": 5,
    "G": 7,
    "A": 9,
    "B": 11,
}
_NOTE_RE = re.compile(r"^\s*([A-Ga-g])([#b]?)(-?\d+)\s*$")

DEFAULT_DATA_DIR = Path(__file__).resolve().parents[2] / "data" / "instruments"


def midi_to_freq(midi: float) -> float:
    return 440.0 * (2.0 ** ((midi - 69.0) / 12.0))


def freq_to_midi(freq_hz: float) -> float:
    return 69.0 + 12.0 * math.log2(max(freq_hz, 1e-9) / 440.0)


def midi_to_note_name(midi: int) -> str:
    octave = (midi // 12) - 1
    return f"{_NOTE_NAMES[midi % 12]}{octave}"


def note_name_to_midi(name: str) -> int:
    match = _NOTE_RE.match(name)
    if not match:
        raise ValueError(f"Invalid note name: {name!r}")
    letter, accidental, octave_str = match.groups()
    semitone = _NOTE_OFFSETS[letter.upper()]
    if accidental == "#":
        semitone += 1
    elif accidental == "b":
        semitone -= 1
    octave = int(octave_str)
    return (octave + 1) * 12 + semitone


def load_wav_float32(path: str | Path) -> tuple[int, np.ndarray]:
    """Load a WAV file via scipy and return ``(sample_rate, stereo_float32)``."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", wavfile.WavFileWarning)
        sr, data = wavfile.read(str(path))

    if data.dtype == np.int16:
        audio = data.astype(np.float32) / 32768.0
    elif data.dtype == np.int32:
        audio = data.astype(np.float32) / 2147483648.0
    elif data.dtype == np.uint8:
        audio = (data.astype(np.float32) - 128.0) / 128.0
    elif data.dtype == np.int8:
        audio = data.astype(np.float32) / 128.0
    elif np.issubdtype(data.dtype, np.floating):
        audio = data.astype(np.float32)
    elif np.issubdtype(data.dtype, np.integer):
        info = np.iinfo(data.dtype)
        scale = float(max(abs(info.min), info.max))
        audio = data.astype(np.float32) / scale
    else:
        raise ValueError(f"Unsupported WAV dtype {data.dtype} in {path}")

    if audio.ndim == 1:
        audio = np.repeat(audio[:, None], 2, axis=1)
    elif audio.ndim == 2:
        if audio.shape[1] == 1:
            audio = np.repeat(audio, 2, axis=1)
        elif audio.shape[1] > 2:
            audio = audio[:, :2].copy()
    else:
        raise ValueError(f"Unexpected WAV shape {audio.shape} in {path}")

    return int(sr), np.ascontiguousarray(audio, dtype=np.float32)


def write_wav_pcm16(path: str | Path, sample_rate: int, audio: np.ndarray) -> Path:
    """Write float audio in [-1, 1] as 16-bit PCM WAV via scipy."""
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    clipped = np.clip(np.asarray(audio, dtype=np.float32), -1.0, 1.0)
    pcm = np.round(clipped * 32767.0).astype(np.int16)
    wavfile.write(str(out_path), int(sample_rate), pcm)
    return out_path


def resample_audio(audio: np.ndarray, orig_sr: int, target_sr: int) -> np.ndarray:
    """Polyphase resample audio along axis 0 from ``orig_sr`` to ``target_sr``."""
    if orig_sr == target_sr:
        return np.ascontiguousarray(audio, dtype=np.float32)
    if orig_sr == 44100 and target_sr == 48000:
        up, down = 160, 147
    else:
        ratio = Fraction(int(target_sr), int(orig_sr)).limit_denominator(1000)
        up, down = ratio.numerator, ratio.denominator
    resampled = resample_poly(audio.astype(np.float64), up, down, axis=0)
    return np.ascontiguousarray(resampled, dtype=np.float32)


def resample_to_ratio(
    audio: np.ndarray,
    length_ratio: float,
    max_denominator: int = 500,
) -> tuple[np.ndarray, float]:
    """Polyphase resample audio so its duration scales by ``length_ratio`` (pitch / ratio)."""
    if abs(length_ratio - 1.0) < 1e-4:
        return np.ascontiguousarray(audio, dtype=np.float32), 1.0
    frac = Fraction(float(length_ratio)).limit_denominator(max_denominator)
    up, down = frac.numerator, frac.denominator
    if up <= 0 or down <= 0:
        return np.ascontiguousarray(audio, dtype=np.float32), 1.0
    resampled = resample_poly(audio.astype(np.float64), up, down, axis=0)
    return np.ascontiguousarray(resampled, dtype=np.float32), float(up) / float(down)


def _compute_spectrum(mono: np.ndarray, sample_rate: int) -> tuple[np.ndarray, np.ndarray]:
    x = np.asarray(mono, dtype=np.float64)
    x = x - np.mean(x)
    n = x.shape[0]
    if n < 32:
        return np.zeros(0, dtype=np.float64), np.zeros(0, dtype=np.float64)
    window = np.hanning(n)
    # Zero-pad to at least 4x length (capped for huge signals) for fine frequency resolution
    target_n = min(max(n * 4, 16384), 262144)
    n_fft = 1 << int(math.ceil(math.log2(max(n, target_n))))
    mag = np.abs(np.fft.rfft(x * window, n=n_fft))
    freqs = np.fft.rfftfreq(n_fft, d=1.0 / float(sample_rate))
    return freqs, mag


def _harmonic_stats_from_spectrum(
    freqs: np.ndarray,
    mag: np.ndarray,
    sample_rate: int,
    f0_hz: float,
    max_harmonics: int = 8,
) -> dict[str, Any]:
    if freqs.size == 0 or f0_hz <= 0.0:
        return {
            "f0_hz": 0.0,
            "harmonics_db": [],
            "h1_vs_h2_db": float("nan"),
            "odd_vs_even_db": float("nan"),
            "h1_vs_peak_db": float("nan"),
            "odd_energy": 0.0,
            "even_energy": 0.0,
            "total_energy": 0.0,
            "h1_amp": 0.0,
            "h2_amp": 0.0,
        }

    amps: list[float | None] = []
    peak_freqs: list[float | None] = []
    nyquist_guard = 0.5 * sample_rate - 50.0
    for k in range(1, max_harmonics + 1):
        fk = k * f0_hz
        if fk >= nyquist_guard:
            amps.append(None)
            peak_freqs.append(None)
            continue
        bw = max(6.0, 0.035 * fk)
        lo = np.searchsorted(freqs, fk - bw, side="left")
        hi = np.searchsorted(freqs, fk + bw, side="right")
        if hi <= lo:
            amps.append(0.0)
            peak_freqs.append(None)
            continue
        sub = mag[lo:hi]
        rel_idx = int(np.argmax(sub))
        pk_idx = lo + rel_idx
        amps.append(float(sub[rel_idx]))
        # Parabolic refinement for crisp frequency estimate
        if 0 < pk_idx < mag.size - 1:
            y0, y1, y2 = mag[pk_idx - 1], mag[pk_idx], mag[pk_idx + 1]
            denom = y0 - 2.0 * y1 + y2
            if abs(denom) > 1e-18:
                delta = max(-0.5, min(0.5, 0.5 * (y0 - y2) / denom))
            else:
                delta = 0.0
            df = freqs[1] - freqs[0]
            peak_freqs.append(float(freqs[pk_idx] + delta * df))
        else:
            peak_freqs.append(float(freqs[pk_idx]))

    valid = [a for a in amps if a is not None]
    max_a = max(valid) if valid else 0.0
    if max_a <= 1e-18:
        max_a = 1e-18

    harmonics_db = [
        round(20.0 * math.log10(max(a, 1e-18) / max_a), 2) if a is not None else None
        for a in amps
    ]
    h1 = amps[0] if amps and amps[0] is not None else 0.0
    h2 = amps[1] if len(amps) > 1 and amps[1] is not None else 0.0
    odd_e = sum((a * a) for i, a in enumerate(amps) if a is not None and (i + 1) % 2 == 1)
    even_e = sum((a * a) for i, a in enumerate(amps) if a is not None and (i + 1) % 2 == 0)

    eps = 1e-18
    h1_vs_h2_db = 20.0 * math.log10(max(h1, eps) / max(h2, eps)) if h2 > 0 else 60.0
    odd_vs_even_db = (
        20.0 * math.log10(max(math.sqrt(odd_e), eps) / max(math.sqrt(even_e), eps))
        if even_e > 0
        else 60.0
    )
    h1_vs_peak_db = 20.0 * math.log10(max(h1, eps) / max_a)

    return {
        "f0_hz": float(f0_hz),
        "harmonics_db": harmonics_db,
        "h1_vs_h2_db": float(h1_vs_h2_db),
        "odd_vs_even_db": float(odd_vs_even_db),
        "h1_vs_peak_db": float(h1_vs_peak_db),
        "odd_energy": float(odd_e),
        "even_energy": float(even_e),
        "total_energy": float(odd_e + even_e),
        "h1_amp": float(h1),
        "h2_amp": float(h2),
        "peak_freqs": peak_freqs,
    }


def measure_harmonic_balance(
    mono: np.ndarray,
    sample_rate: int,
    f0_hz: float,
    max_harmonics: int = 8,
) -> dict[str, Any]:
    """Measure per-harmonic dB levels and odd/even balance around ``f0_hz``."""
    freqs, mag = _compute_spectrum(mono, sample_rate)
    stats = _harmonic_stats_from_spectrum(freqs, mag, sample_rate, f0_hz, max_harmonics=max_harmonics)
    return {
        "f0_hz": round(stats["f0_hz"], 3),
        "harmonics_db": stats["harmonics_db"],
        "h1_vs_h2_db": round(stats["h1_vs_h2_db"], 2),
        "odd_vs_even_db": round(stats["odd_vs_even_db"], 2),
        "h1_vs_peak_db": round(stats["h1_vs_peak_db"], 2),
    }


def estimate_f0_hz(
    mono: np.ndarray,
    sample_rate: int,
    fmin: float = 80.0,
    fmax: float = 4000.0,
    yin_threshold: float = 0.15,
) -> float:
    """Octave-safe fundamental frequency detector (YIN/CMNDF + odd/even harmonic verification)."""
    x = np.asarray(mono, dtype=np.float64)
    x = x - np.mean(x)
    n = x.shape[0]
    if n < 32 or float(np.sqrt(np.mean(x * x))) < 1e-6:
        return 0.0

    # Use a representative steady slice for YIN speed & stability when audio is very long
    max_yin_n = int(round(1.5 * sample_rate))
    if n > max_yin_n:
        start = (n - max_yin_n) // 2
        x_yin = x[start : start + max_yin_n]
    else:
        x_yin = x
    ny = x_yin.shape[0]

    tau_min = max(2, int(sample_rate / fmax))
    tau_max = min(ny // 2 - 1, int(sample_rate / fmin))
    if tau_max <= tau_min + 2:
        return 0.0

    win = ny - tau_max
    if win < tau_max:
        win = max(tau_max, ny // 2)
    fft_size = 1 << int(math.ceil(math.log2(ny + win)))
    sig = x_yin[:win]
    sig_full = x_yin[: win + tau_max] if win + tau_max <= ny else x_yin

    f_sig = np.fft.rfft(sig, n=fft_size)
    f_full = np.fft.rfft(sig_full, n=fft_size)
    acf = np.fft.irfft(np.conj(f_sig) * f_full, n=fft_size)[: tau_max + 1]

    sq = sig_full * sig_full
    csum = np.empty(sq.shape[0] + 1, dtype=np.float64)
    csum[0] = 0.0
    np.cumsum(sq, out=csum[1:])
    e0 = float(csum[win])
    taus = np.arange(tau_max + 1)
    valid_end = np.minimum(taus + win, sq.shape[0])
    valid_start = np.minimum(taus, sq.shape[0])
    e_tau = csum[valid_end] - csum[valid_start]
    diff = np.maximum(0.0, e0 + e_tau - 2.0 * acf)

    # Cumulative mean normalized difference (CMND)
    cmnd = np.ones(tau_max + 1, dtype=np.float64)
    running = 0.0
    for tau in range(1, tau_max + 1):
        running += diff[tau]
        if running > 0.0:
            cmnd[tau] = diff[tau] * tau / running

    # First local minimum below threshold resists subharmonic (2*tau) locking
    tau_est = -1
    tau = tau_min
    while tau < tau_max:
        if cmnd[tau] < yin_threshold:
            while tau + 1 < tau_max and cmnd[tau + 1] < cmnd[tau]:
                tau += 1
            tau_est = tau
            break
        tau += 1

    if tau_est < 0:
        tau_est = tau_min + int(np.argmin(cmnd[tau_min : tau_max + 1]))

    if 1 <= tau_est < tau_max:
        s0, s1, s2 = cmnd[tau_est - 1], cmnd[tau_est], cmnd[tau_est + 1]
        denom = s0 - 2.0 * s1 + s2
        delta = max(-0.5, min(0.5, 0.5 * (s0 - s2) / denom)) if abs(denom) > 1e-12 else 0.0
        tau_refined = tau_est + delta
    else:
        tau_refined = float(tau_est)

    f_yin = float(sample_rate / tau_refined) if tau_refined > 0 else 0.0
    if f_yin <= 0.0:
        return 0.0

    # Octave-safe verification using odd/even harmonic energy balance across 0.5x, 1x, 2x
    freqs, mag = _compute_spectrum(x_yin, sample_rate)
    if freqs.size == 0:
        return f_yin

    def stats_for(f_cand: float) -> dict[str, Any]:
        return _harmonic_stats_from_spectrum(freqs, mag, sample_rate, f_cand, max_harmonics=8)

    f_best = f_yin
    s_best = stats_for(f_best)

    # Promote upward (reject subharmonic) while odd harmonics are suppressed (>18 dB below even)
    for _ in range(2):
        f_up = 2.0 * f_best
        if f_up > fmax:
            break
        s_up = stats_for(f_up)
        subharm_missing_odd = (
            s_best["h1_vs_h2_db"] < -18.0 or s_best["odd_vs_even_db"] < -18.0
        )
        up_is_stronger = (
            s_up["h1_vs_peak_db"] > s_best["h1_vs_peak_db"] + 10.0
            and s_up["h1_vs_peak_db"] > -20.0
            and s_up["odd_vs_even_db"] > s_best["odd_vs_even_db"] + 10.0
        )
        if subharm_missing_odd and up_is_stronger:
            f_best, s_best = f_up, s_up
        else:
            break

    # Step downward (reject locking on 2x harmonic) only if 0.5x has real odd-harmonic energy
    for _ in range(2):
        f_dn = 0.5 * f_best
        if f_dn < fmin:
            break
        s_dn = stats_for(f_dn)
        dn_has_real_odd = (
            s_dn["h1_vs_peak_db"] > -18.0
            and s_dn["odd_vs_even_db"] > -14.0
            and s_dn["h1_vs_h2_db"] > -16.0
            and s_dn["odd_energy"] > 0.08 * max(s_dn["even_energy"], 1e-18)
        )
        if dn_has_real_odd and s_dn["total_energy"] > 1.05 * s_best["total_energy"]:
            f_best, s_best = f_dn, s_dn
        else:
            break

    # Refine final frequency via dominant low harmonic peak (weighted average of strong h1..h3)
    peak_freqs = s_best.get("peak_freqs", [])
    harm_db = s_best.get("harmonics_db", [])
    ref_vals: list[float] = []
    ref_weights: list[float] = []
    for k in range(min(3, len(peak_freqs))):
        pf = peak_freqs[k]
        hdb = harm_db[k]
        if pf is not None and hdb is not None and hdb > -20.0:
            est = pf / float(k + 1)
            if abs(1200.0 * math.log2(max(est, 1e-9) / f_best)) < 60.0:
                ref_vals.append(est)
                ref_weights.append(10.0 ** (hdb / 20.0))
    if ref_vals:
        f_best = float(np.average(ref_vals, weights=ref_weights))

    return float(f_best)


def _rms_envelope(
    mono: np.ndarray,
    frame_len: int,
    hop_len: int,
) -> tuple[np.ndarray, np.ndarray]:
    n = mono.shape[0]
    if n <= frame_len:
        rms = np.array([float(np.sqrt(np.mean(mono * mono)))], dtype=np.float64)
        return rms, np.array([0], dtype=np.int64)
    starts = np.arange(0, n - frame_len + 1, hop_len, dtype=np.int64)
    sq = mono.astype(np.float64) ** 2
    csum = np.empty(n + 1, dtype=np.float64)
    csum[0] = 0.0
    np.cumsum(sq, out=csum[1:])
    rms = np.sqrt((csum[starts + frame_len] - csum[starts]) / frame_len)
    return rms, starts


def find_onset_and_sustain(
    audio: np.ndarray,
    sample_rate: int,
) -> tuple[int, int, int, int]:
    """Return ``(onset_idx, attack_end_idx, sustain_start_idx, sustain_end_idx)``."""
    mono = audio.mean(axis=1)
    n = mono.shape[0]
    frame_len = max(128, int(round(0.025 * sample_rate)))
    hop_len = max(64, int(round(0.010 * sample_rate)))
    rms, starts = _rms_envelope(mono, frame_len, hop_len)

    peak_rms = float(np.max(rms)) if rms.size else 0.0
    if peak_rms < 1e-6:
        return 0, 0, 0, max(0, n - 1)

    onset_thresh = 0.08 * peak_rms
    above_onset = np.flatnonzero(rms >= onset_thresh)
    if above_onset.size:
        raw_onset = int(starts[int(above_onset[0])])
        pre_roll = int(round(0.004 * sample_rate))
        onset_idx = max(0, raw_onset - pre_roll)
    else:
        onset_idx = 0

    attack_thresh = 0.60 * peak_rms
    above_attack = np.flatnonzero(rms >= attack_thresh)
    if above_attack.size:
        attack_end_idx = int(starts[int(above_attack[0])])
    else:
        attack_end_idx = min(n - 1, onset_idx + int(round(0.15 * sample_rate)))

    active = rms[rms >= 0.20 * peak_rms]
    ref_rms = float(np.median(active)) if active.size else peak_rms
    tail_thresh = max(0.28 * ref_rms, 0.20 * peak_rms)
    above_tail = np.flatnonzero(rms >= tail_thresh)
    if above_tail.size:
        sustain_end_idx = int(starts[int(above_tail[-1])]) + frame_len
    else:
        sustain_end_idx = int(round(0.82 * n))

    tail_margin = int(round(0.06 * sample_rate))
    sustain_end_idx = min(n - tail_margin, sustain_end_idx)

    sustain_start_min = onset_idx + int(round(0.35 * sample_rate))
    sustain_start_idx = max(attack_end_idx + int(round(0.10 * sample_rate)), sustain_start_min)

    if sustain_end_idx - sustain_start_idx < int(round(0.60 * sample_rate)):
        sustain_start_idx = max(onset_idx + int(round(0.15 * sample_rate)), int(round(0.18 * n)))
        sustain_end_idx = max(sustain_start_idx + int(round(0.25 * sample_rate)), int(round(0.70 * n)))
        sustain_end_idx = min(n - 1, sustain_end_idx)

    return onset_idx, attack_end_idx, sustain_start_idx, sustain_end_idx


def level_sustain_envelope(
    audio: np.ndarray,
    sample_rate: int,
    sustain_start: int,
    sustain_end: int,
    window_ms: float = 300.0,
    hop_ms: float = 25.0,
    smooth_sigma_ms: float = 220.0,
    ramp_ms: float = 250.0,
    max_boost_db: float = 8.0,
    max_cut_db: float = 6.0,
) -> np.ndarray:
    """Apply a gentle smoothed gain curve across the sustain region to remove slow sag."""
    out = np.array(audio, dtype=np.float32, copy=True)
    n = out.shape[0]
    s0 = max(0, min(sustain_start, n))
    s1 = max(s0, min(sustain_end, n))
    span = s1 - s0
    win = max(64, int(round(window_ms * sample_rate / 1000.0)))
    if span < 2 * win:
        return out

    mono = out[s0:s1].mean(axis=1).astype(np.float64)
    hop = max(32, int(round(hop_ms * sample_rate / 1000.0)))
    sq = mono * mono
    csum = np.empty(mono.shape[0] + 1, dtype=np.float64)
    csum[0] = 0.0
    np.cumsum(sq, out=csum[1:])

    centers = np.arange(0, span, hop, dtype=np.int64)
    half = win // 2
    lo = np.maximum(0, centers - half)
    hi = np.minimum(span, centers + half)
    env = np.sqrt(np.maximum(1e-12, (csum[hi] - csum[lo]) / np.maximum(1, hi - lo)))

    # Target the median sustain RMS so gentle swells and sags level out evenly
    target_rms = float(np.median(env))
    if target_rms < 1e-6:
        return out

    max_gain = 10.0 ** (max_boost_db / 20.0)
    min_gain = 10.0 ** (-max_cut_db / 20.0)
    raw_gain = np.clip(target_rms / np.maximum(env, 0.15 * target_rms), min_gain, max_gain)

    sigma_hops = max(1.0, (smooth_sigma_ms / hop_ms))
    smooth_gain = gaussian_filter1d(raw_gain, sigma=sigma_hops, mode="nearest")

    # Smoothly blend from 1.0 at the entry/exit of the sustain region
    sample_gain = np.interp(np.arange(span, dtype=np.float64), centers.astype(np.float64), smooth_gain)
    ramp_n = min(span // 4, int(round(ramp_ms * sample_rate / 1000.0)))
    if ramp_n > 1:
        t = np.linspace(0.0, 1.0, ramp_n, dtype=np.float64)
        blend = 0.5 - 0.5 * np.cos(math.pi * t)  # Hann ramp 0 -> 1
        sample_gain[:ramp_n] = 1.0 + (sample_gain[:ramp_n] - 1.0) * blend
        sample_gain[-ramp_n:] = 1.0 + (sample_gain[-ramp_n:] - 1.0) * blend[::-1]

    out[s0:s1] *= sample_gain.astype(np.float32)[:, None]
    return out


def _window_correlation(a: np.ndarray, b: np.ndarray) -> float:
    a0 = a.astype(np.float64) - np.mean(a)
    b0 = b.astype(np.float64) - np.mean(b)
    denom = float(np.linalg.norm(a0) * np.linalg.norm(b0))
    if denom < 1e-12:
        return 0.0
    return float(np.dot(a0, b0) / denom)


def build_seamless_loop(
    audio: np.ndarray,
    sample_rate: int,
    sustain_start: int,
    sustain_end: int,
    expected_hz: float | None = None,
    loop_xfade_ms: float = 120.0,
) -> tuple[np.ndarray, int, int, int, int, int, float, float]:
    """Locate RMS-matched, phase-aligned loop bounds and bake seamless crossfade."""
    n = audio.shape[0]
    mono = audio.mean(axis=1).astype(np.float64)

    s_start = max(0, min(sustain_start, n - 4))
    s_end = max(s_start + 4, min(sustain_end, n))
    span = s_end - s_start

    xfade_len = int(round(loop_xfade_ms * sample_rate / 1000.0))
    xfade_len = max(64, min(xfade_len, span // 4))

    min_loop_len = max(int(round(0.75 * sample_rate)), 3 * xfade_len)
    if min_loop_len >= span:
        min_loop_len = max(2 * xfade_len + 16, span // 2)

    sq = mono * mono
    csum = np.empty(n + 1, dtype=np.float64)
    csum[0] = 0.0
    np.cumsum(sq, out=csum[1:])

    def win_rms(idx: int) -> float:
        return math.sqrt(max(0.0, (csum[idx + xfade_len] - csum[idx]) / xfade_len))

    step = max(64, int(round(0.040 * sample_rate)))
    max_s = s_end - min_loop_len
    s_candidates = list(range(s_start, max(s_start + 1, max_s + 1), step))
    if not s_candidates:
        s_candidates = [s_start]

    all_starts = np.arange(s_start, max(s_start + 1, s_end - xfade_len), step)
    all_rms = np.array([win_rms(int(i)) for i in all_starts], dtype=np.float64)
    median_rms = float(np.median(all_rms)) if all_rms.size else 1e-4
    min_ok_rms = 0.45 * median_rms

    anchors: list[tuple[float, int, int]] = []
    for s in s_candidates:
        rms_a = win_rms(s)
        if rms_a < min_ok_rms:
            continue
        e_min = s + min_loop_len
        for e in range(e_min, s_end + 1, step):
            b_start = e - xfade_len
            if b_start <= s + xfade_len:
                continue
            rms_b = win_rms(b_start)
            if rms_b < min_ok_rms:
                continue
            ratio_err = abs(math.log((rms_a + 1e-9) / (rms_b + 1e-9)))
            body_rms = all_rms[(all_starts >= s) & (all_starts <= b_start)]
            body_cv = (
                float(np.std(body_rms) / (np.mean(body_rms) + 1e-9))
                if body_rms.size >= 3
                else 0.0
            )
            dur_s = (e - s - xfade_len) / sample_rate
            dur_bonus = 0.08 * min(dur_s, 3.0)
            score = ratio_err + 0.35 * body_cv - dur_bonus
            anchors.append((score, s, e))

    if not anchors:
        s0 = s_start
        e0 = min(s_end, max(s0 + 2 * xfade_len + 16, s_end))
        anchors = [(0.0, s0, e0)]

    anchors.sort(key=lambda item: item[0])
    top_anchors = anchors[:48]

    if expected_hz and expected_hz > 40.0:
        period = int(round(sample_rate / expected_hz))
    else:
        f0 = estimate_f0_hz(mono[s_start:s_end], sample_rate)
        period = int(round(sample_rate / f0)) if f0 > 40.0 else int(round(0.005 * sample_rate))
    search_radius = max(16, int(round(1.6 * period)))

    med_slope = float(np.median(np.abs(np.diff(mono[s_start:s_end])))) + 1e-9

    best_obj = -1e9
    best_s = top_anchors[0][1]
    best_e = top_anchors[0][2]
    best_corr = 0.0
    best_rms_ratio = 1.0

    for _, s_anchor, e_anchor in top_anchors:
        a = mono[s_anchor : s_anchor + xfade_len]
        a_norm = a - np.mean(a)
        a_energy = float(np.linalg.norm(a_norm))
        if a_energy < 1e-9:
            continue

        b_center = e_anchor - xfade_len
        b_lo = max(s_anchor + xfade_len + 1, b_center - search_radius)
        b_hi = min(s_end - xfade_len, b_center + search_radius)
        if b_hi <= b_lo:
            continue

        seg = mono[b_lo : b_hi + xfade_len]
        fft_len = 1 << int(math.ceil(math.log2(seg.shape[0] + xfade_len)))
        f_seg = np.fft.rfft(seg, n=fft_len)
        f_a = np.fft.rfft(a_norm, n=fft_len)
        n_lags = b_hi - b_lo + 1
        dots = np.fft.irfft(f_seg * np.conj(f_a), n=fft_len)[:n_lags]

        seg_csum = np.empty(seg.shape[0] + 1, dtype=np.float64)
        seg_csum[0] = 0.0
        np.cumsum(seg * seg, out=seg_csum[1:])
        seg_sum = np.empty(seg.shape[0] + 1, dtype=np.float64)
        seg_sum[0] = 0.0
        np.cumsum(seg, out=seg_sum[1:])

        idx = np.arange(n_lags)
        b_sum = seg_sum[idx + xfade_len] - seg_sum[idx]
        b_sq = seg_csum[idx + xfade_len] - seg_csum[idx]
        b_var = np.maximum(0.0, b_sq - (b_sum * b_sum) / xfade_len)
        b_energy = np.sqrt(b_var)
        corrs = np.where(b_energy > 1e-9, dots / (a_energy * b_energy + 1e-12), 0.0)

        top_k = np.argsort(corrs)[-5:]
        rms_a = win_rms(s_anchor)
        for lag_i in top_k:
            b_pos = b_lo + int(lag_i)
            e_cand = b_pos + xfade_len
            corr = float(corrs[lag_i])
            rms_b = win_rms(b_pos)
            rms_ratio = (rms_a + 1e-9) / (rms_b + 1e-9)
            rms_pen = abs(math.log(rms_ratio))

            slope_a_start = mono[s_anchor + 1] - mono[s_anchor]
            slope_b_start = mono[b_pos + 1] - mono[b_pos]
            slope_pen = abs(slope_a_start - slope_b_start) / (med_slope * 8.0)

            obj = corr - 0.60 * rms_pen - 0.05 * min(slope_pen, 2.0)
            if obj > best_obj:
                best_obj = obj
                best_s = s_anchor
                best_e = e_cand
                best_corr = corr
                best_rms_ratio = rms_ratio

    a_stereo = audio[best_s : best_s + xfade_len].astype(np.float64)
    b_stereo = audio[best_e - xfade_len : best_e].astype(np.float64)

    t = np.linspace(0.0, 1.0, xfade_len + 2, dtype=np.float64)[1:-1]
    w_in = np.sin(0.5 * math.pi * t)
    w_out = np.cos(0.5 * math.pi * t)

    eff_corr = max(0.0, min(1.0, best_corr))
    gain_norm = np.sqrt(1.0 + 2.0 * eff_corr * w_in * w_out)
    w_in_n = (w_in / gain_norm)[:, None]
    w_out_n = (w_out / gain_norm)[:, None]

    xfaded = (w_out_n * b_stereo + w_in_n * a_stereo).astype(np.float32)

    head = audio[: best_e - xfade_len]
    baked = np.ascontiguousarray(np.concatenate([head, xfaded], axis=0), dtype=np.float32)
    baked_loop_start = best_s + xfade_len
    baked_loop_end = baked.shape[0]

    final_corr = _window_correlation(a_stereo.mean(axis=1), b_stereo.mean(axis=1))
    return (
        baked,
        int(baked_loop_start),
        int(baked_loop_end),
        int(best_s),
        int(best_e),
        int(xfade_len),
        float(final_corr),
        float(best_rms_ratio),
    )


@dataclass
class LoopedSample:
    path: Path
    midi: int
    note_name: str
    target_freq_hz: float
    raw_f0_hz: float
    raw_cents_error: float
    raw_h1_vs_h2_db: float
    pitch_ratio_applied: float
    post_f0_hz: float
    post_h1_vs_h2_db: float
    measured_freq_hz: float
    cents_error: float
    orig_sample_rate: int
    sample_rate: int
    orig_rms: float
    orig_peak: float
    orig_dc: float
    gain_applied: float
    raw_duration_s: float
    attack_time_s: float
    sustain_start: int
    sustain_end: int
    src_loop_start: int
    src_loop_end: int
    loop_start: int
    loop_end: int
    loop_xfade_samples: int
    loop_correlation: float
    loop_rms_ratio: float
    rms_after_norm: float
    peak_after_norm: float
    buffer: np.ndarray

    @property
    def loop_period_samples(self) -> int:
        return self.loop_end - self.loop_start

    def to_metadata(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "midi": self.midi,
            "note_name": self.note_name,
            "target_freq_hz": round(self.target_freq_hz, 3),
            "raw_f0_hz": round(self.raw_f0_hz, 3),
            "raw_cents_error": round(self.raw_cents_error, 2),
            "raw_h1_vs_h2_db": round(self.raw_h1_vs_h2_db, 2),
            "pitch_ratio_applied": round(self.pitch_ratio_applied, 6),
            "post_f0_hz": round(self.post_f0_hz, 3),
            "post_h1_vs_h2_db": round(self.post_h1_vs_h2_db, 2),
            "measured_freq_hz": round(self.measured_freq_hz, 3),
            "cents_error": round(self.cents_error, 2),
            "orig_sample_rate": self.orig_sample_rate,
            "sample_rate": self.sample_rate,
            "orig_rms": round(self.orig_rms, 6),
            "orig_peak": round(self.orig_peak, 6),
            "orig_dc": round(self.orig_dc, 8),
            "gain_applied": round(self.gain_applied, 4),
            "raw_duration_s": round(self.raw_duration_s, 4),
            "attack_time_s": round(self.attack_time_s, 4),
            "loop_start": self.loop_start,
            "loop_end": self.loop_end,
            "loop_period_s": round(self.loop_period_samples / self.sample_rate, 4),
            "loop_xfade_ms": round(1000.0 * self.loop_xfade_samples / self.sample_rate, 2),
            "loop_correlation": round(self.loop_correlation, 4),
            "loop_rms_ratio": round(self.loop_rms_ratio, 4),
            "rms_after_norm": round(self.rms_after_norm, 6),
            "peak_after_norm": round(self.peak_after_norm, 6),
        }


@dataclass
class _Voice:
    sample: LoopedSample
    target_midi: int
    pos: float
    rate: float
    mode: str  # "attack" | "sustain" | "fade_out"
    env_pos: int
    env_len: int
    env_gain: float
    fade_start_gain: float
    is_legato_entry: bool = False


class LocalLeadSampler:
    """Stateful streaming sampler with octave-safe pitch matching, sustain leveling, and looping."""

    def __init__(
        self,
        instrument: str = "violin",
        sample_rate: int = 48000,
        target_rms: float = 0.12,
        attack_ms: float = 25.0,
        release_ms: float = 120.0,
        crossfade_ms: float = 35.0,
        loop_xfade_ms: float = 120.0,
        peak_limit: float = 0.95,
        match_target_pitch: bool = True,
        level_sustain: bool = True,
        data_dir: str | Path | None = None,
        trim_silence: bool = True,
    ) -> None:
        self.instrument = instrument
        self.sample_rate = int(sample_rate)
        self.target_rms = float(target_rms)
        self.attack_ms = float(attack_ms)
        self.release_ms = float(release_ms)
        self.crossfade_ms = float(crossfade_ms)
        self.loop_xfade_ms = float(loop_xfade_ms)
        self.peak_limit = float(peak_limit)
        self.match_target_pitch = bool(match_target_pitch)
        self.level_sustain = bool(level_sustain)
        self.trim_silence = bool(trim_silence)

        base_dir = Path(data_dir) if data_dir is not None else DEFAULT_DATA_DIR
        self.instrument_dir = base_dir / instrument
        if not self.instrument_dir.is_dir():
            raise FileNotFoundError(f"Instrument directory not found: {self.instrument_dir}")

        self.samples: dict[int, LoopedSample] = {}
        self._load_all()
        if not self.samples:
            raise ValueError(f"No WAV samples loaded from {self.instrument_dir}")

        self._lock = threading.Lock()
        self._voices: list[_Voice] = []
        self._active_midi: int | None = None
        self._live_stream: Any = None

    def _load_all(self) -> None:
        wav_paths = sorted(self.instrument_dir.glob("*.wav"))
        for wav_path in wav_paths:
            stem = wav_path.stem.strip()
            try:
                target_freq_hz = float(stem)
            except ValueError:
                continue
            midi = int(round(freq_to_midi(target_freq_hz)))
            sample = self._prepare_sample(wav_path, midi, target_freq_hz)
            prev = self.samples.get(midi)
            if prev is None or abs(target_freq_hz - midi_to_freq(midi)) < abs(
                prev.target_freq_hz - midi_to_freq(midi)
            ):
                self.samples[midi] = sample

    def _prepare_sample(
        self,
        path: Path,
        midi: int,
        target_freq_hz: float,
    ) -> LoopedSample:
        orig_sr, raw = load_wav_float32(path)
        raw_duration_s = raw.shape[0] / float(orig_sr)

        orig_dc = float(np.mean(raw))
        orig_rms = float(np.sqrt(np.mean(raw.astype(np.float64) ** 2)))
        orig_peak = float(np.max(np.abs(raw)))

        centered = raw - np.mean(raw, axis=0, keepdims=True)
        audio = resample_audio(centered, orig_sr, self.sample_rate)
        audio = audio - np.mean(audio, axis=0, keepdims=True)

        # Measure raw true F0 with octave-safe detector over wide frequency range
        _, _, raw_sus_start, raw_sus_end = find_onset_and_sustain(audio, self.sample_rate)
        raw_sus_mono = audio[raw_sus_start:raw_sus_end].mean(axis=1)
        raw_f0_hz = estimate_f0_hz(raw_sus_mono, self.sample_rate, fmin=80.0, fmax=4000.0)
        raw_harm_at_target = measure_harmonic_balance(raw_sus_mono, self.sample_rate, target_freq_hz)
        raw_h1_vs_h2_db = float(raw_harm_at_target["h1_vs_h2_db"])
        if raw_f0_hz > 0.0:
            raw_cents_error = 1200.0 * math.log2(raw_f0_hz / target_freq_hz)
        else:
            raw_cents_error = float("nan")

        # Match sample pitch to target_freq_hz using high-precision rational resample_poly
        pitch_ratio_applied = 1.0
        if self.match_target_pitch and raw_f0_hz > 0.0:
            desired_ratio = raw_f0_hz / target_freq_hz
            audio, pitch_ratio_applied = resample_to_ratio(
                audio, desired_ratio, max_denominator=500
            )
            audio = audio - np.mean(audio, axis=0, keepdims=True)

        onset_idx, attack_end_idx, sustain_start, sustain_end = find_onset_and_sustain(
            audio, self.sample_rate
        )
        attack_time_s = max(0.0, (attack_end_idx - onset_idx) / float(self.sample_rate))

        if self.trim_silence and onset_idx > 0:
            audio = np.ascontiguousarray(audio[onset_idx:], dtype=np.float32)
            sustain_start = max(0, sustain_start - onset_idx)
            sustain_end = max(sustain_start + 16, sustain_end - onset_idx)

        # Gently level slow envelope sag inside sustain region to prevent 6s hover droop
        if self.level_sustain:
            audio = level_sustain_envelope(audio, self.sample_rate, sustain_start, sustain_end)

        # Verify post-matching F0 and fundamental harmonic strength with octave-safe detector
        sustain_mono = audio[sustain_start:sustain_end].mean(axis=1)
        post_f0_hz = estimate_f0_hz(sustain_mono, self.sample_rate, fmin=80.0, fmax=4000.0)
        post_harm_at_target = measure_harmonic_balance(
            sustain_mono, self.sample_rate, target_freq_hz
        )
        post_h1_vs_h2_db = float(post_harm_at_target["h1_vs_h2_db"])
        if post_f0_hz > 0.0:
            cents_error = 1200.0 * math.log2(post_f0_hz / target_freq_hz)
        else:
            cents_error = float("nan")

        # RMS-normalize per note with safe peak limiting
        active_rms = float(np.sqrt(np.mean(audio.astype(np.float64) ** 2)))
        peak = float(np.max(np.abs(audio)))
        gain = self.target_rms / active_rms if active_rms > 1e-8 else 1.0
        if peak * gain > self.peak_limit and peak > 1e-8:
            gain = self.peak_limit / peak
        normed = np.ascontiguousarray(audio * gain, dtype=np.float32)

        (
            baked,
            baked_loop_start,
            baked_loop_end,
            src_loop_start,
            src_loop_end,
            xfade_len,
            loop_corr,
            loop_rms_ratio,
        ) = build_seamless_loop(
            normed,
            self.sample_rate,
            sustain_start=sustain_start,
            sustain_end=sustain_end,
            expected_hz=post_f0_hz if post_f0_hz > 0 else target_freq_hz,
            loop_xfade_ms=self.loop_xfade_ms,
        )

        # Ensure sample starts strictly at zero for clean attack
        fade_in_n = min(16, baked.shape[0])
        if fade_in_n > 1:
            ramp = np.linspace(0.0, 1.0, fade_in_n, dtype=np.float32)[:, None]
            baked[:fade_in_n] *= ramp

        rms_after = float(np.sqrt(np.mean(baked.astype(np.float64) ** 2)))
        peak_after = float(np.max(np.abs(baked)))

        return LoopedSample(
            path=path,
            midi=midi,
            note_name=midi_to_note_name(midi),
            target_freq_hz=target_freq_hz,
            raw_f0_hz=raw_f0_hz,
            raw_cents_error=raw_cents_error,
            raw_h1_vs_h2_db=raw_h1_vs_h2_db,
            pitch_ratio_applied=pitch_ratio_applied,
            post_f0_hz=post_f0_hz,
            post_h1_vs_h2_db=post_h1_vs_h2_db,
            measured_freq_hz=post_f0_hz,
            cents_error=cents_error,
            orig_sample_rate=orig_sr,
            sample_rate=self.sample_rate,
            orig_rms=orig_rms,
            orig_peak=orig_peak,
            orig_dc=orig_dc,
            gain_applied=float(gain),
            raw_duration_s=raw_duration_s,
            attack_time_s=attack_time_s,
            sustain_start=sustain_start,
            sustain_end=sustain_end,
            src_loop_start=src_loop_start,
            src_loop_end=src_loop_end,
            loop_start=baked_loop_start,
            loop_end=baked_loop_end,
            loop_xfade_samples=xfade_len,
            loop_correlation=loop_corr,
            loop_rms_ratio=loop_rms_ratio,
            rms_after_norm=rms_after,
            peak_after_norm=peak_after,
            buffer=baked,
        )

    def _resolve_midi(self, midi_or_name: int | str | float) -> int:
        if isinstance(midi_or_name, str):
            stripped = midi_or_name.strip()
            try:
                return note_name_to_midi(stripped)
            except ValueError:
                return int(round(freq_to_midi(float(stripped))))
        if isinstance(midi_or_name, (int, np.integer)):
            return int(midi_or_name)
        return int(round(freq_to_midi(float(midi_or_name))))

    def _select_sample_for_midi(self, midi: int) -> tuple[LoopedSample, float]:
        if midi in self.samples:
            return self.samples[midi], 1.0
        nearest = min(self.samples.keys(), key=lambda m: abs(m - midi))
        sample = self.samples[nearest]
        rate = 2.0 ** ((midi - nearest) / 12.0)
        return sample, float(rate)

    def available_notes(self) -> list[str]:
        return [self.samples[m].note_name for m in sorted(self.samples.keys())]

    def get_sample(self, midi_or_name: int | str | float) -> LoopedSample:
        midi = self._resolve_midi(midi_or_name)
        if midi in self.samples:
            return self.samples[midi]
        raise KeyError(
            f"No exact sample loaded for {midi_or_name!r} (MIDI {midi}). "
            f"Available: {self.available_notes()}"
        )

    def metadata(self) -> list[dict[str, Any]]:
        return [self.samples[m].to_metadata() for m in sorted(self.samples.keys())]

    @property
    def is_playing(self) -> bool:
        with self._lock:
            return self._active_midi is not None

    @property
    def current_midi(self) -> int | None:
        with self._lock:
            return self._active_midi

    @property
    def current_note(self) -> str | None:
        with self._lock:
            if self._active_midi is None:
                return None
            return midi_to_note_name(self._active_midi)

    def note_on(self, midi_or_name: int | str | float) -> None:
        midi = self._resolve_midi(midi_or_name)
        sample, rate = self._select_sample_for_midi(midi)
        with self._lock:
            if self._active_midi == midi and any(
                v.target_midi == midi and v.mode != "fade_out" for v in self._voices
            ):
                return

            has_sounding_voice = any(v.mode != "fade_out" or v.env_gain > 1e-4 for v in self._voices)
            xfade_len = max(1, int(round(self.crossfade_ms * self.sample_rate / 1000.0)))
            attack_len = max(1, int(round(self.attack_ms * self.sample_rate / 1000.0)))

            for voice in self._voices:
                if voice.mode != "fade_out":
                    voice.mode = "fade_out"
                    voice.env_pos = 0
                    voice.env_len = xfade_len
                    voice.fade_start_gain = voice.env_gain

            start_pos = 0.0
            if has_sounding_voice:
                entry_offset = min(
                    int(round(0.10 * self.sample_rate)),
                    max(0, sample.loop_start // 2),
                )
                start_pos = float(entry_offset)

            new_voice = _Voice(
                sample=sample,
                target_midi=midi,
                pos=start_pos,
                rate=rate,
                mode="attack",
                env_pos=0,
                env_len=xfade_len if has_sounding_voice else attack_len,
                env_gain=0.0,
                fade_start_gain=0.0,
                is_legato_entry=has_sounding_voice,
            )
            self._voices.append(new_voice)
            self._active_midi = midi

    def note_off(self) -> None:
        release_len = max(1, int(round(self.release_ms * self.sample_rate / 1000.0)))
        with self._lock:
            self._active_midi = None
            for voice in self._voices:
                if voice.mode != "fade_out":
                    voice.mode = "fade_out"
                    voice.env_pos = 0
                    voice.env_len = release_len
                    voice.fade_start_gain = voice.env_gain

    def reset(self) -> None:
        with self._lock:
            self._voices.clear()
            self._active_midi = None

    def _render_voice(self, voice: _Voice, n_samples: int) -> tuple[np.ndarray, bool]:
        buf = voice.sample.buffer
        loop_start = voice.sample.loop_start
        loop_end = voice.sample.loop_end
        loop_len = loop_end - loop_start

        if abs(voice.rate - 1.0) < 1e-9:
            idx = np.empty(n_samples, dtype=np.int64)
            cur = int(round(voice.pos))
            written = 0
            while written < n_samples:
                if cur >= loop_end:
                    cur = loop_start + ((cur - loop_start) % loop_len)
                avail = loop_end - cur
                take = min(avail, n_samples - written)
                idx[written : written + take] = np.arange(cur, cur + take, dtype=np.int64)
                cur += take
                written += take
            if cur >= loop_end:
                cur = loop_start + ((cur - loop_start) % loop_len)
            voice.pos = float(cur)
            audio = buf[idx].astype(np.float32, copy=True)
        else:
            positions = voice.pos + voice.rate * np.arange(n_samples, dtype=np.float64)
            next_pos = voice.pos + voice.rate * n_samples
            over = positions >= loop_end
            if np.any(over):
                positions = np.where(
                    over,
                    loop_start + np.mod(positions - loop_start, loop_len),
                    positions,
                )
            if next_pos >= loop_end:
                next_pos = loop_start + ((next_pos - loop_start) % loop_len)
            voice.pos = float(next_pos)
            i0 = np.floor(positions).astype(np.int64)
            frac = (positions - i0).astype(np.float32)[:, None]
            i1 = i0 + 1
            wrap_mask = i1 >= loop_end
            if np.any(wrap_mask):
                i1 = np.where(wrap_mask, loop_start + ((i1 - loop_start) % loop_len), i1)
            audio = (1.0 - frac) * buf[i0] + frac * buf[i1]

        gains = np.ones(n_samples, dtype=np.float32)
        finished = False
        if voice.mode == "attack":
            rem = max(0, voice.env_len - voice.env_pos)
            take = min(n_samples, rem)
            if take > 0:
                t = (
                    np.arange(voice.env_pos, voice.env_pos + take, dtype=np.float64) + 1.0
                ) / voice.env_len
                gains[:take] = np.sin(0.5 * math.pi * np.clip(t, 0.0, 1.0)).astype(np.float32)
                voice.env_pos += take
            if voice.env_pos >= voice.env_len:
                voice.mode = "sustain"
                voice.env_gain = 1.0
            else:
                voice.env_gain = float(gains[take - 1]) if take > 0 else voice.env_gain
        elif voice.mode == "sustain":
            voice.env_gain = 1.0
        elif voice.mode == "fade_out":
            rem = max(0, voice.env_len - voice.env_pos)
            take = min(n_samples, rem)
            if take > 0:
                t = (
                    np.arange(voice.env_pos, voice.env_pos + take, dtype=np.float64) + 1.0
                ) / voice.env_len
                gains[:take] = (
                    voice.fade_start_gain * np.cos(0.5 * math.pi * np.clip(t, 0.0, 1.0))
                ).astype(np.float32)
                voice.env_pos += take
            if take < n_samples:
                gains[take:] = 0.0
            if voice.env_pos >= voice.env_len:
                voice.env_gain = 0.0
                finished = True
            else:
                voice.env_gain = float(gains[take - 1]) if take > 0 else 0.0

        audio *= gains[:, None]
        return audio, finished

    def render_block(self, n_samples: int) -> np.ndarray:
        """Render ``n_samples`` stereo float32 frames."""
        n = int(n_samples)
        if n <= 0:
            return np.zeros((0, 2), dtype=np.float32)

        out = np.zeros((n, 2), dtype=np.float32)
        with self._lock:
            if not self._voices:
                return out
            survivors: list[_Voice] = []
            for voice in self._voices:
                chunk, finished = self._render_voice(voice, n)
                out += chunk
                if not finished:
                    survivors.append(voice)
            self._voices = survivors

        peak = float(np.max(np.abs(out)))
        if peak > 0.99:
            out *= 0.99 / peak
        return out

    def play_live(
        self,
        blocksize: int = 512,
        device: int | str | None = None,
    ) -> Any:
        """Start an optional live ``sounddevice.OutputStream`` backed by ``render_block``."""
        import sounddevice as sd

        self.stop_live()

        def _callback(outdata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
            outdata[:] = self.render_block(frames)

        stream = sd.OutputStream(
            samplerate=self.sample_rate,
            channels=2,
            dtype="float32",
            blocksize=blocksize,
            device=device,
            callback=_callback,
        )
        stream.start()
        self._live_stream = stream
        return stream

    def stop_live(self) -> None:
        if self._live_stream is not None:
            try:
                self._live_stream.stop()
                self._live_stream.close()
            finally:
                self._live_stream = None

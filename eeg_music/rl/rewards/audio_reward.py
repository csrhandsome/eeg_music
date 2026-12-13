"""Three-timescale acoustic reward evaluator for latent-space music steering.

Implements the reward design in `docs/latent_steering_reward.md`:
1. Short-window (20-400 ms) seam discontinuity S_b: click, level, log-Mel spec, chroma harm.
2. Mid-window (8 s, 1 s slices) dual inverted-U evolution F_t: d_z, d_a, oscillation B_t, stasis H_t.
3. Long-window (24 s, 2 s stride) prompt alignment P_t via frozen audio encoder (masked if absent).
4. CFG change-rate penalty C_t and silence/clipping/NaN fault indicator Q_t.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Callable

import numpy as np
from scipy.fft import dct

EPS = 1e-8


def _to_channels(pcm: np.ndarray) -> np.ndarray:
    """Normalize waveform shape to (N, C) float32."""
    arr = np.asarray(pcm, dtype=np.float32)
    if arr.ndim == 1:
        return arr[:, None]
    if arr.ndim == 2:
        return arr
    raise ValueError(f"Expected 1D or 2D PCM array, got shape {arr.shape}")


def _to_mono(pcm: np.ndarray) -> np.ndarray:
    arr = np.asarray(pcm, dtype=np.float32)
    if arr.ndim == 1:
        return arr
    if arr.ndim == 2:
        return arr.mean(axis=1)
    raise ValueError(f"Expected 1D or 2D PCM array, got shape {arr.shape}")


def _hz_to_mel(hz: np.ndarray) -> np.ndarray:
    return 2595.0 * np.log10(1.0 + hz / 700.0)


def _mel_to_hz(mel: np.ndarray) -> np.ndarray:
    return 700.0 * (10.0 ** (mel / 2595.0) - 1.0)


def _mel_filterbank(
    sample_rate: int,
    n_fft: int,
    n_mels: int = 64,
    fmin: float = 20.0,
    fmax: float | None = None,
) -> np.ndarray:
    fmax_val = float(fmax if fmax is not None else sample_rate * 0.5)
    n_freqs = n_fft // 2 + 1
    fft_freqs = np.linspace(0.0, sample_rate * 0.5, n_freqs)
    mel_points = np.linspace(_hz_to_mel(np.array(fmin)), _hz_to_mel(np.array(fmax_val)), n_mels + 2)
    hz_points = _mel_to_hz(mel_points)

    fb = np.zeros((n_mels, n_freqs), dtype=np.float32)
    for m in range(n_mels):
        f_left, f_center, f_right = hz_points[m], hz_points[m + 1], hz_points[m + 2]
        if f_center > f_left:
            up = (fft_freqs - f_left) / (f_center - f_left)
            fb[m] = np.maximum(fb[m], np.minimum(up, 1.0))
        if f_right > f_center:
            down = (f_right - fft_freqs) / (f_right - f_center)
            mask = (fft_freqs >= f_center) & (fft_freqs <= f_right)
            fb[m, mask] = np.maximum(0.0, down[mask])
        fb[m, (fft_freqs < f_left) | (fft_freqs > f_right)] = 0.0
    # Slaney-style area normalization
    enorm = 2.0 / np.maximum(hz_points[2 : n_mels + 2] - hz_points[:n_mels], EPS)
    fb *= enorm[:, None]
    return fb


_MEL_FB_CACHE: dict[tuple[int, int, int], np.ndarray] = {}


def _get_mel_fb(sample_rate: int, n_fft: int, n_mels: int = 64) -> np.ndarray:
    key = (sample_rate, n_fft, n_mels)
    fb = _MEL_FB_CACHE.get(key)
    if fb is None:
        fb = _mel_filterbank(sample_rate, n_fft, n_mels=n_mels)
        _MEL_FB_CACHE[key] = fb
    return fb


def _stft_power(mono: np.ndarray, n_fft: int = 1024, hop: int = 256) -> np.ndarray:
    if len(mono) < n_fft:
        padded = np.zeros(n_fft, dtype=np.float32)
        padded[: len(mono)] = mono
        frames = padded[None, :]
    else:
        n_frames = 1 + (len(mono) - n_fft) // hop
        idx = np.arange(n_fft)[None, :] + np.arange(n_frames)[:, None] * hop
        frames = mono[idx]
    window = np.hanning(n_fft).astype(np.float32)
    spec = np.fft.rfft(frames * window[None, :], axis=1)
    return (spec.real ** 2 + spec.imag ** 2).astype(np.float32)


def _compute_log_mel(mono: np.ndarray, sample_rate: int, n_mels: int = 64, n_fft: int = 1024) -> np.ndarray:
    power = _stft_power(mono, n_fft=n_fft, hop=max(n_fft // 4, 64))
    fb = _get_mel_fb(sample_rate, n_fft, n_mels=n_mels)
    mel_energy = power @ fb.T
    return np.log(np.maximum(mel_energy, 1e-7)).astype(np.float32)


def _compute_chroma(mono: np.ndarray, sample_rate: int, n_fft: int = 2048) -> tuple[np.ndarray, float]:
    """Compute mean 12-bin chroma vector and a tonality confidence score in [0, 1]."""
    power = _stft_power(mono, n_fft=n_fft, hop=max(n_fft // 4, 128))
    freqs = np.fft.rfftfreq(n_fft, d=1.0 / sample_rate)
    valid = (freqs >= 55.0) & (freqs <= 4000.0)
    if not np.any(valid):
        return np.zeros(12, dtype=np.float32), 0.0

    p_valid = power[:, valid]
    f_valid = freqs[valid]

    # Spectral flatness as tonality indicator (low flatness -> tonal)
    geo_mean = np.exp(np.mean(np.log(np.maximum(p_valid, 1e-12)), axis=1))
    arith_mean = np.mean(p_valid, axis=1) + 1e-12
    flatness = float(np.median(geo_mean / arith_mean))
    tonality = float(np.clip(1.0 - flatness * 2.5, 0.0, 1.0))

    midi = 69.0 + 12.0 * np.log2(f_valid / 440.0)
    pitch_class = np.mod(np.round(midi).astype(int), 12)
    mean_pow = np.mean(p_valid, axis=0)
    chroma = np.zeros(12, dtype=np.float32)
    for pc in range(12):
        chroma[pc] = float(np.sum(mean_pow[pitch_class == pc]))
    norm = float(np.linalg.norm(chroma))
    if norm > EPS:
        chroma /= norm
    else:
        tonality = 0.0
    return chroma, tonality


def extract_timbre_features(mono: np.ndarray, sample_rate: int = 48000) -> np.ndarray:
    """Extract gain-normalized 1s timbre vector: log-Mel(64) + MFCC(1-12) + spectral centroid."""
    x = np.asarray(mono, dtype=np.float32)
    rms = float(np.sqrt(np.mean(x ** 2) + 1e-12))
    if rms > 1e-5:
        x = x / rms
    log_mel = _compute_log_mel(x, sample_rate=sample_rate, n_mels=64, n_fft=1024)
    mel_mean = np.mean(log_mel, axis=0)
    mfcc_all = dct(mel_mean, type=2, norm="ortho")
    mfcc_1_12 = mfcc_all[1:13].astype(np.float32)

    power = _stft_power(x, n_fft=1024, hop=256)
    freqs = np.fft.rfftfreq(1024, d=1.0 / sample_rate)
    pow_sum = np.sum(power, axis=1) + 1e-12
    centroid_hz = np.sum(power * freqs[None, :], axis=1) / pow_sum
    centroid_norm = float(np.mean(centroid_hz) / (sample_rate * 0.5))

    return np.concatenate([mel_mean, mfcc_1_12, np.array([centroid_norm], dtype=np.float32)]).astype(
        np.float32
    )


@dataclass
class SeamQuantiles:
    """Q75 / Q95 calibration thresholds for short-window seam metrics."""

    click_q75: float = 1.2
    click_q95: float = 3.5
    level_q75: float = 1.5
    level_q95: float = 6.0
    spec_q75: float = 0.6
    spec_q95: float = 1.8
    harm_q75: float = 0.15
    harm_q95: float = 0.55


@dataclass
class AudioRewardConfig:
    sample_rate: int = 48000
    # Short-window seam weights
    w_click: float = 0.20
    w_level: float = 0.20
    w_spec: float = 0.40
    w_harm: float = 0.20
    seam_quantiles: SeamQuantiles = field(default_factory=SeamQuantiles)
    tonality_threshold: float = 0.25
    silence_dbfs_threshold: float = -60.0

    # Mid-window (8s) evolution parameters
    mid_window_sec: float = 8.0
    slice_sec: float = 1.0
    delta_z: float = 0.25
    delta_a: float = 1.20
    mode: str = "normal"  # "normal", "hold", "loop"

    # Long-window (24s) prompt alignment parameters
    long_window_sec: float = 24.0
    align_stride_sec: float = 2.0
    a_floor: float = 0.25
    a_scale: float = 0.15

    # CFG rate & fault parameters
    musiccoca_cfg_max_rate: float = 0.5
    audio_cfg_max_rate: float = 0.3
    audio_cfg_active: bool = True
    silence_fault_sec: float = 2.0
    clip_sample_threshold: float = 0.999
    clip_ratio_threshold: float = 0.01

    # Low-level composite reward weights
    coef_seam: float = 1.0
    coef_flow: float = 0.8
    coef_prompt: float = 0.4
    coef_cfg: float = 0.05
    coef_fault: float = 2.0


@dataclass
class AudioStepMetrics:
    reward: float
    seam: float
    flow: float
    prompt_align: float
    cfg_penalty: float
    fault: float
    # Raw diagnostics
    seam_valid: bool
    raw_click: float
    raw_level: float
    raw_spec: float
    raw_harm: float
    harm_valid: bool
    d_z: float
    d_a: float
    direction_eff: float
    oscillation_b: float
    stasis_h: float
    flow_valid: bool
    prompt_align_valid: bool
    z_prompt_cos_proxy: float
    clipping_ratio: float
    is_silent: bool
    dt_sec: float


def compute_seam_metrics(
    prev_pcm: np.ndarray,
    curr_pcm: np.ndarray,
    sample_rate: int,
    cfg: AudioRewardConfig,
) -> tuple[float, dict[str, float], bool]:
    """Compute short-window seam penalty S_b and raw components across boundary."""
    prev_ch = _to_channels(prev_pcm)
    curr_ch = _to_channels(curr_pcm)
    if len(prev_ch) == 0 or len(curr_ch) == 0:
        return 0.0, {"click": 0.0, "level": 0.0, "spec": 0.0, "harm": 0.0}, False

    n_ch = min(prev_ch.shape[1], curr_ch.shape[1])
    n_20ms = max(int(0.02 * sample_rate), 16)
    n_50ms = max(int(0.05 * sample_rate), 32)
    n_100ms = max(int(0.10 * sample_rate), 64)
    n_400ms = max(int(0.40 * sample_rate), 128)
    silence_rms = 10.0 ** (cfg.silence_dbfs_threshold / 20.0)

    clicks, levels, specs = [], [], []
    for c in range(n_ch):
        p = prev_ch[:, c]
        q = curr_ch[:, c]

        # 1. Click: boundary first-order diff / P95 of nearby 20 ms diffs
        p_near = p[-min(len(p), n_20ms) :]
        q_near = q[: min(len(q), n_20ms)]
        near_diffs = np.concatenate([np.abs(np.diff(p_near)), np.abs(np.diff(q_near))])
        p95_diff = float(np.percentile(near_diffs, 95)) if len(near_diffs) > 0 else 0.0
        boundary_diff = float(abs(q[0] - p[-1]))
        clicks.append(boundary_diff / (p95_diff + 1e-4))

        # 2. Level: 50 ms RMS dB difference
        p_50 = p[-min(len(p), n_50ms) :]
        q_50 = q[: min(len(q), n_50ms)]
        rms_p = max(float(np.sqrt(np.mean(p_50 ** 2))), 1e-5)
        rms_q = max(float(np.sqrt(np.mean(q_50 ** 2))), 1e-5)
        db_p = 20.0 * np.log10(rms_p)
        db_q = 20.0 * np.log10(rms_q)
        levels.append(abs(db_q - db_p))

        # 3. Spec: 100 ms 64-band log-Mel mean absolute difference
        p_100 = p[-min(len(p), n_100ms) :]
        q_100 = q[: min(len(q), n_100ms)]
        mel_p = np.mean(_compute_log_mel(p_100, sample_rate=sample_rate), axis=0)
        mel_q = np.mean(_compute_log_mel(q_100, sample_rate=sample_rate), axis=0)
        specs.append(float(np.mean(np.abs(mel_q - mel_p))))

    raw_click = float(np.mean(clicks))
    raw_level = float(np.mean(levels))
    raw_spec = float(np.mean(specs))

    # 4. Harm: 400 ms chroma cosine distance (mono, masked when atonal or silent)
    p_400 = _to_mono(prev_ch)[-min(len(prev_ch), n_400ms) :]
    q_400 = _to_mono(curr_ch)[: min(len(curr_ch), n_400ms)]
    rms_400_p = float(np.sqrt(np.mean(p_400 ** 2) + 1e-12))
    rms_400_q = float(np.sqrt(np.mean(q_400 ** 2) + 1e-12))
    harm_valid = (
        len(p_400) >= n_50ms
        and len(q_400) >= n_50ms
        and rms_400_p > silence_rms
        and rms_400_q > silence_rms
    )
    raw_harm = 0.0
    if harm_valid:
        chroma_p, ton_p = _compute_chroma(p_400, sample_rate=sample_rate)
        chroma_q, ton_q = _compute_chroma(q_400, sample_rate=sample_rate)
        if min(ton_p, ton_q) < cfg.tonality_threshold:
            harm_valid = False
        else:
            raw_harm = float(1.0 - np.clip(np.dot(chroma_p, chroma_q), -1.0, 1.0))

    qt = cfg.seam_quantiles

    def _excess(val: float, q75: float, q95: float) -> float:
        return float(np.clip((val - q75) / max(q95 - q75, EPS), 0.0, 2.0))

    ex_click = _excess(raw_click, qt.click_q75, qt.click_q95)
    ex_level = _excess(raw_level, qt.level_q75, qt.level_q95)
    ex_spec = _excess(raw_spec, qt.spec_q75, qt.spec_q95)
    ex_harm = _excess(raw_harm, qt.harm_q75, qt.harm_q95) if harm_valid else 0.0

    # Mask spec when both sides are essentially silent
    spec_valid = max(rms_400_p, rms_400_q) > silence_rms
    weights = [
        (cfg.w_click, ex_click, True),
        (cfg.w_level, ex_level, True),
        (cfg.w_spec, ex_spec, spec_valid),
        (cfg.w_harm, ex_harm, harm_valid),
    ]
    w_sum = sum(w for w, _, valid in weights if valid)
    s_b = sum(w * ex for w, ex, valid in weights if valid) / w_sum if w_sum > 0 else 0.0

    return float(s_b), {
        "click": raw_click,
        "level": raw_level,
        "spec": raw_spec,
        "harm": raw_harm,
        "harm_valid": float(harm_valid),
    }, True


class AudioRewardEvaluator:
    """Stateful 3-timescale reward evaluator and trajectory metrics tracker."""

    def __init__(
        self,
        config: AudioRewardConfig | None = None,
        audio_embedder: Callable[[np.ndarray, int], np.ndarray | None] | None = None,
    ) -> None:
        self.cfg = config or AudioRewardConfig()
        self.audio_embedder = audio_embedder
        self.reset()

    def reset(self, prompt_emb: np.ndarray | None = None) -> None:
        self._prev_pcm: np.ndarray | None = None
        self._prev_musiccoca_cfg: float | None = None
        self._prev_audio_cfg: float | None = None
        self._prev_prompt_emb: np.ndarray | None = (
            prompt_emb.copy() if prompt_emb is not None else None
        )

        # 1s slice accumulation buffer
        self._slice_pcm_buf: list[np.ndarray] = []
        self._slice_samples: int = 0
        self._slice_z_buf: list[np.ndarray] = []
        self._mid_slices: deque[tuple[np.ndarray, np.ndarray]] = deque()

        # 2s alignment buffer
        self._align_pcm_buf: list[np.ndarray] = []
        self._align_samples: int = 0
        self._align_scores: deque[float] = deque()

        # Continuous silence tracker
        self._silent_sec: float = 0.0

        # Trajectory logs for summary metrics
        self._step_history: list[AudioStepMetrics] = []
        self._last_f: float = 0.0
        self._last_d_z: float = 0.0
        self._last_d_a: float = 0.0
        self._last_eff: float = 1.0
        self._last_b: float = 0.0
        self._last_h: float = 0.0
        self._last_flow_valid: bool = False
        self._last_p: float = 0.0
        self._last_p_valid: bool = False

    def reset_prompt_window(self) -> None:
        self._align_pcm_buf.clear()
        self._align_samples = 0
        self._align_scores.clear()
        self._last_p = 0.0
        self._last_p_valid = False

    def _compute_mid_window(self) -> tuple[float, float, float, float, float, float, bool]:
        if len(self._mid_slices) < 2:
            return 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, False

        zs = [item[0] for item in self._mid_slices]
        fs = [item[1] for item in self._mid_slices]
        elapsed = (len(self._mid_slices) - 1) * self.cfg.slice_sec

        step_norms = [float(np.linalg.norm(zs[i] - zs[i - 1])) for i in range(1, len(zs))]
        path_len = float(sum(step_norms))
        d_z = path_len / max(elapsed, EPS)
        net_disp = float(np.linalg.norm(zs[-1] - zs[0]))
        eff = net_disp / (path_len + EPS)

        feat_rms = [
            float(np.sqrt(np.mean((fs[i] - fs[i - 1]) ** 2))) for i in range(1, len(fs))
        ]
        d_a = float(np.median(feat_rms))

        dz_star = max(self.cfg.delta_z, EPS)
        da_star = max(self.cfg.delta_a, EPS)

        if self.cfg.mode == "hold":
            u_z = -min(4.0, (d_z / dz_star) ** 2)
            u_a = -min(4.0, (d_a / da_star) ** 2)
            b_t = 0.0
            h_t = 0.0
        else:
            u_z = -min(4.0, ((d_z - dz_star) / dz_star) ** 2)
            u_a = -min(4.0, ((d_a - da_star) / da_star) ** 2)
            if self.cfg.mode == "loop":
                b_t = 0.0
            else:
                b_t = max(0.0, 0.25 - eff) / 0.25 * min(1.0, d_z / dz_star)
            h_t = float(np.clip(1.0 - d_a / (0.3 * da_star), 0.0, 1.0))

        f_t = 0.35 * u_z + 0.65 * u_a - 0.30 * b_t - 0.40 * h_t
        return float(f_t), float(d_z), float(d_a), float(eff), float(b_t), float(h_t), True

    def step(
        self,
        pcm: np.ndarray,
        z_curr: np.ndarray,
        musiccoca_cfg: float,
        audio_cfg: float,
        prompt_emb: np.ndarray | None = None,
        sample_rate: int | None = None,
    ) -> AudioStepMetrics:
        sr = int(sample_rate or self.cfg.sample_rate)
        arr = np.asarray(pcm, dtype=np.float32)

        # Prompt change detection
        if prompt_emb is not None and self._prev_prompt_emb is not None:
            cos_p = float(
                np.dot(prompt_emb, self._prev_prompt_emb)
                / (
                    max(float(np.linalg.norm(prompt_emb)), EPS)
                    * max(float(np.linalg.norm(self._prev_prompt_emb)), EPS)
                )
            )
            if cos_p < 0.995:
                self.reset_prompt_window()
        if prompt_emb is not None:
            self._prev_prompt_emb = prompt_emb.copy()

        # Check finiteness & clipping
        is_finite = bool(np.isfinite(arr).all())
        if not is_finite or arr.size == 0:
            n_samples = len(arr) if arr.ndim >= 1 else 0
            dt_sec = n_samples / max(sr, 1)
            metrics = AudioStepMetrics(
                reward=-self.cfg.coef_fault * 1.0,
                seam=0.0,
                flow=0.0,
                prompt_align=0.0,
                cfg_penalty=0.0,
                fault=1.0,
                seam_valid=False,
                raw_click=0.0,
                raw_level=0.0,
                raw_spec=0.0,
                raw_harm=0.0,
                harm_valid=False,
                d_z=self._last_d_z,
                d_a=self._last_d_a,
                direction_eff=self._last_eff,
                oscillation_b=self._last_b,
                stasis_h=self._last_h,
                flow_valid=False,
                prompt_align_valid=False,
                z_prompt_cos_proxy=0.0,
                clipping_ratio=1.0 if not is_finite else 0.0,
                is_silent=False,
                dt_sec=dt_sec,
            )
            self._step_history.append(metrics)
            return metrics

        mono = _to_mono(arr)
        dt_sec = len(mono) / max(sr, 1)
        rms = float(np.sqrt(np.mean(mono ** 2) + 1e-12))
        silence_rms = 10.0 ** (self.cfg.silence_dbfs_threshold / 20.0)
        is_silent = rms < silence_rms
        if is_silent:
            self._silent_sec += dt_sec
        else:
            self._silent_sec = 0.0

        clip_ratio = float(np.mean(np.abs(arr) >= self.cfg.clip_sample_threshold))
        fault = 1.0 if (
            self._silent_sec > self.cfg.silence_fault_sec
            or clip_ratio > self.cfg.clip_ratio_threshold
        ) else 0.0

        # 1. Short-window seam S_b
        if self._prev_pcm is not None:
            s_b, raw_seam, seam_valid = compute_seam_metrics(
                self._prev_pcm, arr, sample_rate=sr, cfg=self.cfg
            )
        else:
            s_b, raw_seam, seam_valid = (
                0.0,
                {"click": 0.0, "level": 0.0, "spec": 0.0, "harm": 0.0, "harm_valid": 0.0},
                False,
            )
        self._prev_pcm = arr.copy()

        # 2. Mid-window (8s, 1s non-overlapping slices)
        slice_target = max(int(round(self.cfg.slice_sec * sr)), 1)
        self._slice_pcm_buf.append(mono)
        self._slice_samples += len(mono)
        self._slice_z_buf.append(np.asarray(z_curr, dtype=np.float32))

        if self._slice_samples >= slice_target:
            concat_pcm = np.concatenate(self._slice_pcm_buf)
            slice_pcm = concat_pcm[:slice_target]
            remainder = concat_pcm[slice_target:]
            self._slice_pcm_buf = [remainder] if len(remainder) > 0 else []
            self._slice_samples = len(remainder)

            z_slice = self._slice_z_buf[-1]
            self._slice_z_buf.clear()

            f_slice = extract_timbre_features(slice_pcm, sample_rate=sr)
            self._mid_slices.append((z_slice, f_slice))
            max_slices = max(int(round(self.cfg.mid_window_sec / self.cfg.slice_sec)), 2)
            while len(self._mid_slices) > max_slices:
                self._mid_slices.popleft()

            (
                self._last_f,
                self._last_d_z,
                self._last_d_a,
                self._last_eff,
                self._last_b,
                self._last_h,
                self._last_flow_valid,
            ) = self._compute_mid_window()

        # 3. Long-window prompt alignment P_t
        z_prompt_cos = 0.0
        if prompt_emb is not None:
            na = float(np.linalg.norm(z_curr))
            nb = float(np.linalg.norm(prompt_emb))
            if na > EPS and nb > EPS:
                z_prompt_cos = float(np.dot(z_curr, prompt_emb) / (na * nb))

        align_target = max(int(round(self.cfg.align_stride_sec * sr)), 1)
        self._align_pcm_buf.append(mono)
        self._align_samples += len(mono)
        if self._align_samples >= align_target:
            concat_align = np.concatenate(self._align_pcm_buf)
            win_pcm = concat_align[:align_target]
            rem_align = concat_align[align_target:]
            self._align_pcm_buf = [rem_align] if len(rem_align) > 0 else []
            self._align_samples = len(rem_align)

            if self.audio_embedder is not None and prompt_emb is not None:
                aud_emb = self.audio_embedder(win_pcm, sr)
                if aud_emb is not None and float(np.linalg.norm(aud_emb)) > EPS:
                    p_norm = max(float(np.linalg.norm(prompt_emb)), EPS)
                    a_i = float(
                        np.dot(aud_emb, prompt_emb)
                        / (float(np.linalg.norm(aud_emb)) * p_norm)
                    )
                    self._align_scores.append(a_i)
                    max_align = max(
                        int(round(self.cfg.long_window_sec / self.cfg.align_stride_sec)), 1
                    )
                    while len(self._align_scores) > max_align:
                        self._align_scores.popleft()
                    mean_a = float(np.mean(self._align_scores))
                    self._last_p = -float(
                        np.clip(
                            (self.cfg.a_floor - mean_a) / max(self.cfg.a_scale, EPS),
                            0.0,
                            2.0,
                        )
                    )
                    self._last_p_valid = True

        # 4. CFG rate penalty C_t
        if self._prev_musiccoca_cfg is not None and dt_sec > EPS:
            dm = abs(musiccoca_cfg - self._prev_musiccoca_cfg) / dt_sec
            norm_dm = dm / max(self.cfg.musiccoca_cfg_max_rate, EPS)
            if self.cfg.audio_cfg_active and self._prev_audio_cfg is not None:
                da = abs(audio_cfg - self._prev_audio_cfg) / dt_sec
                norm_da = da / max(self.cfg.audio_cfg_max_rate, EPS)
                c_t = 0.5 * (norm_dm ** 2 + norm_da ** 2)
            else:
                c_t = norm_dm ** 2
        else:
            c_t = 0.0
        self._prev_musiccoca_cfg = float(musiccoca_cfg)
        self._prev_audio_cfg = float(audio_cfg)

        f_val = self._last_f if self._last_flow_valid else 0.0
        p_val = self._last_p if self._last_p_valid else 0.0
        r_low = (
            -self.cfg.coef_seam * s_b
            + self.cfg.coef_flow * f_val
            + self.cfg.coef_prompt * p_val
            - self.cfg.coef_cfg * c_t
            - self.cfg.coef_fault * fault
        )

        metrics = AudioStepMetrics(
            reward=float(r_low),
            seam=float(s_b),
            flow=float(f_val),
            prompt_align=float(p_val),
            cfg_penalty=float(c_t),
            fault=float(fault),
            seam_valid=seam_valid,
            raw_click=float(raw_seam["click"]),
            raw_level=float(raw_seam["level"]),
            raw_spec=float(raw_seam["spec"]),
            raw_harm=float(raw_seam["harm"]),
            harm_valid=bool(raw_seam["harm_valid"]),
            d_z=float(self._last_d_z),
            d_a=float(self._last_d_a),
            direction_eff=float(self._last_eff),
            oscillation_b=float(self._last_b),
            stasis_h=float(self._last_h),
            flow_valid=self._last_flow_valid,
            prompt_align_valid=self._last_p_valid,
            z_prompt_cos_proxy=float(z_prompt_cos),
            clipping_ratio=float(clip_ratio),
            is_silent=is_silent,
            dt_sec=float(dt_sec),
        )
        self._step_history.append(metrics)
        return metrics

    def summarize_trajectory(self) -> dict[str, float]:
        """Compute trajectory-level evaluation metrics per Section 5.3."""
        if not self._step_history:
            return {}

        seams = [m.seam for m in self._step_history if m.seam_valid]
        flow_steps = [m for m in self._step_history if m.flow_valid]
        total_dt = sum(m.dt_sec for m in self._step_history)

        static_dt = sum(
            m.dt_sec for m in flow_steps if m.d_a < 0.3 * self.cfg.delta_a
        )
        flow_dt = sum(m.dt_sec for m in flow_steps)

        osc_steps = [
            m
            for m in flow_steps
            if m.d_z >= 0.5 * self.cfg.delta_z and m.direction_eff < 0.25
        ]
        in_range_steps = [
            m
            for m in flow_steps
            if (0.5 * self.cfg.delta_z <= m.d_z <= 1.5 * self.cfg.delta_z)
            and (0.5 * self.cfg.delta_a <= m.d_a <= 1.5 * self.cfg.delta_a)
        ]

        return {
            "mean_reward": float(np.mean([m.reward for m in self._step_history])),
            "seam_p95": float(np.percentile(seams, 95)) if seams else 0.0,
            "seam_mean": float(np.mean(seams)) if seams else 0.0,
            "static_ratio": float(static_dt / flow_dt) if flow_dt > 0 else 0.0,
            "oscillation_ratio": float(len(osc_steps) / len(flow_steps)) if flow_steps else 0.0,
            "speed_in_range_ratio": float(len(in_range_steps) / len(flow_steps))
            if flow_steps
            else 0.0,
            "clipping_ratio": float(np.mean([m.clipping_ratio for m in self._step_history])),
            "silence_ratio": float(
                sum(m.dt_sec for m in self._step_history if m.is_silent) / max(total_dt, EPS)
            ),
            "fault_count": float(sum(1 for m in self._step_history if m.fault > 0.0)),
            "total_sec": float(total_dt),
        }

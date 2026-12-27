"""EEG-driven accompaniment modulation for the hybrid dual-path instrument.

Invariant (from ``goal.md``):
- User height -> lead pitch mapping is NEVER modified by EEG.
- EEG modulates only the AI accompaniment character (style prompt/embedding bias,
  role instrumentation, audio/style CFG scales, and mixer gain/ducking), gated
  by ``poorSignal`` so noisy headsets safely fall back to neutral accompaniment.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np

DEFAULT_BASE_PROMPT = "warm ambient piano and soft strings"
DEFAULT_POOR_SIGNAL_MAX = 25.0


@dataclass(frozen=True)
class EegSignal:
    """Normalized snapshot of EEG state (MindWave-compatible)."""

    attention: float = 50.0
    meditation: float = 50.0
    alpha_beta_ratio: float = 1.0
    theta_beta_ratio: float = 1.0
    poor_signal: float = 0.0

    @classmethod
    def from_mapping(cls, raw: dict[str, Any] | None) -> "EegSignal | None":
        if not raw or not isinstance(raw, dict):
            return None
        bands = raw.get("bands") if isinstance(raw.get("bands"), dict) else {}
        if "alpha_beta_ratio" in raw:
            ab = float(raw["alpha_beta_ratio"])
        elif bands:
            alpha = float(bands.get("lowAlpha", 0.0)) + float(bands.get("highAlpha", 0.0))
            beta = float(bands.get("lowBeta", 0.0)) + float(bands.get("highBeta", 0.0))
            ab = (alpha + 1.0) / (beta + 1.0)
        else:
            ab = 1.0

        if "theta_beta_ratio" in raw:
            tb = float(raw["theta_beta_ratio"])
        elif bands:
            theta = float(bands.get("theta", 0.0))
            beta = float(bands.get("lowBeta", 0.0)) + float(bands.get("highBeta", 0.0))
            tb = (theta + 1.0) / (beta + 1.0)
        else:
            tb = 1.0

        poor = raw.get("poor_signal", raw.get("poorSignal", 0.0))
        return cls(
            attention=float(raw.get("attention", 50.0)),
            meditation=float(raw.get("meditation", 50.0)),
            alpha_beta_ratio=ab,
            theta_beta_ratio=tb,
            poor_signal=float(poor),
        )


EEG_PRESETS: dict[str, EegSignal] = {
    "calm": EegSignal(
        attention=18.0,
        meditation=86.0,
        alpha_beta_ratio=2.8,
        theta_beta_ratio=1.7,
        poor_signal=0.0,
    ),
    "neutral": EegSignal(
        attention=50.0,
        meditation=50.0,
        alpha_beta_ratio=1.0,
        theta_beta_ratio=1.0,
        poor_signal=0.0,
    ),
    "focus": EegSignal(
        attention=88.0,
        meditation=18.0,
        alpha_beta_ratio=0.35,
        theta_beta_ratio=0.45,
        poor_signal=0.0,
    ),
    "poor_signal": EegSignal(
        attention=95.0,
        meditation=5.0,
        alpha_beta_ratio=0.2,
        theta_beta_ratio=0.3,
        poor_signal=80.0,
    ),
}


@dataclass(frozen=True)
class EegModulationResult:
    """Concrete accompaniment controls derived from an EEG snapshot."""

    regime: str  # "calm" | "neutral" | "focus" | "poor_signal_fallback"
    eeg_valid: bool
    arousal: float  # [-1.0 (deep calm), +1.0 (high focus)]
    effective_prompt: str
    role: str
    musiccoca_cfg: float
    audio_cfg: float
    role_cfg: float
    ai_gain: float
    duck_db: float
    style_weights: tuple[float, float, float]  # (calm_w, neutral_w, focus_w)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["style_weights"] = [round(w, 4) for w in self.style_weights]
        return d


def compute_eeg_arousal(
    eeg: EegSignal,
    *,
    poor_signal_max: float = DEFAULT_POOR_SIGNAL_MAX,
) -> tuple[float, bool]:
    """Return ``(arousal_in_[-1,1], eeg_valid)`` with strict poorSignal gating."""
    vals = (
        eeg.attention,
        eeg.meditation,
        eeg.alpha_beta_ratio,
        eeg.theta_beta_ratio,
        eeg.poor_signal,
    )
    if not all(math.isfinite(v) for v in vals):
        return 0.0, False
    if eeg.poor_signal > poor_signal_max or eeg.poor_signal < 0.0:
        return 0.0, False

    att = float(np.clip(eeg.attention, 0.0, 100.0))
    med = float(np.clip(eeg.meditation, 0.0, 100.0))
    att_med_axis = (att - med) / 100.0  # [-1, 1]

    ab = max(float(eeg.alpha_beta_ratio), 1e-3)
    # High alpha/beta -> calm (-), low alpha/beta -> focus (+)
    ab_axis = -math.tanh(math.log(ab))
    arousal = float(np.clip(0.60 * att_med_axis + 0.40 * ab_axis, -1.0, 1.0))
    return round(arousal, 4), True


def _style_weights_from_arousal(arousal: float) -> tuple[float, float, float]:
    """Smooth piecewise-linear weights over (calm, neutral, focus) anchors."""
    a = float(np.clip(arousal, -1.0, 1.0))
    if a <= 0.0:
        calm_w = -a
        neutral_w = 1.0 + a
        focus_w = 0.0
    else:
        calm_w = 0.0
        neutral_w = 1.0 - a
        focus_w = a
    return (round(calm_w, 4), round(neutral_w, 4), round(focus_w, 4))


def resolve_eeg_modulation(
    eeg: EegSignal | None,
    *,
    conducting: bool = False,
    base_prompt: str = DEFAULT_BASE_PROMPT,
    base_role: str = "bass+other",
    base_musiccoca_cfg: float = 3.0,
    base_audio_cfg: float = 2.0,
    base_role_cfg: float = 1.0,
    poor_signal_max: float = DEFAULT_POOR_SIGNAL_MAX,
) -> EegModulationResult:
    """Map an EEG state to distinct, musically coherent accompaniment parameters.

    When ``eeg`` is None or gated out by ``poorSignal``, falls back cleanly to the
    neutral accompaniment regime so noisy signals never corrupt the backing track.
    """
    clean_prompt = base_prompt.strip() or DEFAULT_BASE_PROMPT
    if eeg is None:
        return EegModulationResult(
            regime="neutral",
            eeg_valid=False,
            arousal=0.0,
            effective_prompt=clean_prompt,
            role=base_role,
            musiccoca_cfg=round(float(base_musiccoca_cfg), 2),
            audio_cfg=round(float(base_audio_cfg), 2),
            role_cfg=round(float(base_role_cfg), 2),
            ai_gain=0.65,
            duck_db=2.5,
            style_weights=(0.0, 1.0, 0.0),
        )

    arousal, eeg_valid = compute_eeg_arousal(eeg, poor_signal_max=poor_signal_max)
    if not eeg_valid:
        return EegModulationResult(
            regime="poor_signal_fallback",
            eeg_valid=False,
            arousal=0.0,
            effective_prompt=clean_prompt,
            role=base_role,
            musiccoca_cfg=round(float(base_musiccoca_cfg), 2),
            audio_cfg=round(float(base_audio_cfg), 2),
            role_cfg=round(float(base_role_cfg), 2),
            ai_gain=0.65,
            duck_db=2.5,
            style_weights=(0.0, 1.0, 0.0),
        )

    weights = _style_weights_from_arousal(arousal)
    if arousal <= -0.25:
        regime = "calm"
        effective_prompt = (
            f"{clean_prompt}, peaceful spacious slow minimal ambient pad, "
            "soft sustained chords, sparse airy texture, no drums"
        )
        if conducting:
            effective_prompt = f"{clean_prompt}, spacious sustained chords, airy textures"
        role = "other"
        musiccoca_cfg = float(np.clip(base_musiccoca_cfg + 0.3 * (-arousal), 1.5, 4.5))
        audio_cfg = float(np.clip(base_audio_cfg, 1.2, 3.0))
        role_cfg = float(np.clip(base_role_cfg + 0.4, 0.5, 2.5))
        ai_gain = float(np.clip(0.56 - 0.14 * (-arousal), 0.35, 0.60))
        duck_db = float(np.clip(3.0 + 1.0 * (-arousal), 2.5, 4.5))
    elif arousal >= 0.25:
        regime = "focus"
        effective_prompt = (
            f"{clean_prompt}, energetic rhythmic groove, crisp driving drums, "
            "tight pulsing bassline, bright active harmonic accompaniment"
        )
        role = "bass+drums+other"
        if conducting:
            effective_prompt = f"{clean_prompt}, pulsing bass, bright harmonic accents"
            role = "bass+other"
        musiccoca_cfg = float(np.clip(base_musiccoca_cfg + 0.5 * arousal, 1.5, 4.8))
        audio_cfg = float(np.clip(base_audio_cfg + 0.25 * arousal, 1.4, 3.2))
        role_cfg = float(np.clip(base_role_cfg + 0.4, 0.5, 2.5))
        ai_gain = float(np.clip(0.72 + 0.14 * arousal, 0.65, 0.90))
        duck_db = float(np.clip(2.2 - 0.7 * arousal, 1.2, 2.5))
    else:
        regime = "neutral"
        effective_prompt = clean_prompt
        role = base_role
        musiccoca_cfg = float(base_musiccoca_cfg)
        audio_cfg = float(base_audio_cfg)
        role_cfg = float(base_role_cfg)
        ai_gain = 0.65
        duck_db = 2.5

    return EegModulationResult(
        regime=regime,
        eeg_valid=True,
        arousal=arousal,
        effective_prompt=effective_prompt,
        role=role,
        musiccoca_cfg=round(musiccoca_cfg, 2),
        audio_cfg=round(audio_cfg, 2),
        role_cfg=round(role_cfg, 2),
        ai_gain=round(ai_gain, 3),
        duck_db=round(duck_db, 2),
        style_weights=weights,
    )


def resolve_header_eeg_modulation(header: dict[str, Any]) -> EegModulationResult | None:
    """Resolve optional EEG modulation from a ``/hybrid_mrt`` WebSocket header.

    Returns ``None`` if the client did not enable EEG modulation (preserving
    exact backwards compatibility with manual prompt/role/CFG control).
    """
    preset_raw = header.get("eeg_preset")
    eeg_raw = header.get("eeg")
    eeg_enabled = header.get("eeg_enabled")

    if eeg_enabled is False:
        return None
    if preset_raw is None and eeg_raw is None and not eeg_enabled:
        return None

    eeg: EegSignal | None = None
    if isinstance(eeg_raw, dict):
        eeg = EegSignal.from_mapping(eeg_raw)
    elif isinstance(preset_raw, str):
        key = preset_raw.strip().lower()
        if key in ("off", "none", "manual", ""):
            return None
        if key not in EEG_PRESETS:
            raise ValueError(
                f"Unknown eeg_preset={preset_raw!r}; expected one of {sorted(EEG_PRESETS)}"
            )
        eeg = EEG_PRESETS[key]
    elif eeg_enabled:
        eeg = EEG_PRESETS["neutral"]

    return resolve_eeg_modulation(
        eeg,
        conducting=header.get("conducting") is True,
        base_prompt=str(header.get("prompt", DEFAULT_BASE_PROMPT)),
        base_role=str(header.get("role", "bass+other")),
        base_musiccoca_cfg=float(header.get("musiccoca_cfg", 3.0)),
        base_audio_cfg=float(header.get("audio_cfg", 2.0)),
        base_role_cfg=float(header.get("role_cfg", 1.0)),
    )


def compute_accompaniment_acoustic_profile(
    ai_only: np.ndarray,
    lead_audio: np.ndarray | None = None,
    *,
    sample_rate: int = 48000,
) -> dict[str, float]:
    """Compute objective acoustic descriptors on ``ai_only`` to quantify EEG contrast."""
    arr = np.asarray(ai_only, dtype=np.float64)
    if arr.ndim == 2:
        mono = arr.mean(axis=1)
        stereo_diff = float(np.sqrt(np.mean((arr[:, 0] - arr[:, 1]) ** 2)))
    else:
        mono = arr
        stereo_diff = 0.0

    rms = float(np.sqrt(np.mean(mono * mono))) if mono.size else 0.0
    peak = float(np.max(np.abs(mono))) if mono.size else 0.0

    # Short-time 20 ms frames for spectral centroid, high-freq ratio, and onset density
    hop = max(1, int(round(0.02 * sample_rate)))  # 960 samples @ 48 kHz
    n_frames = mono.shape[0] // hop
    if n_frames < 4 or rms < 1e-8:
        return {
            "rms": round(rms, 6),
            "rms_db": -120.0,
            "peak": round(peak, 6),
            "onset_hz": 0.0,
            "spectral_flux_mean": 0.0,
            "spectral_centroid_hz": 0.0,
            "low_band_frac": 0.0,
            "high_band_frac": 0.0,
            "rms_cv": 0.0,
            "stereo_width": 0.0,
            "ai_to_lead_rms_ratio": 0.0,
        }

    frames = mono[: n_frames * hop].reshape(n_frames, hop)
    win = np.hanning(hop)
    spec = np.abs(np.fft.rfft(frames * win, axis=1))
    power = spec * spec
    freqs = np.fft.rfftfreq(hop, d=1.0 / float(sample_rate))

    # Spectral centroid & band energy fractions
    total_pow = np.sum(power, axis=1) + 1e-18
    centroid_per_frame = np.sum(power * freqs[None, :], axis=1) / total_pow
    low_frac = float(np.mean(np.sum(power[:, freqs < 200.0], axis=1) / total_pow))
    high_frac = float(np.mean(np.sum(power[:, freqs >= 2000.0], axis=1) / total_pow))

    # Causal spectral flux & onset rate (matches mrt_replay.py convention)
    log_mag = np.log1p(spec)
    flux = np.maximum(np.diff(log_mag, axis=0, prepend=log_mag[:1]), 0.0).mean(axis=1)
    hits = 0
    last_hit = -5
    for i in range(10, n_frames):
        hist = flux[max(i - 50, 0) : i]
        thresh = max(0.01, float(np.median(hist) + 1.5 * np.std(hist)))
        if i - last_hit >= 5 and flux[i] > thresh:
            hits += 1
            last_hit = i
    duration_s = (n_frames * hop) / float(sample_rate)
    onset_hz = hits / max(duration_s, 1e-6)

    # Envelope modulation (coefficient of variation of 100 ms RMS)
    env_hop = hop * 5
    n_env = mono.shape[0] // env_hop
    env_rms = np.sqrt(np.mean(mono[: n_env * env_hop].reshape(n_env, env_hop) ** 2, axis=1))
    rms_cv = float(np.std(env_rms) / max(float(np.mean(env_rms)), 1e-8))

    lead_ratio = 0.0
    if lead_audio is not None:
        l_arr = np.asarray(lead_audio, dtype=np.float64)
        l_mono = l_arr.mean(axis=1) if l_arr.ndim == 2 else l_arr
        l_rms = float(np.sqrt(np.mean(l_mono * l_mono))) if l_mono.size else 0.0
        lead_ratio = rms / max(l_rms, 1e-8)

    return {
        "rms": round(rms, 6),
        "rms_db": round(20.0 * math.log10(max(rms, 1e-8)), 2),
        "peak": round(peak, 6),
        "onset_hz": round(float(onset_hz), 3),
        "spectral_flux_mean": round(float(np.mean(flux)), 5),
        "spectral_centroid_hz": round(float(np.mean(centroid_per_frame)), 1),
        "low_band_frac": round(low_frac, 4),
        "high_band_frac": round(high_frac, 4),
        "rms_cv": round(rms_cv, 4),
        "stereo_width": round(stereo_diff / max(rms, 1e-8), 4),
        "ai_to_lead_rms_ratio": round(lead_ratio, 4),
    }

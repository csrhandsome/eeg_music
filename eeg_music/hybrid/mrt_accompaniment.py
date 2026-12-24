"""Stage 2A: Causal MRT3 accompaniment runner and AI-only harmonic/lag analysis."""

from __future__ import annotations

import json
import math
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

import numpy as np

from eeg_music.rl.rewards.audio_reward import (
    AudioRewardConfig,
    SeamQuantiles,
    compute_seam_metrics,
)

from .lead_sampler import note_name_to_midi, write_wav_pcm16

PITCH_CLASS_NAMES: tuple[str, ...] = (
    "C",
    "C#",
    "D",
    "D#",
    "E",
    "F",
    "F#",
    "G",
    "G#",
    "A",
    "A#",
    "B",
)

# Diatonic triads in C major (C4->C/E/G, E4->E/G/B, G4->G/B/D, A4->A/C/E, etc.)
TARGET_TRIADS: dict[int, tuple[int, int, int]] = {
    0: (0, 4, 7),    # C major
    2: (2, 5, 9),    # D minor
    4: (4, 7, 11),   # E minor
    5: (5, 9, 0),    # F major
    7: (7, 11, 2),   # G major
    9: (9, 0, 4),    # A minor
    11: (11, 2, 5),  # B diminished
}

C_MAJOR_PENTATONIC: tuple[int, ...] = (0, 2, 4, 7, 9)
C_MAJOR_DIATONIC: tuple[int, ...] = (0, 2, 4, 5, 7, 9, 11)
ACCOMPANIMENT_MODES: tuple[str, ...] = ("lead_guided", "no_guide", "fixed_guide")
DEFAULT_CALIBRATION_PATH = Path("data/models/audio_reward_calibration.json")


@dataclass(frozen=True)
class AccompanimentConfig:
    prompt: str
    seed: int
    role: str = "bass+drums+other"
    musiccoca_cfg: float = 3.0
    audio_cfg: float = 1.5
    role_cfg: float = 1.0
    frame_samples: int = 1920
    frames_per_block: int = 5
    lead_gain: float = 1.0
    ai_gain: float = 0.65
    sample_rate: int = 48000

    @property
    def block_samples(self) -> int:
        return self.frame_samples * self.frames_per_block

    @property
    def cfg_scales(self) -> dict[str, float]:
        return {
            "musiccoca": float(self.musiccoca_cfg),
            "audio": float(self.audio_cfg),
            "role": float(self.role_cfg),
        }


def _as_stereo_float32(audio: np.ndarray) -> np.ndarray:
    arr = np.asarray(audio, dtype=np.float32)
    if arr.ndim == 1:
        return np.repeat(arr[:, None], 2, axis=1)
    if arr.ndim == 2:
        if arr.shape[1] == 1:
            return np.repeat(arr, 2, axis=1)
        if arr.shape[1] >= 2:
            return np.ascontiguousarray(arr[:, :2], dtype=np.float32)
    raise ValueError(f"Expected 1D or 2D audio array, got shape {arr.shape}")


def _as_mono_float32(audio: np.ndarray) -> np.ndarray:
    arr = np.asarray(audio, dtype=np.float32)
    if arr.ndim == 1:
        return np.ascontiguousarray(arr, dtype=np.float32)
    if arr.ndim == 2:
        return np.ascontiguousarray(arr.mean(axis=1), dtype=np.float32)
    raise ValueError(f"Expected 1D or 2D audio array, got shape {arr.shape}")


class StreamingGuideAdapter:
    """Strict zero-feedback wrapper around MRT3 SpectroStream ``GuideEncoder``.

    Accepts ONLY clean user lead PCM in 40 ms (1920-sample) mono float32 frames.
    Invalid initial frames are represented as ``[-1] * n_rvq``.
    """

    def __init__(
        self,
        encoder: Any,
        n_rvq: int | None = None,
        frame_samples: int = 1920,
    ) -> None:
        self.encoder = encoder
        self.frame_samples = int(frame_samples)
        inferred = n_rvq if n_rvq is not None else getattr(encoder, "n", None)
        if inferred is None:
            raise ValueError("n_rvq must be provided if encoder does not define `.n`")
        self.n_rvq = int(inferred)
        self._state: Any = None
        self.frames_seen: int = 0
        self.reset()

    def reset(self) -> None:
        self._state = self.encoder.initial
        self.frames_seen = 0

    def no_guide_tokens(self) -> list[int]:
        return [-1] * self.n_rvq

    def encode_frame(self, lead_frame: np.ndarray) -> list[int]:
        mono = _as_mono_float32(lead_frame)
        if mono.shape != (self.frame_samples,):
            raise ValueError(
                f"Expected frame of length {self.frame_samples}, got shape {mono.shape}"
            )
        if not np.all(np.isfinite(mono)):
            raise ValueError("Non-finite values in clean lead frame")

        raw_tokens, new_state = self.encoder.frame(mono.copy(), self._state)
        self._state = new_state
        self.frames_seen += 1

        if raw_tokens is None:
            return self.no_guide_tokens()
        tokens = [int(t) for t in raw_tokens]
        if len(tokens) != self.n_rvq:
            raise ValueError(f"Expected {self.n_rvq} guide tokens, got {len(tokens)}")
        # Any masked/invalid frame (e.g. initial STFT warmup frame) becomes [-1] * n_rvq
        if any(t < 0 for t in tokens):
            return self.no_guide_tokens()
        return tokens


@dataclass
class AccompanimentResult:
    mode: str
    config: AccompanimentConfig
    user_lead: np.ndarray
    ai_only: np.ndarray
    mix: np.ndarray
    guide_tokens: np.ndarray
    block_ms: list[float]
    num_frames: int
    sample_rate: int


def render_accompaniment_sequence(
    lead_audio: np.ndarray,
    mode: str,
    config: AccompanimentConfig,
    live: Any,
    encoder: Any | None = None,
    fixed_lead_audio: np.ndarray | None = None,
    init_state_fn: Callable[[Any, int], Any] | None = None,
) -> AccompanimentResult:
    """Render a causal MRT3 accompaniment paired with clean user lead audio.

    Zero-feedback guarantee: the encoder ONLY ever receives clean ``lead_audio``
    (in ``lead_guided``) or clean ``fixed_lead_audio`` (in ``fixed_guide``).
    Generated ``ai_only`` and ``mix`` are never fed back into the encoder.
    """
    if mode not in ACCOMPANIMENT_MODES:
        raise ValueError(f"Unsupported mode {mode!r}; expected one of {ACCOMPANIMENT_MODES}")

    lead_stereo = _as_stereo_float32(lead_audio)
    orig_len = lead_stereo.shape[0]
    frame_n = config.frame_samples
    block_frames = config.frames_per_block
    num_frames = int(math.ceil(orig_len / float(frame_n)))
    padded_len = num_frames * frame_n

    def _pad(arr: np.ndarray) -> np.ndarray:
        if arr.shape[0] >= padded_len:
            return arr[:padded_len]
        pad = np.zeros((padded_len - arr.shape[0], 2), dtype=np.float32)
        return np.concatenate([arr, pad], axis=0)

    lead_padded = _pad(lead_stereo)

    if mode == "fixed_guide":
        if fixed_lead_audio is None:
            raise ValueError("fixed_lead_audio is required for mode='fixed_guide'")
        fixed_stereo = _as_stereo_float32(fixed_lead_audio)
        if fixed_stereo.shape[0] < orig_len:
            raise ValueError(
                f"fixed_lead_audio ({fixed_stereo.shape[0]}) shorter than lead_audio ({orig_len})"
            )
        encoder_source = _pad(fixed_stereo)
    elif mode == "lead_guided":
        encoder_source = lead_padded
    else:
        encoder_source = None

    n_rvq = int(live.INPUT_SPECTROSTREAM.rvq_truncation_level)
    guide_adapter: StreamingGuideAdapter | None = None
    if mode in ("lead_guided", "fixed_guide"):
        if encoder is None:
            raise ValueError(f"encoder is required for mode={mode!r}")
        guide_adapter = StreamingGuideAdapter(encoder, n_rvq=n_rvq, frame_samples=frame_n)

    if init_state_fn is None:
        from eeg_music.rl.mrt_replay import initial_state as default_initial_state

        init_state_fn = default_initial_state

    state = init_state_fn(live.model, int(config.seed))
    prompt_emb = live.embed_style(config.prompt)
    style = (
        np.asarray(live.model.tokenize_style(prompt_emb))
        .reshape(-1)[: live.MUSICCOCA.rvq_truncation_level]
        .tolist()
    )
    role_idx = live.ROLE_NAMES.index(config.role)
    cfg_scales = config.cfg_scales

    ai_frames: list[np.ndarray] = []
    token_rows: list[list[int]] = []
    block_ms: list[float] = []

    frame_idx = 0
    while frame_idx < num_frames:
        t0 = time.perf_counter()
        end_idx = min(num_frames, frame_idx + block_frames)
        for f in range(frame_idx, end_idx):
            if mode == "no_guide":
                tokens = [-1] * n_rvq
            else:
                assert guide_adapter is not None and encoder_source is not None
                sl = slice(f * frame_n, (f + 1) * frame_n)
                # Strict isolation: only clean encoder_source mono enters the encoder
                tokens = guide_adapter.encode_frame(encoder_source[sl].mean(axis=1))
            token_rows.append(tokens)

            audio_out, state = live.model.generate(
                conditioning={
                    live.MUSICCOCA.key: style,
                    live.ROLE.key: [role_idx],
                    live.INPUT_SPECTROSTREAM.key: tokens,
                },
                cfg_scales=cfg_scales,
                frames=1,
                state=state,
            )
            pcm = np.asarray(audio_out.samples, dtype=np.float32)
            if pcm.shape != (frame_n, 2) or not np.all(np.isfinite(pcm)):
                raise RuntimeError(
                    f"Invalid MRT3 PCM output at frame {f}: shape={pcm.shape}"
                )
            ai_frames.append(pcm.copy())
        block_ms.append(1000.0 * (time.perf_counter() - t0))
        frame_idx = end_idx

    ai_only = np.ascontiguousarray(np.concatenate(ai_frames, axis=0)[:orig_len], dtype=np.float32)
    mix = (config.lead_gain * lead_stereo + config.ai_gain * ai_only).astype(np.float32)
    peak = float(np.max(np.abs(mix))) if mix.size else 0.0
    if peak > 0.99:
        mix *= 0.99 / peak

    guide_tokens = np.asarray(token_rows, dtype=np.int32)
    return AccompanimentResult(
        mode=mode,
        config=config,
        user_lead=lead_stereo,
        ai_only=ai_only,
        mix=mix,
        guide_tokens=guide_tokens,
        block_ms=block_ms,
        num_frames=num_frames,
        sample_rate=config.sample_rate,
    )


def extract_12bin_chroma(
    audio: np.ndarray,
    sample_rate: int = 48000,
    fmin: float = 80.0,
    fmax: float = 2000.0,
    sigma_semitones: float = 0.25,
) -> np.ndarray:
    """Pure NumPy 12-bin pitch-class energy distribution over ``[fmin, fmax]``."""
    mono = _as_mono_float32(audio).astype(np.float64)
    n = mono.shape[0]
    if n < 32 or float(np.sqrt(np.mean(mono * mono))) < 1e-8:
        return np.zeros(12, dtype=np.float64)

    mono = mono - np.mean(mono)
    window = np.hanning(n)
    n_fft = 1 << int(math.ceil(math.log2(max(n, 16384))))
    power = np.abs(np.fft.rfft(mono * window, n=n_fft)) ** 2
    freqs = np.fft.rfftfreq(n_fft, d=1.0 / float(sample_rate))

    mask = (freqs >= fmin) & (freqs <= fmax)
    f_sel = freqs[mask]
    p_sel = power[mask]
    if f_sel.size == 0 or float(np.sum(p_sel)) <= 1e-18:
        return np.zeros(12, dtype=np.float64)

    # Fold bin energy into 12 pitch classes with smooth Gaussian kernel (wrapped mod 12)
    midi = 69.0 + 12.0 * np.log2(f_sel / 440.0)
    pc = np.mod(midi, 12.0)
    chroma = np.zeros(12, dtype=np.float64)
    inv_2sig2 = 0.5 / (sigma_semitones * sigma_semitones)
    for k in range(12):
        dist = np.abs(pc - float(k))
        dist = np.minimum(dist, 12.0 - dist)
        weights = np.exp(-(dist * dist) * inv_2sig2)
        chroma[k] = float(np.dot(p_sel, weights))

    total = float(np.sum(chroma))
    if total > 1e-18:
        chroma /= total
    return chroma


def compute_chroma_frames(
    audio: np.ndarray,
    sample_rate: int = 48000,
    window_s: float = 0.2,
    hop_s: float = 0.2,
    fmin: float = 80.0,
    fmax: float = 2000.0,
) -> np.ndarray:
    """Compute a ``(num_windows, 12)`` chroma trajectory strictly on the given signal."""
    mono = _as_mono_float32(audio)
    win = max(64, int(round(window_s * sample_rate)))
    hop = max(32, int(round(hop_s * sample_rate)))
    n = mono.shape[0]
    if n < win:
        return extract_12bin_chroma(mono, sample_rate, fmin=fmin, fmax=fmax)[None, :]
    starts = range(0, n - win + 1, hop)
    rows = [extract_12bin_chroma(mono[s : s + win], sample_rate, fmin=fmin, fmax=fmax) for s in starts]
    return np.vstack(rows)


def _cosine_sim(a: np.ndarray, b: np.ndarray) -> float:
    na = float(np.linalg.norm(a))
    nb = float(np.linalg.norm(b))
    if na < 1e-12 or nb < 1e-12:
        return 0.0
    return float(np.dot(a, b) / (na * nb))


def harmonic_compatibility_report(
    ai_only: np.ndarray,
    segment_notes: tuple[str, ...] | list[str],
    segment_duration_s: float = 3.0,
    sr: int = 48000,
) -> dict[str, Any]:
    """Score harmonic compatibility strictly on ``ai_only`` (never ``mix``!)."""
    mono = _as_mono_float32(ai_only)
    seg_len = int(round(segment_duration_s * sr))
    segments: list[dict[str, Any]] = []

    for idx, note_name in enumerate(segment_notes):
        i0 = idx * seg_len
        i1 = min(mono.shape[0], (idx + 1) * seg_len)
        seg = mono[i0:i1]
        rms = float(np.sqrt(np.mean(seg.astype(np.float64) ** 2))) if seg.size else 0.0
        chroma = extract_12bin_chroma(seg, sample_rate=sr)

        target_pc = note_name_to_midi(note_name) % 12
        triad = TARGET_TRIADS.get(
            target_pc, (target_pc, (target_pc + 4) % 12, (target_pc + 7) % 12)
        )

        note_tmpl = np.zeros(12, dtype=np.float64)
        note_tmpl[target_pc] = 1.0
        triad_tmpl = np.zeros(12, dtype=np.float64)
        for pc in triad:
            triad_tmpl[pc] = 1.0

        dom_pc = int(np.argmax(chroma)) if float(np.sum(chroma)) > 0 else -1
        segments.append(
            {
                "segment_index": idx,
                "start_s": round(idx * segment_duration_s, 3),
                "end_s": round((idx + 1) * segment_duration_s, 3),
                "target_note": note_name,
                "target_pitch_class": PITCH_CLASS_NAMES[target_pc],
                "target_triad": [PITCH_CLASS_NAMES[pc] for pc in triad],
                "rms": round(rms, 6),
                "dominant_pitch_class": PITCH_CLASS_NAMES[dom_pc] if dom_pc >= 0 else None,
                "target_note_energy_frac": round(float(chroma[target_pc]), 4),
                "target_triad_energy_frac": round(float(sum(chroma[k] for k in triad)), 4),
                "pentatonic_energy_frac": round(
                    float(sum(chroma[k] for k in C_MAJOR_PENTATONIC)), 4
                ),
                "diatonic_energy_frac": round(
                    float(sum(chroma[k] for k in C_MAJOR_DIATONIC)), 4
                ),
                "note_cosine_sim": round(_cosine_sim(chroma, note_tmpl), 4),
                "triad_cosine_sim": round(_cosine_sim(chroma, triad_tmpl), 4),
                "chroma": [round(float(v), 4) for v in chroma],
            }
        )

    def _mean(key: str) -> float:
        return round(float(np.mean([s[key] for s in segments])), 4) if segments else 0.0

    return {
        "analyzed_signal": "ai_only",
        "segment_duration_s": segment_duration_s,
        "summary": {
            "mean_target_note_energy_frac": _mean("target_note_energy_frac"),
            "mean_target_triad_energy_frac": _mean("target_triad_energy_frac"),
            "mean_pentatonic_energy_frac": _mean("pentatonic_energy_frac"),
            "mean_diatonic_energy_frac": _mean("diatonic_energy_frac"),
            "mean_note_cosine_sim": _mean("note_cosine_sim"),
            "mean_triad_cosine_sim": _mean("triad_cosine_sim"),
            "mean_rms": round(float(np.mean([s["rms"] for s in segments])), 6) if segments else 0.0,
        },
        "segments": segments,
    }


def compute_response_lags(
    lead_res: AccompanimentResult,
    fixed_res: AccompanimentResult,
    transition_times_s: tuple[float, ...] | list[float] = (3.0, 6.0, 9.0, 12.0),
    pcm_diff_threshold: float = 1e-5,
    chroma_window_s: float = 0.2,
    chroma_threshold: float = 0.05,
) -> dict[str, Any]:
    """Measure divergence lag of ``lead_guided`` relative to ``fixed_guide`` after transitions."""
    sr = lead_res.sample_rate
    frame_ms = 1000.0 * lead_res.config.frame_samples / float(sr)
    lead_tokens = lead_res.guide_tokens
    fixed_tokens = fixed_res.guide_tokens
    n_frames = min(lead_tokens.shape[0], fixed_tokens.shape[0])

    lead_ai = lead_res.ai_only
    fixed_ai = fixed_res.ai_only
    n_samples = min(lead_ai.shape[0], fixed_ai.shape[0])
    sample_diff = np.max(np.abs(lead_ai[:n_samples] - fixed_ai[:n_samples]), axis=1)

    c_lead = compute_chroma_frames(
        lead_ai[:n_samples], sample_rate=sr, window_s=chroma_window_s, hop_s=chroma_window_s
    )
    c_fixed = compute_chroma_frames(
        fixed_ai[:n_samples], sample_rate=sr, window_s=chroma_window_s, hop_s=chroma_window_s
    )
    n_cwin = min(c_lead.shape[0], c_fixed.shape[0])
    chroma_cos_dist = np.array(
        [
            1.0 - _cosine_sim(c_lead[i], c_fixed[i])
            if (np.linalg.norm(c_lead[i]) > 1e-8 and np.linalg.norm(c_fixed[i]) > 1e-8)
            else 0.0
            for i in range(n_cwin)
        ],
        dtype=np.float64,
    )

    per_transition: list[dict[str, Any]] = []
    for t_s in transition_times_s:
        f_start = int(round((t_s * sr) / float(lead_res.config.frame_samples)))
        f_hits = np.flatnonzero(
            np.any(lead_tokens[f_start:n_frames] != fixed_tokens[f_start:n_frames], axis=1)
        )
        first_guide_ms = round(float(f_hits[0]) * frame_ms, 2) if f_hits.size else None

        s_start = int(round(t_s * sr))
        s_hits = np.flatnonzero(sample_diff[s_start:n_samples] > pcm_diff_threshold)
        first_pcm_ms = round(1000.0 * float(s_hits[0]) / float(sr), 2) if s_hits.size else None

        c_start = int(round(t_s / chroma_window_s))
        c_hits = np.flatnonzero(chroma_cos_dist[c_start:n_cwin] > chroma_threshold)
        chroma_lag_ms = (
            round(1000.0 * float(c_hits[0]) * chroma_window_s, 2) if c_hits.size else None
        )

        per_transition.append(
            {
                "transition_s": float(t_s),
                "first_guide_diff_ms": first_guide_ms,
                "first_pcm_diff_ms": first_pcm_ms,
                "chroma_shift_lag_ms": chroma_lag_ms,
            }
        )

    def _median(key: str) -> float | None:
        vals = [row[key] for row in per_transition if row[key] is not None]
        return round(float(np.median(vals)), 2) if vals else None

    return {
        "pcm_identical": bool(np.array_equal(lead_ai[:n_samples], fixed_ai[:n_samples])),
        "guide_diff_frac": round(
            float(np.mean(np.any(lead_tokens[:n_frames] != fixed_tokens[:n_frames], axis=1))), 4
        ),
        "median_first_guide_diff_ms": _median("first_guide_diff_ms"),
        "median_first_pcm_diff_ms": _median("first_pcm_diff_ms"),
        "median_chroma_shift_lag_ms": _median("chroma_shift_lag_ms"),
        "transitions": per_transition,
    }


def load_audio_reward_config(
    calibration_path: Path | None = DEFAULT_CALIBRATION_PATH,
) -> AudioRewardConfig:
    if calibration_path is not None and calibration_path.is_file():
        data = json.loads(calibration_path.read_text())
        if "seam_quantiles" in data:
            return AudioRewardConfig(seam_quantiles=SeamQuantiles(**data["seam_quantiles"]))
    return AudioRewardConfig()


def compute_accompaniment_seam_metrics(
    ai_only: np.ndarray,
    sr: int = 48000,
    block_samples: int = 9600,
    cfg: AudioRewardConfig | None = None,
) -> dict[str, Any]:
    """Compute block-boundary and internal seam metrics on ``ai_only``."""
    reward_cfg = cfg if cfg is not None else load_audio_reward_config()
    x = _as_stereo_float32(ai_only)
    out: dict[str, Any] = {}
    for label, offset in (("boundary", 0), ("internal", block_samples // 2)):
        rows: list[tuple[float, float, float]] = []
        for i in range(block_samples + offset, x.shape[0] - block_samples + 1, block_samples):
            seam, raw, valid = compute_seam_metrics(
                x[i - block_samples : i], x[i : i + block_samples], sr, reward_cfg
            )
            if valid:
                rows.append((float(seam), float(raw["level"]), float(raw["click"])))
        if rows:
            arr = np.asarray(rows, dtype=np.float64)
            out[label] = {
                "count": int(arr.shape[0]),
                "mean": round(float(np.mean(arr[:, 0])), 4),
                "p95": round(float(np.percentile(arr[:, 0], 95)), 4),
                "level_p95_db": round(float(np.percentile(arr[:, 1], 95)), 3),
                "click_p95": round(float(np.percentile(arr[:, 2], 95)), 3),
            }
        else:
            out[label] = {"count": 0, "mean": None, "p95": None, "level_p95_db": None, "click_p95": None}
    return out


def build_mode_metrics(
    result: AccompanimentResult,
    segment_notes: tuple[str, ...] | list[str],
    segment_duration_s: float = 3.0,
    reward_cfg: AudioRewardConfig | None = None,
) -> dict[str, Any]:
    block_ms = result.block_ms
    return {
        "mode": result.mode,
        "config": asdict(result.config),
        "sample_rate": result.sample_rate,
        "num_frames": result.num_frames,
        "duration_s": round(result.ai_only.shape[0] / float(result.sample_rate), 3),
        "guide_token_masked_frac": round(float(np.mean(result.guide_tokens < 0)), 4),
        "ai_rms": round(float(np.sqrt(np.mean(result.ai_only.astype(np.float64) ** 2))), 6),
        "ai_peak": round(float(np.max(np.abs(result.ai_only))), 6),
        "mix_rms": round(float(np.sqrt(np.mean(result.mix.astype(np.float64) ** 2))), 6),
        "mix_peak": round(float(np.max(np.abs(result.mix))), 6),
        "mix_clip_fraction": round(float(np.mean(np.abs(result.mix) >= 0.9999)), 6),
        "block_ms_mean": round(float(np.mean(block_ms)), 2) if block_ms else None,
        "block_ms_p95": round(float(np.percentile(block_ms[1:], 95)), 2)
        if len(block_ms) > 1
        else (round(float(block_ms[0]), 2) if block_ms else None),
        "harmonic_compatibility": harmonic_compatibility_report(
            result.ai_only,
            segment_notes=segment_notes,
            segment_duration_s=segment_duration_s,
            sr=result.sample_rate,
        ),
        "seam_metrics": compute_accompaniment_seam_metrics(
            result.ai_only,
            sr=result.sample_rate,
            block_samples=result.config.block_samples,
            cfg=reward_cfg,
        ),
    }


def write_mode_artifacts(
    out_dir: str | Path,
    result: AccompanimentResult,
    metrics: dict[str, Any],
) -> dict[str, str]:
    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)
    lead_path = write_wav_pcm16(target / "user_lead.wav", result.sample_rate, result.user_lead)
    ai_path = write_wav_pcm16(target / "ai_only.wav", result.sample_rate, result.ai_only)
    mix_path = write_wav_pcm16(target / "mix.wav", result.sample_rate, result.mix)
    metrics_path = target / "metrics.json"
    metrics_path.write_text(json.dumps(metrics, indent=2, ensure_ascii=False) + "\n")
    return {
        "user_lead": str(lead_path),
        "ai_only": str(ai_path),
        "mix": str(mix_path),
        "metrics": str(metrics_path),
    }

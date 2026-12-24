"""Shared continuous latent-space steering control mapping for training & serving.

Ensures that `LatentSteeringEnv` (RL training) and `LatentSteeringController`
(`mrt_live.py` real-time inference) share identical action transforms,
MusicCoCa embedding blending, CFG mapping, and observation construction.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

DEFAULT_STYLE_ANCHORS: tuple[str, ...] = (
    "warm ambient piano",
    "energetic, rhythmic, upbeat",
    "peaceful, spacious, slow",
    "steady, flowing",
    "bright melodic synth, clean groove",
    "deep atmospheric bass, mellow jazz",
)


def softmax(x: np.ndarray, temp: float = 0.5) -> np.ndarray:
    scaled = (x - np.max(x)) / max(temp, 1e-4)
    exp = np.exp(scaled)
    return (exp / np.sum(exp)).astype(np.float32)


def cosine_sim(a: np.ndarray, b: np.ndarray) -> float:
    na = float(np.linalg.norm(a))
    nb = float(np.linalg.norm(b))
    if na < 1e-8 or nb < 1e-8:
        return 0.0
    return float(np.dot(a, b) / (na * nb))


def normalize_vec(v: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(v))
    if norm > 1e-8:
        return (v / norm).astype(np.float32)
    return np.zeros_like(v, dtype=np.float32)


def smooth_normalize_prompt(
    prompt_emb: np.ndarray,
    prev_p: np.ndarray | None,
    dt: float,
    tau: float = 2.0,
) -> np.ndarray:
    """Exponentially smooth prompt embedding over `tau` seconds and L2-normalize."""
    p_norm = float(np.linalg.norm(prompt_emb))
    if p_norm < 1e-8:
        if prev_p is not None and float(np.linalg.norm(prev_p)) > 1e-8:
            return normalize_vec(prev_p)
        return np.zeros_like(prompt_emb, dtype=np.float32)

    p_unit = (prompt_emb / p_norm).astype(np.float32)
    if prev_p is None or float(np.linalg.norm(prev_p)) < 1e-8 or tau <= 1e-6:
        return p_unit

    alpha = float(1.0 - np.exp(-max(dt, 0.0) / tau))
    blended = (1.0 - alpha) * prev_p + alpha * p_unit
    return normalize_vec(blended)


def compute_target_weights(
    prompt_weights: np.ndarray,
    attention: float,
    meditation: float,
    num_anchors: int,
) -> np.ndarray:
    """Project prompt logits + continuous EEG arousal onto anchor target weights."""
    att = float(np.clip(attention, 0.0, 100.0)) / 100.0
    med = float(np.clip(meditation, 0.0, 100.0)) / 100.0
    arousal = att - med  # [-1, 1]

    eeg_logits = np.zeros(num_anchors, dtype=np.float32)
    if num_anchors >= 4:
        eeg_logits[0] = 0.4
        eeg_logits[1] = max(0.0, arousal) * 2.5
        eeg_logits[2] = max(0.0, -arousal) * 2.5
        eeg_logits[3] = (1.0 - abs(arousal)) * 1.5

    combined = np.asarray(prompt_weights, dtype=np.float32) + eeg_logits
    return softmax(combined, temp=0.7)


CONDITIONING_VERSION = "text_only_blend_v1"


def text_target_weights(
    anchors: np.ndarray, prompt: np.ndarray, attention: float, meditation: float
) -> np.ndarray:
    """EEG modifies the observed goal, never the text fed to the synthesizer."""
    return compute_target_weights(
        2.0 * (anchors @ prompt), attention, meditation, len(anchors)
    )


def build_steering_obs(
    u: np.ndarray,
    delta_u: np.ndarray,
    target_w: np.ndarray,
    distance: float,
    delta_distance: float,
    jitter: float,
    note_density: float,
    attention: float,
    meditation: float,
) -> np.ndarray:
    """Build the shared Markov observation vector (dim = 3*K + 7)."""
    att = float(np.clip(attention, 0.0, 100.0))
    med = float(np.clip(meditation, 0.0, 100.0))
    sensor = np.array(
        [
            np.clip(distance, 0.0, 1.0),
            np.clip(delta_distance, -1.0, 1.0),
            np.clip(jitter, 0.0, 1.0),
            np.clip(note_density, 0.0, 1.0),
        ],
        dtype=np.float32,
    )
    eeg = np.array(
        [
            att / 100.0,
            med / 100.0,
            (att - med) / 100.0,
        ],
        dtype=np.float32,
    )
    return np.concatenate([u, delta_u, target_w, sensor, eeg]).astype(np.float32)


@dataclass
class LatentSteeringConfig:
    num_anchors: int = len(DEFAULT_STYLE_ANCHORS)
    embed_dim: int = 768
    step_eta: float = 0.25
    softmax_temp: float = 0.5
    delta_star: float = 0.06
    w_align: float = 1.5
    w_flow: float = 6.0
    w_seam: float = 1.0
    w_guidance: float = 0.6
    max_steps: int = 128
    # Shared control parameters
    prompt_blend: float = 0.5
    prompt_smooth_tau: float = 2.0
    chunk_dt: float = 0.2
    rate_limit_cfg: bool = False
    musiccoca_cfg_max_rate: float = 0.5
    audio_cfg_max_rate: float = 0.3


@dataclass
class SteeringStepResult:
    u_next: np.ndarray
    delta_u: np.ndarray
    actual_delta_u: np.ndarray
    weights: np.ndarray
    z_curr: np.ndarray
    p_curr: np.ndarray | None
    musiccoca_cfg: float
    audio_cfg: float


def apply_steering_action(
    u_prev: np.ndarray,
    raw_action: np.ndarray,
    anchors: np.ndarray,
    cfg: LatentSteeringConfig,
    prompt_emb: np.ndarray | None = None,
    prev_p: np.ndarray | None = None,
    prev_musiccoca_cfg: float | None = None,
    prev_audio_cfg: float | None = None,
    dt: float | None = None,
) -> SteeringStepResult:
    """Transform policy action into next latent state, MusicCoCa vector, and CFG scales."""
    action = np.asarray(raw_action, dtype=np.float32).reshape(-1)
    k = cfg.num_anchors
    step_dt = cfg.chunk_dt if dt is None else float(dt)

    vel_raw = np.clip(action[:k], -1.0, 1.0)
    delta_u = (cfg.step_eta * np.tanh(vel_raw)).astype(np.float32)
    u_next = np.clip(u_prev + delta_u, -1.0, 1.0).astype(np.float32)
    actual_delta_u = (u_next - u_prev).astype(np.float32)

    weights = softmax(u_next, temp=cfg.softmax_temp)
    z_anchor = normalize_vec(weights @ anchors)

    if prompt_emb is not None and cfg.prompt_blend > 0.0:
        p_curr = smooth_normalize_prompt(
            prompt_emb, prev_p, dt=step_dt, tau=cfg.prompt_smooth_tau
        )
        z_curr = normalize_vec(
            (1.0 - cfg.prompt_blend) * z_anchor + cfg.prompt_blend * p_curr
        )
    else:
        p_curr = prev_p
        z_curr = z_anchor

    musiccoca_cfg = float(2.25 + 1.75 * np.clip(action[k], -1.0, 1.0))  # [0.5, 4.0]
    audio_cfg = float(1.0 + 1.0 * np.clip(action[k + 1], -1.0, 1.0))  # [0.0, 2.0]

    if cfg.rate_limit_cfg and prev_musiccoca_cfg is not None and prev_audio_cfg is not None:
        max_dm = cfg.musiccoca_cfg_max_rate * max(step_dt, 1e-4)
        max_da = cfg.audio_cfg_max_rate * max(step_dt, 1e-4)
        musiccoca_cfg = float(
            np.clip(musiccoca_cfg, prev_musiccoca_cfg - max_dm, prev_musiccoca_cfg + max_dm)
        )
        audio_cfg = float(
            np.clip(audio_cfg, prev_audio_cfg - max_da, prev_audio_cfg + max_da)
        )

    return SteeringStepResult(
        u_next=u_next,
        delta_u=delta_u,
        actual_delta_u=actual_delta_u,
        weights=weights,
        z_curr=z_curr,
        p_curr=p_curr,
        musiccoca_cfg=musiccoca_cfg,
        audio_cfg=audio_cfg,
    )

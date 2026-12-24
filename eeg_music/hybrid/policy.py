"""Stage 4A: Online personalization policies (fixed height->pitch mapping invariant).

Compares three policies sharing a common ``select_action`` / ``update`` API:
1. ``FixedPolicy``: deterministic baseline.
2. ``GestureMusicPolicy``: contextual LinUCB-Boltzmann bandit on gesture + music only.
3. ``EegAwarePolicy``: contextual bandit augmented with ``poorSignal``-gated EEG features.

None of these policies ever alter the height -> pitch mapping.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np

from .mixer import DualPathMixer, DualPathMixerConfig


@dataclass(frozen=True)
class AccompanimentAction:
    action_id: int
    name: str
    ai_gain: float
    duck_db: float
    audio_cfg: float
    role: str
    style_bias: str

    def to_params(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "ai_gain": self.ai_gain,
            "duck_db": self.duck_db,
            "audio_cfg": self.audio_cfg,
            "role": self.role,
            "style_bias": self.style_bias,
        }


DEFAULT_ACTION_BANK: tuple[AccompanimentAction, ...] = (
    AccompanimentAction(0, "balanced_default", 0.65, 2.5, 1.5, "bass+drums+other", "neutral"),
    AccompanimentAction(1, "quiet_space", 0.35, 4.0, 1.2, "other", "sparse ambient"),
    AccompanimentAction(2, "soft_pad", 0.50, 3.0, 1.5, "other", "warm sustained pad"),
    AccompanimentAction(3, "gentle_pulse", 0.60, 2.5, 1.5, "bass+other", "gentle pulse"),
    AccompanimentAction(4, "rich_support", 0.78, 2.0, 1.8, "bass+drums+other", "full harmonic support"),
    AccompanimentAction(5, "tight_follow", 0.68, 2.5, 2.0, "bass+other", "tight call and response"),
    AccompanimentAction(6, "active_duet", 0.82, 1.5, 1.9, "bass+drums+other", "playful countermelody"),
)


@dataclass(frozen=True)
class PolicyObservation:
    # Gesture history features (4)
    pitch_stability: float = 1.0
    switch_rate: float = 0.0
    hover_duration_s: float = 0.0
    active_ratio: float = 1.0
    # Played music features (4)
    lead_rms: float = 0.0
    ai_rms: float = 0.0
    lead_to_ai_ratio: float = 1.0
    recent_chroma_compat: float = 0.5
    # EEG features (6) + signal quality
    attention: float = 50.0
    meditation: float = 50.0
    alpha_beta_ratio: float = 1.0
    theta_beta_ratio: float = 1.0
    delta_attention: float = 0.0
    delta_meditation: float = 0.0
    poor_signal: float = 0.0

    def gesture_music_vector(self) -> np.ndarray:
        return np.array(
            [
                np.clip(self.pitch_stability, 0.0, 1.0),
                math.tanh(max(0.0, self.switch_rate) / 2.0),
                math.tanh(max(0.0, self.hover_duration_s) / 4.0),
                np.clip(self.active_ratio, 0.0, 1.0),
                math.tanh(max(0.0, self.lead_rms) / 0.15),
                math.tanh(max(0.0, self.ai_rms) / 0.15),
                math.tanh(math.log1p(max(0.0, self.lead_to_ai_ratio)) / 2.0),
                np.clip(self.recent_chroma_compat, 0.0, 1.0),
            ],
            dtype=np.float64,
        )

    def eeg_vector(self, poor_signal_max: float = 25.0) -> tuple[np.ndarray, bool]:
        if not math.isfinite(self.poor_signal) or self.poor_signal > poor_signal_max:
            return np.zeros(6, dtype=np.float64), False
        vec = np.array(
            [
                (np.clip(self.attention, 0.0, 100.0) - 50.0) / 50.0,
                (np.clip(self.meditation, 0.0, 100.0) - 50.0) / 50.0,
                math.tanh(math.log(max(self.alpha_beta_ratio, 1e-3))),
                math.tanh(math.log(max(self.theta_beta_ratio, 1e-3))),
                np.clip(self.delta_attention / 50.0, -1.0, 1.0),
                np.clip(self.delta_meditation / 50.0, -1.0, 1.0),
            ],
            dtype=np.float64,
        )
        return vec, True

    def to_summary_dict(self, poor_signal_max: float = 25.0) -> dict[str, Any]:
        _, eeg_ok = self.eeg_vector(poor_signal_max=poor_signal_max)
        return {
            "pitch_stability": round(float(self.pitch_stability), 4),
            "switch_rate": round(float(self.switch_rate), 4),
            "hover_duration_s": round(float(self.hover_duration_s), 3),
            "active_ratio": round(float(self.active_ratio), 4),
            "lead_rms": round(float(self.lead_rms), 5),
            "ai_rms": round(float(self.ai_rms), 5),
            "lead_to_ai_ratio": round(float(self.lead_to_ai_ratio), 4),
            "recent_chroma_compat": round(float(self.recent_chroma_compat), 4),
            "attention": round(float(self.attention), 2),
            "meditation": round(float(self.meditation), 2),
            "alpha_beta_ratio": round(float(self.alpha_beta_ratio), 4),
            "theta_beta_ratio": round(float(self.theta_beta_ratio), 4),
            "poorSignal": round(float(self.poor_signal), 2),
            "eeg_valid": eeg_ok,
        }


@dataclass(frozen=True)
class PolicyDecision:
    action_id: int
    action: AccompanimentAction
    prob: float
    all_probs: list[float]
    context_dim: int
    eeg_valid: bool
    policy_name: str


def apply_policy_to_mixer(mixer: DualPathMixer, action: AccompanimentAction) -> None:
    """Apply policy response parameters to mixer without ever altering lead_gain or pitch."""
    old = mixer.config
    mixer.config = DualPathMixerConfig(
        sample_rate=old.sample_rate,
        lead_gain=old.lead_gain,
        ai_gain=float(action.ai_gain),
        duck_db=float(action.duck_db),
        duck_attack_ms=old.duck_attack_ms,
        duck_release_ms=old.duck_release_ms,
        ai_fade_ms=old.ai_fade_ms,
        limiter_ceiling=old.limiter_ceiling,
        lead_activity_rms=old.lead_activity_rms,
    )


def _softmax(scores: np.ndarray, temperature: float) -> np.ndarray:
    scaled = (scores - np.max(scores)) / max(temperature, 1e-6)
    exps = np.exp(np.clip(scaled, -50.0, 50.0))
    return exps / np.sum(exps)


class FixedPolicy:
    """Deterministic baseline policy always picking the default accompaniment action."""

    name = "fixed"

    def __init__(
        self,
        action_bank: tuple[AccompanimentAction, ...] = DEFAULT_ACTION_BANK,
        default_action_id: int = 0,
    ) -> None:
        self.action_bank = action_bank
        self.default_action_id = int(default_action_id)
        self.updates = 0

    def select_action(self, obs: PolicyObservation) -> PolicyDecision:
        n = len(self.action_bank)
        probs = [0.0] * n
        probs[self.default_action_id] = 1.0
        _, eeg_ok = obs.eeg_vector()
        return PolicyDecision(
            action_id=self.default_action_id,
            action=self.action_bank[self.default_action_id],
            prob=1.0,
            all_probs=probs,
            context_dim=0,
            eeg_valid=eeg_ok,
            policy_name=self.name,
        )

    def update(self, obs: PolicyObservation, decision: PolicyDecision, reward: float) -> dict[str, Any]:
        self.updates += 1
        return {"policy": self.name, "updates": self.updates, "reward": float(reward)}


class _ContextualBanditBase:
    """Ridge LinUCB-Boltzmann contextual bandit with floor exploration for unbiased IPS."""

    name = "contextual_bandit"

    def __init__(
        self,
        action_bank: tuple[AccompanimentAction, ...] = DEFAULT_ACTION_BANK,
        *,
        l2_reg: float = 1.0,
        eeg_l2_reg: float = 4.0,
        ucb_alpha: float = 0.35,
        temperature: float = 0.35,
        epsilon: float = 0.12,
        poor_signal_max: float = 25.0,
        seed: int = 0,
    ) -> None:
        self.action_bank = action_bank
        self.k = len(action_bank)
        self.l2_reg = float(l2_reg)
        self.eeg_l2_reg = float(eeg_l2_reg)
        self.ucb_alpha = float(ucb_alpha)
        self.temperature = float(temperature)
        self.epsilon = float(np.clip(epsilon, 0.0, 0.5))
        self.poor_signal_max = float(poor_signal_max)
        self.rng = np.random.default_rng(seed)

        self.dim = self._context_dim()
        reg_diag = self._reg_diagonal()
        self._A = [np.diag(reg_diag.copy()) for _ in range(self.k)]
        self._b = [np.zeros(self.dim, dtype=np.float64) for _ in range(self.k)]
        self.updates = 0

    def _context_dim(self) -> int:
        raise NotImplementedError

    def _reg_diagonal(self) -> np.ndarray:
        return np.full(self.dim, self.l2_reg, dtype=np.float64)

    def _featurize(self, obs: PolicyObservation) -> tuple[np.ndarray, bool]:
        raise NotImplementedError

    def action_probs(self, x: np.ndarray) -> np.ndarray:
        scores = np.empty(self.k, dtype=np.float64)
        for a in range(self.k):
            A_inv_b = np.linalg.solve(self._A[a], self._b[a])
            mean = float(np.dot(x, A_inv_b))
            A_inv_x = np.linalg.solve(self._A[a], x)
            bonus = self.ucb_alpha * math.sqrt(max(0.0, float(np.dot(x, A_inv_x))))
            scores[a] = mean + bonus
        p_soft = _softmax(scores, self.temperature)
        probs = (1.0 - self.epsilon) * p_soft + (self.epsilon / float(self.k))
        probs = probs / np.sum(probs)
        return probs

    def select_action(self, obs: PolicyObservation) -> PolicyDecision:
        x, eeg_ok = self._featurize(obs)
        probs = self.action_probs(x)
        action_id = int(self.rng.choice(self.k, p=probs))
        return PolicyDecision(
            action_id=action_id,
            action=self.action_bank[action_id],
            prob=float(probs[action_id]),
            all_probs=[float(p) for p in probs],
            context_dim=self.dim,
            eeg_valid=eeg_ok,
            policy_name=self.name,
        )

    def update(
        self,
        obs: PolicyObservation,
        decision: PolicyDecision,
        reward: float,
    ) -> dict[str, Any]:
        x, _ = self._featurize(obs)
        a = int(decision.action_id)
        r = float(reward)
        self._A[a] += np.outer(x, x)
        self._b[a] += r * x
        self.updates += 1
        theta = np.linalg.solve(self._A[a], self._b[a])
        pred = float(np.dot(x, theta))
        return {
            "policy": self.name,
            "action_id": a,
            "reward": r,
            "pred_after": round(pred, 4),
            "updates": self.updates,
        }


class GestureMusicPolicy(_ContextualBanditBase):
    """Contextual bandit using ONLY gesture history and played music features."""

    name = "gesture_music"

    def _context_dim(self) -> int:
        return 1 + 8  # bias + 8 gesture/music features

    def _featurize(self, obs: PolicyObservation) -> tuple[np.ndarray, bool]:
        gm = obs.gesture_music_vector()
        x = np.concatenate(([1.0], gm))
        _, eeg_ok = obs.eeg_vector(poor_signal_max=self.poor_signal_max)
        return x, eeg_ok


class EegAwarePolicy(_ContextualBanditBase):
    """Contextual bandit using gesture + music + poorSignal-gated EEG features."""

    name = "eeg_aware"

    def _context_dim(self) -> int:
        return 1 + 8 + 1 + 6  # bias + 8 GM + eeg_valid indicator + 6 gated EEG features

    def _reg_diagonal(self) -> np.ndarray:
        # Stronger shrinkage on EEG weights prevents overfitting when EEG is uninformative
        diag = np.full(self.dim, self.l2_reg, dtype=np.float64)
        diag[9:] = self.eeg_l2_reg
        return diag

    def _featurize(self, obs: PolicyObservation) -> tuple[np.ndarray, bool]:
        gm = obs.gesture_music_vector()
        eeg, eeg_ok = obs.eeg_vector(poor_signal_max=self.poor_signal_max)
        valid_flag = 1.0 if eeg_ok else 0.0
        x = np.concatenate(([1.0], gm, [valid_flag], eeg))
        return x, eeg_ok

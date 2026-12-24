"""Dual-path mixer with smooth AI ducking and click-free underrun fade/resume."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np


@dataclass(frozen=True)
class DualPathMixerConfig:
    sample_rate: int = 48000
    lead_gain: float = 1.0
    ai_gain: float = 0.65
    duck_db: float = 2.5
    duck_attack_ms: float = 30.0
    duck_release_ms: float = 250.0
    ai_fade_ms: float = 50.0
    limiter_ceiling: float = 0.98
    lead_activity_rms: float = 0.015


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


class DualPathMixer:
    """Combines local lead audio and remote AI backing without ever blocking lead.

    Features:
    - Independent lead/AI gains (default ``lead_gain=1.0``, ``ai_gain=0.65``).
    - Smooth ``duck_db`` dynamic attenuation on the AI channel when lead is active.
    - Click-free fade-out to zero on AI underrun/disconnect (``ai_block=None``)
      and smooth fade-in when AI frames resume.
    """

    def __init__(self, config: DualPathMixerConfig | None = None) -> None:
        self.config = config if config is not None else DualPathMixerConfig()
        self._duck_env: float = 0.0
        self._lead_env: float = 0.0
        self._ai_fade_gain: float = 0.0
        self._last_ai_sample: np.ndarray = np.zeros(2, dtype=np.float32)
        self._was_underrun: bool = True

    def reset(self) -> None:
        self._duck_env = 0.0
        self._lead_env = 0.0
        self._ai_fade_gain = 0.0
        self._last_ai_sample = np.zeros(2, dtype=np.float32)
        self._was_underrun = True

    def _compute_duck_curve(self, lead_stereo: np.ndarray) -> np.ndarray:
        cfg = self.config
        n = lead_stereo.shape[0]
        if n == 0 or cfg.duck_db <= 0.0:
            return np.ones(n, dtype=np.float32)

        sr = float(cfg.sample_rate)
        # Compute short-window RMS in 5 ms sub-blocks for crisp yet smooth envelope following
        sub = max(16, int(round(0.005 * sr)))
        mono = lead_stereo.mean(axis=1).astype(np.float64)
        tau_att = max(1e-4, cfg.duck_attack_ms / 1000.0)
        tau_rel = max(1e-4, cfg.duck_release_ms / 1000.0)
        alpha_att = math.exp(-sub / (tau_att * sr))
        alpha_rel = math.exp(-sub / (tau_rel * sr))

        env_pts = np.empty((n + sub - 1) // sub + 1, dtype=np.float64)
        x_pts = np.empty_like(env_pts)
        env = self._duck_env
        env_pts[0] = env
        x_pts[0] = 0.0

        k = 1
        for start in range(0, n, sub):
            end = min(n, start + sub)
            chunk = mono[start:end]
            rms = float(np.sqrt(np.mean(chunk * chunk)))
            target = 1.0 if rms >= cfg.lead_activity_rms else 0.0
            if end - start == sub:
                alpha = alpha_att if target > env else alpha_rel
            else:
                dt = float(end - start)
                alpha = math.exp(-dt / ((tau_att if target > env else tau_rel) * sr))
            env = alpha * env + (1.0 - alpha) * target
            env_pts[k] = env
            x_pts[k] = float(end)
            k += 1

        self._duck_env = float(env)
        sample_env = np.interp(np.arange(n, dtype=np.float64), x_pts[:k], env_pts[:k])
        db_curve = -cfg.duck_db * sample_env
        return (10.0 ** (db_curve / 20.0)).astype(np.float32)

    def _compute_ai_fade(
        self, n: int, has_ai: bool, ai_raw: np.ndarray | None
    ) -> tuple[np.ndarray, np.ndarray]:
        cfg = self.config
        fade_samples = max(1, int(round(cfg.ai_fade_ms * cfg.sample_rate / 1000.0)))
        step = 1.0 / float(fade_samples)

        if has_ai and ai_raw is not None:
            start_g = self._ai_fade_gain
            if start_g >= 1.0 - 1e-6:
                fade_curve = np.ones(n, dtype=np.float32)
                self._ai_fade_gain = 1.0
            else:
                end_g = min(1.0, start_g + n * step)
                ramp_len = min(n, int(math.ceil((1.0 - start_g) / step)))
                fade_curve = np.ones(n, dtype=np.float32)
                if ramp_len > 0:
                    t = np.linspace(start_g, min(1.0, start_g + ramp_len * step), ramp_len, dtype=np.float64)
                    # Smooth cosine ease between start_g and target
                    fade_curve[:ramp_len] = t.astype(np.float32)
                self._ai_fade_gain = float(end_g)
            self._was_underrun = False
            self._last_ai_sample = ai_raw[-1].copy()
            return ai_raw, fade_curve

        # Underrun / disconnect: smoothly ramp held tail sample to zero with zero click!
        start_g = self._ai_fade_gain
        if start_g <= 1e-6:
            self._ai_fade_gain = 0.0
            self._last_ai_sample = np.zeros(2, dtype=np.float32)
            self._was_underrun = True
            return np.zeros((n, 2), dtype=np.float32), np.zeros(n, dtype=np.float32)

        ramp_len = min(n, int(math.ceil(start_g / step)))
        fade_curve = np.zeros(n, dtype=np.float32)
        if ramp_len > 0:
            u = (np.arange(1, ramp_len + 1, dtype=np.float64)) / float(max(ramp_len, 1))
            if n >= ramp_len and start_g > 0:
                # Cosine fade from start_g down to 0.0 over ramp_len
                fade_curve[:ramp_len] = (start_g * 0.5 * (1.0 + np.cos(math.pi * u))).astype(
                    np.float32
                )
                end_g = 0.0
            else:
                end_g = max(0.0, start_g - n * step)
                fade_curve[:n] = np.linspace(start_g, end_g, n, dtype=np.float32)
        else:
            end_g = 0.0
        self._ai_fade_gain = float(end_g)
        self._was_underrun = True

        # Decay the held last AI sample smoothly toward 0 (avoids DC offset & clicks)
        held = np.repeat(self._last_ai_sample[None, :], n, axis=0).astype(np.float32)
        if end_g <= 1e-6:
            self._last_ai_sample = np.zeros(2, dtype=np.float32)
        else:
            self._last_ai_sample = (self._last_ai_sample * float(fade_curve[-1] / start_g)).astype(
                np.float32
            )
        return held, fade_curve

    def mix_block(
        self,
        lead_block: np.ndarray,
        ai_block: np.ndarray | None,
    ) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
        """Mix a clean local lead block with an optional remote AI backing block.

        Returns ``(mix_block, effective_ai_block, status)``.
        Local ``lead_block`` is NEVER muted, blocked, or delayed by AI state.
        """
        cfg = self.config
        lead_stereo = _as_stereo_float32(lead_block)
        n = lead_stereo.shape[0]
        if n == 0:
            empty = np.zeros((0, 2), dtype=np.float32)
            return empty, empty, {
                "underrun": ai_block is None,
                "lead_rms": 0.0,
                "ai_rms_raw": 0.0,
                "ai_rms_effective": 0.0,
                "duck_gain_db": 0.0,
                "ai_fade_gain": self._ai_fade_gain,
                "limited": False,
            }

        underrun = ai_block is None
        ai_raw: np.ndarray | None = None
        if not underrun:
            arr = _as_stereo_float32(ai_block)
            if arr.shape[0] != n:
                raise ValueError(
                    f"AI block length ({arr.shape[0]}) != lead block length ({n})"
                )
            if not np.all(np.isfinite(arr)):
                underrun = True
            else:
                ai_raw = arr

        # 1. Local lead path (strictly uninterrupted)
        lead_scaled = (lead_stereo * np.float32(cfg.lead_gain)).astype(np.float32)
        lead_rms = float(np.sqrt(np.mean(lead_scaled.astype(np.float64) ** 2)))
        ai_rms_raw = (
            float(np.sqrt(np.mean(ai_raw.astype(np.float64) ** 2)))
            if ai_raw is not None
            else 0.0
        )

        # 2. Smooth dynamic ducking + underrun fade/resume on AI channel
        duck_curve = self._compute_duck_curve(lead_scaled)
        ai_sig, fade_curve = self._compute_ai_fade(n, not underrun, ai_raw)
        effective_ai = (
            ai_sig * (np.float32(cfg.ai_gain) * fade_curve * duck_curve)[:, None]
        ).astype(np.float32)

        ai_rms_eff = float(np.sqrt(np.mean(effective_ai.astype(np.float64) ** 2)))
        duck_gain_db = -cfg.duck_db * self._duck_env

        # 3. Sum with safe peak ceiling
        mix = (lead_scaled + effective_ai).astype(np.float32)
        peak = float(np.max(np.abs(mix)))
        limited = False
        if peak > cfg.limiter_ceiling and peak > 1e-8:
            mix *= np.float32(cfg.limiter_ceiling / peak)
            limited = True

        status = {
            "underrun": underrun,
            "lead_rms": round(lead_rms, 6),
            "ai_rms_raw": round(ai_rms_raw, 6),
            "ai_rms_effective": round(ai_rms_eff, 6),
            "duck_gain_db": round(float(duck_gain_db), 3),
            "ai_fade_gain": round(float(self._ai_fade_gain), 4),
            "limited": limited,
        }
        return mix, effective_ai, status

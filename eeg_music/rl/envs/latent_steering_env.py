"""Latent-Space Steering Environment for Full-Duplex Music Generation (MRT3 / MRT2).

Freezes the generative audio backbone and trains a lightweight RL Actor to
steer the continuous MusicCoCa style manifold and dynamic CFG guidance scales.

Key design choices to prevent policy collapse and OOD input jitter:
1. Incremental velocity action: u_t = clip(u_{t-1} + eta * tanh(a_vel), -1, 1)
   guarantees temporal smoothness by architecture.
2. Simplex anchor projection: w_t = softmax(u_t / temp) keeps the conditioning
   vector z_t = sum_i w_{t,i} * anchor_i strictly on the valid MusicCoCa manifold.
3. Multi-scale inverted-U reward:
   - r_align: cosine similarity to target style (user prompt + continuous EEG)
   - r_flow:  -(||z_t - z_{t-1}|| - delta_star)^2 (prevents static drone & jumps)
   - r_seam:  acoustic boundary continuity (or surrogate jitter-aware penalty)
   - r_guidance: adapts audio CFG down when hardware/MIDI input jitter is high
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import gymnasium as gym
import numpy as np

from eeg_music.rl.envs.steering_control import (
    DEFAULT_STYLE_ANCHORS,
    LatentSteeringConfig,
    apply_steering_action,
    build_steering_obs,
    normalize_vec,
    text_target_weights,
)
from eeg_music.rl.envs.steering_control import (
    cosine_sim as _cosine_sim,
)
from eeg_music.rl.envs.steering_control import (
    softmax as _softmax,
)
from eeg_music.rl.rewards.audio_reward import AudioRewardConfig, AudioRewardEvaluator


def compute_audio_seam_distance(prev_pcm: np.ndarray, curr_pcm: np.ndarray) -> float:
    """Measure acoustic discontinuity at the chunk boundary (~50ms seam).

    Args:
        prev_pcm: Float32 stereo/mono waveform of chunk t-1, shape (N, C) or (N,).
        curr_pcm: Float32 stereo/mono waveform of chunk t, shape (N, C) or (N,).
    """
    if prev_pcm.ndim == 2:
        prev_mono = prev_pcm.mean(axis=1)
    else:
        prev_mono = prev_pcm
    if curr_pcm.ndim == 2:
        curr_mono = curr_pcm.mean(axis=1)
    else:
        curr_mono = curr_pcm

    tail = prev_mono[-min(2400, len(prev_mono)) :]
    head = curr_mono[: min(2400, len(curr_mono))]
    if len(tail) == 0 or len(head) == 0:
        return 0.0

    # RMS energy jump
    rms_tail = float(np.sqrt(np.mean(tail**2) + 1e-8))
    rms_head = float(np.sqrt(np.mean(head**2) + 1e-8))
    rms_jump = abs(rms_head - rms_tail) / max(rms_tail, rms_head, 1e-4)

    # Log-magnitude spectrum jump
    win = min(len(tail), len(head), 1024)
    spec_tail = np.log1p(np.abs(np.fft.rfft(tail[-win:] * np.hanning(win))))
    spec_head = np.log1p(np.abs(np.fft.rfft(head[:win] * np.hanning(win))))
    spec_diff = float(np.mean((spec_head - spec_tail) ** 2))

    return float(0.5 * rms_jump + 0.5 * np.tanh(spec_diff))


class LatentSteeringEnv(gym.Env):
    """Gymnasium environment for continuous latent-space steering."""

    metadata = {"render_modes": []}

    def __init__(
        self,
        config: LatentSteeringConfig | None = None,
        anchor_embeddings: np.ndarray | None = None,
        audio_evaluator: Callable[
            [np.ndarray, float, float, np.ndarray | None],
            tuple[np.ndarray | None, float],
        ]
        | None = None,
        audio_reward_config: AudioRewardConfig | None = None,
    ) -> None:
        super().__init__()
        self.config = config or LatentSteeringConfig()
        k = self.config.num_anchors
        d = self.config.embed_dim

        if anchor_embeddings is not None:
            if anchor_embeddings.shape[0] != k:
                raise ValueError(
                    f"Expected {k} anchor embeddings, got {anchor_embeddings.shape[0]}"
                )
            self.anchors = anchor_embeddings.astype(np.float32)
            self.config.embed_dim = int(self.anchors.shape[1])
        else:
            # Orthonormal-ish synthetic style manifold for fast offline pre-training
            rng = np.random.default_rng(42)
            raw = rng.standard_normal((k, d)).astype(np.float32)
            q, _ = np.linalg.qr(raw.T)
            self.anchors = q.T[:k].astype(np.float32)

        self.audio_evaluator = audio_evaluator
        self.reward_evaluator = AudioRewardEvaluator(config=audio_reward_config)

        obs_dim = 3 * k + 7
        act_dim = k + 2
        self.observation_space = gym.spaces.Box(
            low=-np.inf, high=np.inf, shape=(obs_dim,), dtype=np.float32
        )
        self.action_space = gym.spaces.Box(
            low=-1.0, high=1.0, shape=(act_dim,), dtype=np.float32
        )

        self._rng = np.random.default_rng(0)
        self._u = np.zeros(k, dtype=np.float32)
        self._delta_u = np.zeros(k, dtype=np.float32)
        self._z_prev = np.zeros(self.config.embed_dim, dtype=np.float32)
        self._p_prev: np.ndarray | None = None
        self._prev_musiccoca_cfg: float | None = None
        self._prev_audio_cfg: float | None = None
        self._prev_audio: np.ndarray | None = None
        self._steps = 0

        # Simulated trajectory state (used in surrogate mode)
        self._attention = 50.0
        self._meditation = 50.0
        self._distance = 0.5
        self._prev_distance = 0.5
        self._jitter = 0.0
        self._note_density = 0.2
        self._prompt = self.anchors[0]

    def _compute_target_weights(self) -> np.ndarray:
        return text_target_weights(
            self.anchors, self._prompt, self._attention, self._meditation
        )

    def observe_replay(self, attention: float, meditation: float) -> np.ndarray:
        """Override simulated sensors with the fixed V0 replay conditions."""
        self._attention = attention
        self._meditation = meditation
        self._distance = self._prev_distance = 0.5
        self._jitter = self._note_density = 0.0
        return self._get_obs()

    def _get_obs(self) -> np.ndarray:
        target_w = self._compute_target_weights()
        return build_steering_obs(
            u=self._u,
            delta_u=self._delta_u,
            target_w=target_w,
            distance=self._distance,
            delta_distance=self._distance - self._prev_distance,
            jitter=self._jitter,
            note_density=self._note_density,
            attention=self._attention,
            meditation=self._meditation,
        )

    def _weights_to_embedding(self, weights: np.ndarray) -> np.ndarray:
        return normalize_vec(weights @ self.anchors)

    def _step_simulator(self) -> None:
        """Simulate realistic hardware sensor + EEG dynamics with OOD jumps."""
        # Smooth EEG drift + occasional regime shift
        if self._rng.random() < 0.05:
            self._attention = float(self._rng.uniform(15.0, 90.0))
            self._meditation = float(self._rng.uniform(15.0, 90.0))
        else:
            self._attention = float(
                np.clip(self._attention + self._rng.normal(0.0, 2.5), 0.0, 100.0)
            )
            self._meditation = float(
                np.clip(self._meditation + self._rng.normal(0.0, 2.5), 0.0, 100.0)
            )

        # Simulate ultrasonic / MIDI sensor with occasional step jumps & jitter bursts
        self._prev_distance = self._distance
        if self._rng.random() < 0.08:
            # OOD step jump (abrupt hand movement or sensor glitch)
            self._distance = float(self._rng.uniform(0.0, 1.0))
            self._jitter = float(self._rng.uniform(0.6, 1.0))
        else:
            self._distance = float(
                np.clip(self._distance + self._rng.normal(0.0, 0.04), 0.0, 1.0)
            )
            self._jitter = float(
                np.clip(0.7 * self._jitter + 0.3 * abs(self._distance - self._prev_distance) * 5.0, 0.0, 1.0)
            )

        self._note_density = float(
            np.clip(0.8 * self._note_density + 0.2 * self._rng.uniform(0.0, 0.8), 0.0, 1.0)
        )

    def reset(
        self, *, seed: int | None = None, options: dict | None = None
    ) -> tuple[np.ndarray, dict]:
        super().reset(seed=seed)
        if seed is not None:
            self._rng = np.random.default_rng(seed)

        k = self.config.num_anchors
        self._steps = 0
        self._attention = float(self._rng.uniform(30.0, 70.0))
        self._meditation = float(self._rng.uniform(30.0, 70.0))
        self._distance = float(self._rng.uniform(0.2, 0.8))
        self._prev_distance = self._distance
        self._jitter = 0.05
        self._note_density = 0.2

        # Training samples actual text embeddings from the anchor bank. Replay
        # can supply an arbitrary normalized prompt from the live encoder.
        prompt = (options or {}).get("prompt_emb")
        if prompt is None:
            prompt = self.anchors[int(self._rng.integers(0, k))]
        self._prompt = np.asarray(prompt, dtype=np.float32).copy()
        if self._prompt.shape != (self.anchors.shape[1],) or not np.isclose(
            np.linalg.norm(self._prompt), 1.0, atol=1e-4
        ):
            raise ValueError("Expected a unit text embedding matching anchor dimensions")

        self._u = np.zeros(k, dtype=np.float32)
        self._delta_u = np.zeros(k, dtype=np.float32)
        w0 = _softmax(self._u, temp=self.config.softmax_temp)
        self._z_prev = self._weights_to_embedding(w0)
        self._p_prev = None
        self._prev_musiccoca_cfg = None
        self._prev_audio_cfg = None
        self._prev_audio = None
        self.reward_evaluator.reset(prompt_emb=self._prompt)

        return self._get_obs(), {"weights": w0}

    def step(self, action: np.ndarray) -> tuple[np.ndarray, float, bool, bool, dict]:
        cfg = self.config
        target_weights = self._compute_target_weights()
        z_target = self._weights_to_embedding(target_weights)

        ctrl = apply_steering_action(
            u_prev=self._u,
            raw_action=action,
            anchors=self.anchors,
            cfg=cfg,
            prompt_emb=self._prompt,
            prev_p=self._p_prev,
            prev_musiccoca_cfg=self._prev_musiccoca_cfg,
            prev_audio_cfg=self._prev_audio_cfg,
        )
        z_curr = ctrl.z_curr
        musiccoca_cfg = ctrl.musiccoca_cfg
        audio_cfg = ctrl.audio_cfg
        weights = ctrl.weights

        # 1. Target alignment
        r_align = _cosine_sim(z_curr, z_target)

        # 2. Mid-scale inverted-U flow reward (discourage static drone AND large jumps)
        step_dist = float(np.linalg.norm(z_curr - self._z_prev))
        r_flow = -((step_dist - cfg.delta_star) ** 2) * 10.0

        # 3. Acoustic seam continuity & guidance adaptation
        curr_audio: np.ndarray | None = None
        if self.audio_evaluator is not None:
            curr_audio, seam_dist = self.audio_evaluator(
                z_curr, musiccoca_cfg, audio_cfg, self._prev_audio
            )
            self._prev_audio = curr_audio
            r_seam = -seam_dist
        else:
            # Surrogate seam penalty: high step_dist or high audio_cfg under high jitter
            surrogate_seam = step_dist + 0.5 * self._jitter * (audio_cfg / 2.0)
            r_seam = -surrogate_seam

        # Encourage lowering audio_cfg when input jitter is high, raising when smooth
        ideal_audio_cfg = 1.8 * (1.0 - self._jitter)
        r_guidance = -abs(audio_cfg - ideal_audio_cfg) / 2.0

        info: dict[str, object] = {
            "weights": weights,
            "u": ctrl.u_next.copy(),
            "target": target_weights,
            "z": z_curr,
            "musiccoca_cfg": musiccoca_cfg,
            "audio_cfg": audio_cfg,
            "step_dist": step_dist,
            "r_align": r_align,
            "r_flow": r_flow,
            "r_seam": r_seam,
            "r_guidance": r_guidance,
        }

        if self.audio_evaluator is not None and curr_audio is not None:
            metrics = self.reward_evaluator.step(
                pcm=curr_audio,
                z_curr=z_curr,
                musiccoca_cfg=musiccoca_cfg,
                audio_cfg=audio_cfg,
                prompt_emb=self._prompt,
            )
            reward = metrics.reward
            info.update(
                {
                    "r_seam": -metrics.seam,
                    "r_flow": metrics.flow,
                    "r_prompt": metrics.prompt_align,
                    "r_cfg": -metrics.cfg_penalty,
                    "r_fault": -metrics.fault,
                    "d_z": metrics.d_z,
                    "d_a": metrics.d_a,
                }
            )
        else:
            reward = (
                cfg.w_align * r_align
                + cfg.w_flow * r_flow
                + cfg.w_seam * r_seam
                + cfg.w_guidance * r_guidance
            )

        # Advance state
        self._u = ctrl.u_next
        self._delta_u = ctrl.actual_delta_u
        self._z_prev = z_curr
        self._p_prev = ctrl.p_curr
        self._prev_musiccoca_cfg = musiccoca_cfg
        self._prev_audio_cfg = audio_cfg
        self._steps += 1
        self._step_simulator()

        terminated = False
        truncated = self._steps >= cfg.max_steps

        return self._get_obs(), float(reward), terminated, truncated, info

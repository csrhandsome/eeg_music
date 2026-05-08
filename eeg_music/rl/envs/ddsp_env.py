"""DDSP EEG Environment for Reinforcement Learning

This environment uses DDSP audio synthesis with 6D action space:
- a0~a3: Timbre weights for 4 models (Violin/Saxophone/Flute/Trumpet)
- a4: Articulation (0=plucked, 1=bowed)
- a5: Vibrato depth (0=straight, 1=heavy vibrato)

State space: current_action (6) + prev_action (6) + sensor (4) + eeg (5) = 21 dimensions
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable

import numpy as np

from eeg_music.rl.audio_backend import AudioBackend, NullAudioBackend
from eeg_music.rl.utils.state import StateBuilder, StateInput, StateSpec


@dataclass
class DdspEnvConfig:
    """Configuration for DDSP EEG Environment"""

    step_duration: float = 2.0  # Wait time after playing note
    reward_mode: str = "calm"  # "calm" or "focus"
    smooth_lambda: float = 0.1  # Smoothness penalty weight
    action_dim: int = 6  # DDSP action dimension
    include_imu: bool = False
    max_steps: int | None = None

    # Default frequency for training (can be varied during composition)
    default_freq: float = 440.0  # A4


class DdspEEGEnv:
    """
    DDSP EEG Environment - Uses 6D action space for DDSP synthesis

    Action space: 6D continuous action [a0, a1, a2, a3, a4, a5]
        - a0~a3: Timbre weights (will be softmax normalized)
        - a4: Articulation (0=plucked, 1=bowed)
        - a5: Vibrato depth (0=straight, 1=heavy vibrato)

    State space: current_action (6) + prev_action (6) + sensor (4) + eeg (5) = 21 dimensions
    """

    def __init__(
        self,
        sensor_reader: object | None = None,
        eeg_reader: object | None = None,
        sensor_provider: Callable[[], dict] | None = None,
        eeg_provider: Callable[[], dict] | None = None,
        imu_provider: Callable[[], float] | None = None,
        audio_backend: AudioBackend | None = None,
        config: DdspEnvConfig | None = None,
    ) -> None:
        self.sensor_reader = sensor_reader
        self.eeg_reader = eeg_reader
        self.sensor_provider = sensor_provider
        self.eeg_provider = eeg_provider
        self.imu_provider = imu_provider

        self.config = config or DdspEnvConfig()
        self.audio_backend = audio_backend or NullAudioBackend()

        # Initialize action state
        # Default: balanced timbre, medium articulation, low vibrato
        self.current_action = np.array([0.25, 0.25, 0.25, 0.25, 0.5, 0.2], dtype=np.float32)
        self.prev_action = np.zeros(self.config.action_dim, dtype=np.float32)
        self.prev_distance: float | None = None
        self.prev_eeg_data: dict | None = None
        self.steps = 0

        self.state_builder = StateBuilder(
            StateSpec(
                include_imu=self.config.include_imu,
                action_dim=self.config.action_dim
            )
        )

    def reset(self, *, seed: int | None = None) -> tuple[np.ndarray, dict]:
        """Reset environment to initial state"""
        if seed is not None:
            np.random.seed(seed)

        # Reset to default action with small random perturbation
        self.current_action = np.array([0.25, 0.25, 0.25, 0.25, 0.5, 0.2], dtype=np.float32)
        self.current_action += np.random.randn(self.config.action_dim).astype(np.float32) * 0.01
        self.current_action = np.clip(self.current_action, 0.0, 1.0)

        self.prev_action = np.zeros(self.config.action_dim, dtype=np.float32)
        self.prev_distance = None
        self.prev_eeg_data = None
        self.steps = 0

        sensor_data = self._read_sensor_data()
        eeg_data = self._read_eeg_data()
        self.prev_eeg_data = eeg_data

        obs = self.state_builder.build(
            StateInput(
                sensor_data=sensor_data,
                eeg_data=eeg_data,
                current_action=self.current_action,
                prev_action=self.prev_action,
                prev_distance=self.prev_distance,
                include_imu=self.config.include_imu,
            )
        )
        info = {
            "current_action": self.current_action.copy(),
            "sensor_data": sensor_data,
            "eeg_data": eeg_data,
        }
        return obs, info

    def step(self, action: np.ndarray) -> tuple[np.ndarray, float, bool, bool, dict]:
        """Execute one step in the environment

        Args:
            action: 6D action array [a0, a1, a2, a3, a4, a5]

        Returns:
            observation, reward, terminated, truncated, info
        """
        self.steps += 1

        # Ensure action is in valid range [0, 1]
        action = np.asarray(action, dtype=np.float32).reshape(self.config.action_dim)
        action = np.clip(action, 0.0, 1.0)

        # Update current action
        self.current_action = action

        # Synthesize and play audio using DDSP
        # The audio backend should handle DDSP synthesis
        waveform = self.audio_backend.synthesize(
            freq=self.config.default_freq,
            action=self.current_action,
            duration=self.config.step_duration,
        )
        self.audio_backend.play(waveform)

        # Wait for audio playback
        time.sleep(self.config.step_duration)

        # Read new sensor and EEG data
        sensor_data = self._read_sensor_data()
        eeg_data = self._read_eeg_data()

        # Compute reward based on reward_mode
        reward = self._compute_reward(eeg_data, self.prev_eeg_data, action)

        # Build new observation
        obs = self.state_builder.build(
            StateInput(
                sensor_data=sensor_data,
                eeg_data=eeg_data,
                current_action=self.current_action,
                prev_action=self.prev_action,
                prev_distance=self.prev_distance,
                include_imu=self.config.include_imu,
            )
        )

        # Update state
        self.prev_action = action
        self.prev_distance = sensor_data.get("distance", self.prev_distance)
        self.prev_eeg_data = eeg_data

        # Check if episode is done
        terminated = False
        truncated = False
        if self.config.max_steps is not None and self.steps >= self.config.max_steps:
            truncated = True

        info = {
            "current_action": self.current_action.copy(),
            "sensor_data": sensor_data,
            "eeg_data": eeg_data,
            "reward": reward,
        }
        return obs, reward, terminated, truncated, info

    def _read_sensor_data(self) -> dict:
        """Read sensor data from reader or provider"""
        if self.sensor_provider is not None:
            data = self.sensor_provider()
            return self._inject_imu(data)

        if self.sensor_reader is None:
            return self._inject_imu({})

        serial = getattr(self.sensor_reader, "serial", None)
        if serial is not None and getattr(serial, "in_waiting", 0):
            raw_line = serial.readline()
            try:
                line = raw_line.decode("utf-8").strip()
            except Exception:
                line = raw_line.decode("latin1", errors="replace").strip()
            parse_fn = getattr(self.sensor_reader, "_parse_data", None)
            if callable(parse_fn):
                parse_fn(line)
        current = getattr(self.sensor_reader, "current_data", {})
        data = current if isinstance(current, dict) else {}
        return self._inject_imu(data)

    def _read_eeg_data(self) -> dict:
        """Read EEG data from reader or provider"""
        if self.eeg_provider is not None:
            return self.eeg_provider()
        if self.eeg_reader is None:
            return {}
        current = getattr(self.eeg_reader, "current_data", {})
        return current if isinstance(current, dict) else {}

    def _inject_imu(self, data: dict) -> dict:
        """Inject IMU data if enabled"""
        if not self.config.include_imu:
            return data
        if self.imu_provider is None:
            data.setdefault("imu_trigger", 0.0)
            return data
        data = dict(data)
        data["imu_trigger"] = float(self.imu_provider())
        return data

    def _compute_reward(
        self,
        eeg_data: dict,
        prev_eeg_data: dict | None,
        action: np.ndarray
    ) -> float:
        """
        Compute reward based on reward_mode

        Calm mode: Maximize alpha/beta
        Focus mode: Maximize beta/(alpha+theta)
        """
        if not eeg_data or not prev_eeg_data:
            return 0.0

        # Extract EEG data
        low_alpha = float(eeg_data.get("lowAlpha", 0.0))
        high_alpha = float(eeg_data.get("highAlpha", 0.0))
        low_beta = float(eeg_data.get("lowBeta", 0.0))
        high_beta = float(eeg_data.get("highBeta", 0.0))
        theta = float(eeg_data.get("theta", 0.0))

        prev_low_alpha = float(prev_eeg_data.get("lowAlpha", 0.0))
        prev_high_alpha = float(prev_eeg_data.get("highAlpha", 0.0))
        prev_low_beta = float(prev_eeg_data.get("lowBeta", 0.0))
        prev_high_beta = float(prev_eeg_data.get("highBeta", 0.0))
        prev_theta = float(prev_eeg_data.get("theta", 0.0))

        alpha_total = low_alpha + high_alpha
        beta_total = low_beta + high_beta
        prev_alpha_total = prev_low_alpha + prev_high_alpha
        prev_beta_total = prev_low_beta + prev_high_beta

        # Compute metric change based on reward mode
        if self.config.reward_mode == "calm":
            # Goal: Maximize alpha/beta
            current_metric = alpha_total / (beta_total + 1e-6)
            prev_metric = prev_alpha_total / (prev_beta_total + 1e-6)
        elif self.config.reward_mode == "focus":
            # Goal: Maximize beta/(alpha+theta)
            current_metric = beta_total / (alpha_total + theta + 1e-6)
            prev_metric = prev_beta_total / (prev_alpha_total + prev_theta + 1e-6)
        else:
            raise ValueError(f"Unknown reward mode: {self.config.reward_mode}")

        metric_change = current_metric - prev_metric

        # Smoothness penalty (encourage small actions)
        smooth_penalty = self.config.smooth_lambda * float(np.linalg.norm(action))

        reward = metric_change - smooth_penalty
        return reward

    def set_reward_mode(self, mode: str):
        """Dynamically switch reward mode"""
        if mode not in ["calm", "focus"]:
            raise ValueError(f"Invalid mode: {mode}. Must be 'calm' or 'focus'")
        self.config.reward_mode = mode
        print(f"Reward mode set to: {mode}")

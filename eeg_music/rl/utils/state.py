from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

import math
import numpy as np

from eeg_music.rl.utils.normalization import min_max_norm, safe_div, symmetric_norm


@dataclass
class StateSpec:
    include_imu: bool = False
    action_dim: int = 6  # DDSP action 维度 (默认 6D)
    latent_dim: int | None = None  # 保留用于向后兼容 RAVE

    @property
    def dim(self) -> int:
        # 优先使用 action_dim (DDSP)，否则使用 latent_dim (RAVE)
        dim = self.action_dim if self.latent_dim is None else self.latent_dim
        # current_action (6) + prev_action (6) + sensor (4) + eeg (5) = 21
        base = dim * 2 + 4 + 5
        return base + (1 if self.include_imu else 0)


@dataclass
class StateInput:
    sensor_data: dict
    eeg_data: dict
    current_action: Iterable[float]  # DDSP action (6D) 或 RAVE latent (8D)
    prev_action: Iterable[float]     # 上一步的 action
    prev_distance: float | None = None
    include_imu: bool = False
    # 保留用于向后兼容
    current_latent: Iterable[float] | None = None


class StateBuilder:
    def __init__(self, spec: StateSpec | None = None) -> None:
        self.spec = spec or StateSpec()
        self._log_alpha_beta_max = math.log1p(1_000_000.0)

    def build(self, state_input: StateInput) -> np.ndarray:
        sensor = state_input.sensor_data or {}
        eeg = state_input.eeg_data or {}

        # 支持新的 DDSP action 或旧的 RAVE latent
        if hasattr(state_input, 'current_action') and state_input.current_action is not None:
            current_action = np.asarray(state_input.current_action, dtype=np.float32).reshape(-1)
        elif hasattr(state_input, 'current_latent') and state_input.current_latent is not None:
            # 向后兼容 RAVE
            current_action = np.asarray(state_input.current_latent, dtype=np.float32).reshape(-1)
        else:
            raise ValueError("StateInput must have either current_action or current_latent")

        prev_action = np.asarray(state_input.prev_action, dtype=np.float32).reshape(-1)

        # 归一化 action
        # DDSP action 范围是 [0, 1]，RAVE latent 范围是 [-10, 10]
        if len(current_action) == 6:
            # DDSP: 已经在 [0, 1] 范围内
            current_action_norm = np.clip(current_action, 0.0, 1.0)
            prev_action_norm = np.clip(prev_action, 0.0, 1.0)
        else:
            # RAVE: 归一化到 [-1, 1]
            current_action_norm = np.clip(current_action / 10.0, -1.0, 1.0)
            prev_action_norm = np.clip(prev_action / 10.0, -1.0, 1.0)

        # 传感器数据
        distance = float(sensor.get("distance", 0.0))
        delta_distance = 0.0
        if state_input.prev_distance is not None:
            delta_distance = distance - float(state_input.prev_distance)

        potentiometer = float(sensor.get("potentiometer", 0.0))
        imu_trigger = float(sensor.get("imu_trigger", 0.0))

        # EEG 数据
        attention = float(eeg.get("attention", 0.0))
        meditation = float(eeg.get("meditation", 0.0))
        low_alpha = float(eeg.get("lowAlpha", 0.0))
        high_alpha = float(eeg.get("highAlpha", 0.0))
        low_beta = float(eeg.get("lowBeta", 0.0))
        high_beta = float(eeg.get("highBeta", 0.0))

        alpha_total = low_alpha + high_alpha
        beta_total = low_beta + high_beta
        alpha_beta_ratio = safe_div(alpha_total, beta_total)

        # 构建观察向量
        obs = []

        # 1. Current action (6 维 for DDSP, 8 维 for RAVE)
        obs.extend(current_action_norm.tolist())

        # 2. Previous action (6 维 for DDSP, 8 维 for RAVE)
        obs.extend(prev_action_norm.tolist())

        # 3. 传感器特征 (4 维)
        obs.extend([
            min_max_norm(distance, 0.0, 100.0),
            symmetric_norm(delta_distance, 50.0),
            min_max_norm(potentiometer, 0.0, 5.0),
        ])

        # 4. EEG 特征 (5 维)
        obs.extend([
            min_max_norm(attention, 0.0, 100.0),
            min_max_norm(meditation, 0.0, 100.0),
            min_max_norm(alpha_beta_ratio, 0.0, 5.0),
            min_max_norm(math.log1p(alpha_total), 0.0, self._log_alpha_beta_max),
            min_max_norm(math.log1p(beta_total), 0.0, self._log_alpha_beta_max),
        ])

        # 5. IMU (可选, 1 维)
        if state_input.include_imu:
            obs.append(min_max_norm(imu_trigger, 0.0, 1.0))

        return np.asarray(obs, dtype=np.float32)

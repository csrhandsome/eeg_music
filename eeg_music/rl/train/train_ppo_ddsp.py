"""Train PPO for DDSP action control

This script trains two RL models:
1. Policy Calm: Maximizes alpha/beta ratio
2. Policy Focus: Maximizes beta/(alpha+theta) ratio

Action space: 6D continuous [a0, a1, a2, a3, a4, a5]
- a0~a3: Timbre weights for Violin/Saxophone/Flute/Trumpet
- a4: Articulation (0=plucked, 1=bowed)
- a5: Vibrato depth (0=straight, 1=heavy vibrato)
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

import numpy as np

from eeg_music.rl.audio_backend import NullAudioBackend
from eeg_music.rl.envs.ddsp_env import DdspEEGEnv, DdspEnvConfig
from eeg_music.rl.nets.lstm_policy import LstmActor, LstmConfig, LstmCritic
from eeg_music.rl.utils.state import StateSpec


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Train PPO for DDSP action control")
    parser.add_argument("--live", action="store_true", help="Use real Arduino/EEG")
    parser.add_argument("--arduino-port", default="/dev/ttyUSB0")
    parser.add_argument("--mindwave-port", default="/dev/ttyACM0")
    parser.add_argument("--step-duration", type=float, default=2.0)
    parser.add_argument("--reward-mode", default="calm", choices=["calm", "focus"],
                        help="Reward mode: 'calm' (maximize alpha/beta) or 'focus' (maximize beta/(alpha+theta))")
    parser.add_argument("--smooth-lambda", type=float, default=0.1)
    parser.add_argument("--max-steps", type=int, default=200)
    parser.add_argument("--include-imu", action="store_true")
    parser.add_argument("--action-dim", type=int, default=6, help="Action dimension (default: 6 for DDSP)")
    parser.add_argument("--hidden-size", type=int, default=128)
    parser.add_argument("--sequence-len", type=int, default=10)
    parser.add_argument("--buffer-size", type=int, default=5000)
    parser.add_argument("--epoch", type=int, default=100)
    parser.add_argument("--step-per-epoch", type=int, default=200)
    parser.add_argument("--step-per-collect", type=int, default=200)
    parser.add_argument("--lr", type=float, default=3e-4)
    parser.add_argument("--save-path", default="data/models/policy_ddsp.pth",
                        help="Path to save trained policy")
    return parser.parse_args()


def build_env(args: argparse.Namespace) -> DdspEEGEnv:
    """Build DDSP EEG environment"""
    config = DdspEnvConfig(
        step_duration=args.step_duration,
        reward_mode=args.reward_mode,
        smooth_lambda=args.smooth_lambda,
        action_dim=args.action_dim,
        include_imu=args.include_imu,
        max_steps=args.max_steps,
    )

    if not args.live:
        # Fake providers for testing
        return DdspEEGEnv(
            sensor_provider=lambda: {},
            eeg_provider=lambda: {},
            audio_backend=NullAudioBackend(),
            config=config,
        )

    # Real hardware
    from eeg_music.reader.ArduinoSerialReader import arduino_serial_reader
    from eeg_music.reader.MindwaveSerialReader import mindwave_serial_reader

    arduino_reader = arduino_serial_reader.configure(port=args.arduino_port)
    mindwave_reader = mindwave_serial_reader.configure(port=args.mindwave_port)
    arduino_reader.connect()
    mindwave_reader.connect()

    return DdspEEGEnv(
        sensor_reader=arduino_reader,
        eeg_reader=mindwave_reader,
        audio_backend=NullAudioBackend(),
        config=config,
    )


def _resolve_spaces() -> Any:
    """Try to import gym/gymnasium spaces"""
    try:
        import gymnasium as gym  # type: ignore
        return gym.spaces
    except Exception:
        try:
            import gym  # type: ignore
            return gym.spaces
        except Exception:
            return None


class _SimpleBox:
    """Fallback Box space if gym/gymnasium not available"""
    def __init__(self, low: float, high: float, shape: tuple[int, ...]) -> None:
        self.low = np.full(shape, low, dtype=np.float32)
        self.high = np.full(shape, high, dtype=np.float32)
        self.shape = shape
        self.dtype = np.float32


class _TianshouActorWrapper(LstmActor):
    """Wrapper to make LstmActor compatible with Tianshou"""
    def forward(self, obs, state=None, info=None):
        if obs.dim() == 2:
            obs = obs.unsqueeze(1)
        mu, std, hidden = super().forward(obs, hidden=state)
        return (mu, std), hidden


class _TianshouCriticWrapper(LstmCritic):
    """Wrapper to make LstmCritic compatible with Tianshou"""
    def forward(self, obs, state=None, info=None):
        if obs.dim() == 2:
            obs = obs.unsqueeze(1)
        value, hidden = super().forward(obs, hidden=state)
        return value, hidden


def main() -> int:
    args = parse_args()

    print(f"Training DDSP PPO with reward mode: {args.reward_mode}")
    print(f"Action dimension: {args.action_dim}")
    print(f"Save path: {args.save_path}")

    env = build_env(args)

    try:
        import torch
        from torch import optim
        from tianshou.data import Collector, VectorReplayBuffer
        from tianshou.policy import PPOPolicy
    except Exception as exc:
        print("tianshou/torch not available, please install dependencies.")
        print(exc)
        return 1

    # Calculate state dimension
    state_dim = StateSpec(
        include_imu=args.include_imu,
        action_dim=args.action_dim
    ).dim

    print(f"State dimension: {state_dim}")

    # Create LSTM actor and critic
    lstm_config = LstmConfig(
        state_dim=state_dim,
        action_dim=args.action_dim,
        hidden_size=args.hidden_size,
    )
    actor = _TianshouActorWrapper(lstm_config)
    critic = _TianshouCriticWrapper(lstm_config)

    optimizer = optim.Adam(
        list(actor.parameters()) + list(critic.parameters()), lr=args.lr
    )

    def dist_fn(mu, sigma):
        return torch.distributions.Normal(mu, sigma)

    # Create action space
    spaces = _resolve_spaces()
    if spaces is None:
        action_space = _SimpleBox(low=0.0, high=1.0, shape=(args.action_dim,))
    else:
        action_space = spaces.Box(
            low=0.0, high=1.0, shape=(args.action_dim,), dtype=np.float32
        )

    # Create PPO policy
    policy = PPOPolicy(
        actor=actor,
        critic=critic,
        optim=optimizer,
        dist_fn=dist_fn,
        action_space=action_space,
        action_scaling=True,
        action_bound_method="clip",
    )

    # Create buffer and collector
    buffer = VectorReplayBuffer(args.buffer_size, buffer_num=1)
    collector = Collector(policy, env, buffer)

    # Initial collection
    print("Collecting initial data...")
    collector.collect(n_step=args.step_per_collect)

    # Training loop
    print(f"Starting training for {args.epoch} epochs...")
    for epoch in range(1, args.epoch + 1):
        result = collector.collect(n_step=args.step_per_epoch)

        # Update policy
        losses = policy.update(0, result)

        # Print progress
        print(f"Epoch {epoch}/{args.epoch}: "
              f"steps={result.n_step}, "
              f"reward={result.rew:.4f}, "
              f"length={result.len:.1f}")

    # Save trained policy
    save_path = Path(args.save_path)
    save_path.parent.mkdir(parents=True, exist_ok=True)

    torch.save({
        'actor': actor.state_dict(),
        'critic': critic.state_dict(),
        'config': lstm_config,
        'reward_mode': args.reward_mode,
        'action_dim': args.action_dim,
    }, str(save_path))

    print(f"\nPolicy saved to: {save_path}")
    print(f"Reward mode: {args.reward_mode}")

    return 0


if __name__ == "__main__":
    sys.exit(main())

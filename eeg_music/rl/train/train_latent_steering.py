"""Train PPO Actor for Continuous Latent-Space Steering (MRT3 / MRT2).

Stage 1 (fast offline pre-training):
    uv run python -m eeg_music.rl.train.train_latent_steering --epochs 80

Stage 2 (online fine-tuning against real MagentaRTJax mrt3_base audio seams):
    python -m eeg_music.rl.train.train_latent_steering \
        --mrt-model mrt3_base \
        --init-checkpoint data/models/latent_steering_actor.pth \
        --epochs 10 --steps-per-epoch 64 --batch-size 32 --lr 1e-4 \
        --device cpu --save-path data/models/latent_steering_actor.pth
"""

from __future__ import annotations

import argparse
import json
import os
import pickle
import struct
import subprocess
import sys
from pathlib import Path

import numpy as np
import torch
from torch import nn, optim

from eeg_music.rl.envs.latent_steering_env import (
    DEFAULT_STYLE_ANCHORS,
    LatentSteeringConfig,
    LatentSteeringEnv,
    compute_audio_seam_distance,
)
from eeg_music.rl.envs.steering_control import CONDITIONING_VERSION
from eeg_music.rl.rewards.audio_reward import AudioRewardConfig, SeamQuantiles


class SteeringActor(nn.Module):
    """Lightweight MLP actor for Markov latent-space steering."""

    def __init__(self, state_dim: int, action_dim: int, hidden_size: int = 128) -> None:
        super().__init__()
        self.net = nn.Sequential(
            nn.Linear(state_dim, hidden_size),
            nn.Tanh(),
            nn.Linear(hidden_size, hidden_size),
            nn.Tanh(),
        )
        self.mu = nn.Linear(hidden_size, action_dim)
        self.log_std = nn.Parameter(torch.full((action_dim,), -1.2))

    def forward(self, obs: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        h = self.net(obs)
        mu = torch.tanh(self.mu(h))
        std = torch.exp(self.log_std.clamp(-4.0, 0.5)).expand_as(mu)
        return mu, std


class SteeringCritic(nn.Module):
    """Lightweight MLP critic for latent-space steering."""

    def __init__(self, state_dim: int, hidden_size: int = 128) -> None:
        super().__init__()
        self.net = nn.Sequential(
            nn.Linear(state_dim, hidden_size),
            nn.Tanh(),
            nn.Linear(hidden_size, hidden_size),
            nn.Tanh(),
            nn.Linear(hidden_size, 1),
        )

    def forward(self, obs: torch.Tensor) -> torch.Tensor:
        return self.net(obs)


class MrtAudioEvaluator:
    """Evaluates real acoustic seam continuity using MagentaRTJax."""

    def __init__(self, model_size: str, frames: int = 5) -> None:
        from magenta_rt import MagentaRTJax
        from magenta_rt.config import INPUT_SPECTROSTREAM, MUSICCOCA, ROLE

        self.model_size = model_size
        self.frames = frames
        self.MUSICCOCA = MUSICCOCA
        self.INPUT_SPECTROSTREAM = INPUT_SPECTROSTREAM
        self.ROLE = ROLE

        default_cfg = (
            {"musiccoca": 3.0, "audio": 1.0, "role": 1.0}
            if model_size.startswith("mrt3")
            else {"musiccoca": 3.0, "notes": 1.0, "drums": 1.0}
        )
        self.model = MagentaRTJax(
            size=model_size,
            temperature=1.3,
            top_k=40,
            cfg_scales=default_cfg,
        )
        self.state = None

    def embed_anchors(self, prompts: tuple[str, ...]) -> np.ndarray:
        embs = []
        for p in prompts:
            e = np.asarray(self.model.embed_style(p, use_mapper=True), dtype=np.float32)
            n = float(np.linalg.norm(e))
            embs.append((e / n) if n > 1e-8 else e)
        return np.stack(embs, axis=0)

    def reset(self) -> None:
        self.state = None

    def __call__(
        self,
        z_curr: np.ndarray,
        musiccoca_cfg: float,
        audio_cfg: float,
        prev_audio: np.ndarray | None,
    ) -> tuple[np.ndarray, float]:
        controls: dict[str, object] = {self.MUSICCOCA.key: z_curr}
        if self.model_size.startswith("mrt3"):
            controls[self.ROLE.key] = [6]  # bass+drums+other
            controls[self.INPUT_SPECTROSTREAM.key] = (
                [-1] * self.INPUT_SPECTROSTREAM.rvq_truncation_level
            )
            cfg_scales = {
                "musiccoca": float(musiccoca_cfg),
                "audio": float(audio_cfg),
                "role": 1.0,
            }
        else:
            cfg_scales = {"musiccoca": float(musiccoca_cfg), "notes": 1.0, "drums": 1.0}

        audio, self.state = self.model.generate(
            conditioning=controls,
            cfg_scales=cfg_scales,
            frames=self.frames,
            state=self.state,
        )
        pcm = np.asarray(audio.samples, dtype=np.float32)
        seam = (
            compute_audio_seam_distance(prev_audio, pcm)
            if prev_audio is not None
            else 0.0
        )
        return pcm, seam


class SubprocessMrtEvaluator:
    """Runs MagentaRTJax in a separate Python venv via stdio worker."""

    def __init__(self, python_exe: str, model_size: str, frames: int = 5) -> None:
        self.model_size = model_size
        self.frames = frames
        worker_path = str(
            Path(__file__).resolve().parents[1] / "rewards" / "mrt_worker.py"
        )
        env = os.environ.copy()
        env.setdefault("XLA_FLAGS", "--xla_gpu_experimental_vmm_disabled=true")
        env.setdefault("JAX_PLATFORMS", "cuda")
        env.setdefault("XLA_PYTHON_CLIENT_PREALLOCATE", "false")
        self.proc = subprocess.Popen(
            [python_exe, "-u", worker_path, "--mrt-model", model_size, "--frames", str(frames)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            env=env,
        )
        ready = self._recv()
        if not ready.get("ok"):
            raise RuntimeError(f"MRT worker failed to start: {ready}")

    def _send(self, obj: dict) -> None:
        assert self.proc.stdin is not None
        data = pickle.dumps(obj, protocol=pickle.HIGHEST_PROTOCOL)
        self.proc.stdin.write(struct.pack("<I", len(data)))
        self.proc.stdin.write(data)
        self.proc.stdin.flush()

    def _recv(self) -> dict:
        assert self.proc.stdout is not None
        header = self.proc.stdout.read(4)
        if not header:
            raise RuntimeError("MRT worker exited unexpectedly")
        (length,) = struct.unpack("<I", header)
        payload = self.proc.stdout.read(length)
        res = pickle.loads(payload)
        if not res.get("ok"):
            raise RuntimeError(f"MRT worker error: {res.get('error')}")
        return res

    def embed_anchors(self, prompts: tuple[str, ...]) -> np.ndarray:
        self._send({"cmd": "embed_anchors", "prompts": list(prompts)})
        return self._recv()["embeddings"]

    def reset(self) -> None:
        self._send({"cmd": "reset"})
        self._recv()

    def __call__(
        self,
        z_curr: np.ndarray,
        musiccoca_cfg: float,
        audio_cfg: float,
        prev_audio: np.ndarray | None,
    ) -> tuple[np.ndarray, float]:
        self._send(
            {
                "cmd": "generate",
                "z_curr": z_curr,
                "musiccoca_cfg": float(musiccoca_cfg),
                "audio_cfg": float(audio_cfg),
            }
        )
        pcm = self._recv()["pcm"]
        seam = (
            compute_audio_seam_distance(prev_audio, pcm)
            if prev_audio is not None
            else 0.0
        )
        return pcm, seam

    def close(self) -> None:
        if self.proc.poll() is None:
            try:
                self._send({"cmd": "close"})
                self._recv()
            except Exception:
                pass
            self.proc.terminate()
            self.proc.wait(timeout=5)


def _create_mrt_evaluator(
    model_size: str, mrt_python: str | None = None, frames: int = 5
) -> MrtAudioEvaluator | SubprocessMrtEvaluator:
    if mrt_python:
        return SubprocessMrtEvaluator(mrt_python, model_size, frames=frames)
    try:
        return MrtAudioEvaluator(model_size, frames=frames)
    except ImportError:
        default_mrt_py = Path.home() / "code" / "magenta-realtime" / ".venv" / "bin" / "python"
        if default_mrt_py.is_file():
            print(f"Using separate MRT venv worker: {default_mrt_py}")
            return SubprocessMrtEvaluator(str(default_mrt_py), model_size, frames=frames)
        raise


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Train PPO Actor for MRT3/MRT2 continuous latent-space steering"
    )
    parser.add_argument("--epochs", type=int, default=80)
    parser.add_argument("--steps-per-epoch", type=int, default=512)
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--ppo-iters", type=int, default=6)
    parser.add_argument("--lr", type=float, default=3e-4)
    parser.add_argument("--gamma", type=float, default=0.98)
    parser.add_argument("--gae-lambda", type=float, default=0.95)
    parser.add_argument("--clip-eps", type=float, default=0.2)
    parser.add_argument("--entropy-coef", type=float, default=0.005)
    parser.add_argument("--hidden-size", type=int, default=128)
    parser.add_argument("--delta-star", type=float, default=0.06)
    parser.add_argument("--step-eta", type=float, default=0.25)
    parser.add_argument(
        "--prompt-blend",
        type=float,
        default=0.5,
        help="Blend ratio between anchor manifold and prompt embedding (0.5 matches mrt_live)",
    )
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--anchor-cache",
        type=Path,
        help="Use mapped MusicCoCa text anchors for CPU surrogate training",
    )
    parser.add_argument(
        "--mrt-model",
        default=None,
        help="Optional MagentaRTJax model size (e.g. mrt3_base) for real-audio fine-tuning",
    )
    parser.add_argument(
        "--mrt-python",
        default=None,
        help="Optional Python executable for MagentaRTJax worker subprocess",
    )
    parser.add_argument(
        "--calibration-json",
        default=None,
        help="Optional JSON file from calibrate_audio_reward.py with SeamQuantiles & delta_z/delta_a",
    )
    parser.add_argument(
        "--init-checkpoint",
        default=None,
        help="Optional Stage-1 checkpoint to initialize actor/critic weights",
    )
    parser.add_argument(
        "--device",
        default="auto",
        choices=["auto", "cpu", "cuda"],
        help="PyTorch device (use cpu when sharing GPU with JAX mrt3_base)",
    )
    parser.add_argument(
        "--save-path",
        default="data/models/latent_steering_actor.pth",
        help="Path to save trained actor checkpoint",
    )
    return parser.parse_args()


def compute_gae(
    rewards: np.ndarray,
    values: np.ndarray,
    terminateds: np.ndarray,
    truncateds: np.ndarray,
    trunc_values: np.ndarray,
    last_value: float,
    gamma: float,
    gae_lambda: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute GAE with proper truncation bootstrapping and episode-boundary cuts."""
    n = len(rewards)
    advantages = np.zeros(n, dtype=np.float32)
    gae = 0.0
    for t in reversed(range(n)):
        is_term = float(terminateds[t])
        is_trunc = float(truncateds[t])
        is_done = 1.0 if (is_term > 0.5 or is_trunc > 0.5) else 0.0

        if is_term > 0.5:
            next_val = 0.0
        elif is_trunc > 0.5:
            next_val = float(trunc_values[t])
        elif t == n - 1:
            next_val = float(last_value)
        else:
            next_val = float(values[t + 1])

        gae_continue = 1.0 - is_done
        delta = rewards[t] + gamma * next_val - values[t]
        gae = delta + gamma * gae_lambda * gae_continue * gae
        advantages[t] = gae
    returns = advantages + values
    return advantages, returns


def train(args: argparse.Namespace) -> int:
    torch.manual_seed(args.seed)
    np.random.seed(args.seed)
    if args.device == "auto":
        device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    else:
        device = torch.device(args.device)

    evaluator: MrtAudioEvaluator | SubprocessMrtEvaluator | None = None
    anchor_embs: np.ndarray | None = None
    if args.anchor_cache:
        if args.mrt_model:
            raise ValueError("Use --anchor-cache only for surrogate training")
        with np.load(args.anchor_cache, allow_pickle=False) as bank:
            if tuple(bank["prompts"]) != DEFAULT_STYLE_ANCHORS:
                raise ValueError("Wrong prompt order in anchor cache")
            anchor_embs = bank["embeddings"]
        if anchor_embs.ndim != 2 or not np.allclose(
            np.linalg.norm(anchor_embs, axis=1), 1.0, atol=1e-4
        ):
            raise ValueError("Expected unit text embeddings in anchor cache")
    if args.mrt_model:
        print(f"Loading MagentaRTJax({args.mrt_model}) for real-audio fine-tuning...")
        evaluator = _create_mrt_evaluator(
            args.mrt_model, mrt_python=args.mrt_python, frames=5
        )
        anchor_embs = evaluator.embed_anchors(DEFAULT_STYLE_ANCHORS)

    audio_reward_cfg: AudioRewardConfig | None = None
    if args.calibration_json and Path(args.calibration_json).is_file():
        cal = json.loads(Path(args.calibration_json).read_text())
        qt_data = cal.get("seam_quantiles", {})
        qt = SeamQuantiles(
            click_q75=float(qt_data.get("click_q75", 1.2)),
            click_q95=float(qt_data.get("click_q95", 3.5)),
            level_q75=float(qt_data.get("level_q75", 1.5)),
            level_q95=float(qt_data.get("level_q95", 6.0)),
            spec_q75=float(qt_data.get("spec_q75", 0.6)),
            spec_q95=float(qt_data.get("spec_q95", 1.8)),
            harm_q75=float(qt_data.get("harm_q75", 0.15)),
            harm_q95=float(qt_data.get("harm_q95", 0.55)),
        )
        audio_reward_cfg = AudioRewardConfig(
            seam_quantiles=qt,
            delta_z=float(cal.get("delta_z", 0.25)),
            delta_a=float(cal.get("delta_a", 1.20)),
            audio_cfg_active=bool(args.mrt_model is None or args.mrt_model.startswith("mrt3")),
        )
        print(
            f"Loaded AudioRewardConfig from {args.calibration_json}: "
            f"delta_z={audio_reward_cfg.delta_z:.4f}, delta_a={audio_reward_cfg.delta_a:.4f}"
        )

    env_cfg = LatentSteeringConfig(
        num_anchors=len(DEFAULT_STYLE_ANCHORS),
        step_eta=args.step_eta,
        delta_star=args.delta_star,
        prompt_blend=args.prompt_blend,
    )
    env = LatentSteeringEnv(
        config=env_cfg,
        anchor_embeddings=anchor_embs,
        audio_evaluator=evaluator,
        audio_reward_config=audio_reward_cfg,
    )
    obs_dim = int(env.observation_space.shape[0])
    act_dim = int(env.action_space.shape[0])

    actor = SteeringActor(obs_dim, act_dim, hidden_size=args.hidden_size).to(device)
    critic = SteeringCritic(obs_dim, hidden_size=args.hidden_size).to(device)

    if args.init_checkpoint:
        ckpt = torch.load(args.init_checkpoint, map_location=device, weights_only=False)
        actor.load_state_dict(ckpt["actor"])
        if "critic" in ckpt:
            critic.load_state_dict(ckpt["critic"])
        print(f"Initialized actor/critic from {args.init_checkpoint}")

    optimizer = optim.Adam(
        list(actor.parameters()) + list(critic.parameters()), lr=args.lr
    )

    print(
        f"Training LatentSteering PPO on {device} | "
        f"obs_dim={obs_dim}, act_dim={act_dim}, epochs={args.epochs}, "
        f"mrt_model={args.mrt_model or 'surrogate'}"
    )

    obs, _ = env.reset(seed=args.seed)
    if evaluator is not None:
        evaluator.reset()

    for epoch in range(1, args.epochs + 1):
        obs_buf = np.zeros((args.steps_per_epoch, obs_dim), dtype=np.float32)
        raw_act_buf = np.zeros((args.steps_per_epoch, act_dim), dtype=np.float32)
        logp_buf = np.zeros(args.steps_per_epoch, dtype=np.float32)
        rew_buf = np.zeros(args.steps_per_epoch, dtype=np.float32)
        val_buf = np.zeros(args.steps_per_epoch, dtype=np.float32)
        term_buf = np.zeros(args.steps_per_epoch, dtype=np.float32)
        trunc_buf = np.zeros(args.steps_per_epoch, dtype=np.float32)
        trunc_val_buf = np.zeros(args.steps_per_epoch, dtype=np.float32)

        step_dists = []
        aligns = []
        flows = []
        seams = []

        for t in range(args.steps_per_epoch):
            obs_t = torch.as_tensor(obs, dtype=torch.float32, device=device).unsqueeze(0)
            with torch.no_grad():
                mu, std = actor(obs_t)
                val = critic(obs_t)
                dist = torch.distributions.Normal(mu, std)
                raw_act_t = dist.sample()
                logp_t = dist.log_prob(raw_act_t).sum(dim=-1)

            raw_act_np = raw_act_t.squeeze(0).cpu().numpy()
            clipped_act_np = np.clip(raw_act_np, -1.0, 1.0)
            next_obs, reward, terminated, truncated, info = env.step(clipped_act_np)
            done = terminated or truncated

            obs_buf[t] = obs
            raw_act_buf[t] = raw_act_np
            logp_buf[t] = float(logp_t.item())
            rew_buf[t] = reward
            val_buf[t] = float(val.item())
            term_buf[t] = float(terminated)
            trunc_buf[t] = float(truncated)

            if truncated and not terminated:
                with torch.no_grad():
                    next_obs_t = torch.as_tensor(
                        next_obs, dtype=torch.float32, device=device
                    ).unsqueeze(0)
                    trunc_val_buf[t] = float(critic(next_obs_t).item())

            step_dists.append(info["step_dist"])
            aligns.append(info["r_align"])
            flows.append(info["r_flow"])
            seams.append(info["r_seam"])

            if done:
                obs, _ = env.reset()
                if evaluator is not None:
                    evaluator.reset()
            else:
                obs = next_obs

        with torch.no_grad():
            obs_last = torch.as_tensor(obs, dtype=torch.float32, device=device).unsqueeze(0)
            last_val_f = float(critic(obs_last).item())

        adv_buf, ret_buf = compute_gae(
            rew_buf,
            val_buf,
            term_buf,
            trunc_buf,
            trunc_val_buf,
            last_val_f,
            args.gamma,
            args.gae_lambda,
        )
        adv_buf = (adv_buf - adv_buf.mean()) / (adv_buf.std() + 1e-8)

        obs_tensor = torch.as_tensor(obs_buf, dtype=torch.float32, device=device)
        raw_act_tensor = torch.as_tensor(raw_act_buf, dtype=torch.float32, device=device)
        old_logp_tensor = torch.as_tensor(logp_buf, dtype=torch.float32, device=device)
        adv_tensor = torch.as_tensor(adv_buf, dtype=torch.float32, device=device)
        ret_tensor = torch.as_tensor(ret_buf, dtype=torch.float32, device=device)

        if epoch == 1:
            with torch.no_grad():
                mu0, std0 = actor(obs_tensor)
                dist0 = torch.distributions.Normal(mu0, std0)
                check_logp = dist0.log_prob(raw_act_tensor).sum(dim=-1)
                ratio0 = torch.exp(check_logp - old_logp_tensor)
                max_dev = float(torch.max(torch.abs(ratio0 - 1.0)).item())
                if max_dev > 1e-4:
                    raise AssertionError(
                        f"PPO initial ratio sanity check failed: max |ratio - 1| = {max_dev}"
                    )

        n_samples = args.steps_per_epoch
        for _ in range(args.ppo_iters):
            perm = torch.randperm(n_samples, device=device)
            for start in range(0, n_samples, args.batch_size):
                idx = perm[start : start + args.batch_size]
                mu, std = actor(obs_tensor[idx])
                val = critic(obs_tensor[idx])
                dist = torch.distributions.Normal(mu, std)
                new_logp = dist.log_prob(raw_act_tensor[idx]).sum(dim=-1)
                entropy = dist.entropy().sum(dim=-1).mean()

                ratio = torch.exp(new_logp - old_logp_tensor[idx])
                surr1 = ratio * adv_tensor[idx]
                surr2 = (
                    torch.clamp(ratio, 1.0 - args.clip_eps, 1.0 + args.clip_eps)
                    * adv_tensor[idx]
                )
                actor_loss = -torch.min(surr1, surr2).mean()
                critic_loss = nn.functional.mse_loss(val.squeeze(-1), ret_tensor[idx])
                loss = actor_loss + 0.5 * critic_loss - args.entropy_coef * entropy

                optimizer.zero_grad()
                loss.backward()
                nn.utils.clip_grad_norm_(
                    list(actor.parameters()) + list(critic.parameters()), 0.5
                )
                optimizer.step()

        if epoch == 1 or args.mrt_model or epoch % 10 == 0 or epoch == args.epochs:
            print(
                f"Epoch {epoch:3d}/{args.epochs} | "
                f"rew={rew_buf.mean():+.3f} | "
                f"align={np.mean(aligns):+.3f} | "
                f"flow={np.mean(flows):+.3f} | "
                f"seam={np.mean(seams):+.3f} | "
                f"step_dist={np.mean(step_dists):.4f}"
            )

    save_path = Path(args.save_path)
    save_path.parent.mkdir(parents=True, exist_ok=True)
    torch.save(
        {
            "actor": actor.state_dict(),
            "critic": critic.state_dict(),
            "state_dim": obs_dim,
            "action_dim": act_dim,
            "hidden_size": args.hidden_size,
            "env_config": env_cfg,
            "conditioning": CONDITIONING_VERSION,
            "anchor_source": "musiccoca" if anchor_embs is not None else "synthetic",
            "anchors": DEFAULT_STYLE_ANCHORS,
        },
        str(save_path),
    )
    print(f"Saved trained latent steering actor to: {save_path}")
    if isinstance(evaluator, SubprocessMrtEvaluator):
        evaluator.close()
    return 0


if __name__ == "__main__":
    sys.exit(train(parse_args()))

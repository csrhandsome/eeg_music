"""Loopback-only MRT3 / MRT2 stream with RL latent-space steering.

Run with the Magenta JAX environment:
    MRT_MODEL_SIZE=mrt3_base python -m eeg_music.server.mrt_live
"""
from __future__ import annotations

import asyncio
import logging
import os
from functools import lru_cache
from pathlib import Path

os.environ.setdefault("XLA_FLAGS", "--xla_gpu_experimental_vmm_disabled=true")

import jax
import jax.numpy as jnp
import magenta_rt.jax.model as mrt_model
import magenta_rt.jax.system as mrt_sys
import numpy as np
import torch
from aiohttp import WSMsgType, web
from magenta_rt import MagentaRTJax
from magenta_rt.config import (
    INPUT_SPECTROSTREAM,
    MUSICCOCA,
    PIANOROLL_WITH_ONSETS,
    ROLE,
    ROLE_NAMES,
)

from eeg_music.rl.envs.steering_control import (
    CONDITIONING_VERSION,
    DEFAULT_STYLE_ANCHORS,
    LatentSteeringConfig,
    apply_steering_action,
    build_steering_obs,
    text_target_weights,
)
from eeg_music.rl.envs.steering_control import (
    softmax as _softmax,
)
from eeg_music.rl.train.train_latent_steering import SteeringActor

DIST = Path(__file__).resolve().parents[2] / "frontend/dist"
DEFAULT_PROMPT = "warm ambient piano"
DEFAULT_MODEL_SIZE = os.environ.get("MRT_MODEL_SIZE", "mrt3_base")
ACTOR_CKPT_PATH = Path(
    os.environ.get("LATENT_STEERING_CKPT", "data/models/latent_steering_actor.pth")
)
lock = asyncio.Lock()


@lru_cache(maxsize=32)
def embed_style(prompt: str) -> np.ndarray:
    emb = np.asarray(model.embed_style(prompt, use_mapper=True), dtype=np.float32)
    norm = float(np.linalg.norm(emb))
    return (emb / norm) if norm > 1e-8 else emb


class LatentSteeringController:
    """Bridges discrete/noisy frontend inputs to smooth continuous MRT3 controls."""

    def __init__(
        self,
        anchor_embeddings: np.ndarray,
        ckpt_path: Path | None = None,
        cfg: LatentSteeringConfig | None = None,
    ) -> None:
        self.cfg = cfg or LatentSteeringConfig(num_anchors=len(anchor_embeddings))
        self.anchors = anchor_embeddings.astype(np.float32)
        k = self.cfg.num_anchors
        self.u = np.zeros(k, dtype=np.float32)
        self.delta_u = np.zeros(k, dtype=np.float32)
        self.prev_distance = 0.5
        self.prev_p: np.ndarray | None = None
        self.prev_musiccoca_cfg: float | None = None
        self.prev_audio_cfg: float | None = None
        self.actor: SteeringActor | None = None

        if ckpt_path is not None and ckpt_path.is_file():
            try:
                ckpt = torch.load(str(ckpt_path), map_location="cpu", weights_only=False)
                actor = SteeringActor(
                    state_dim=int(ckpt["state_dim"]),
                    action_dim=int(ckpt["action_dim"]),
                    hidden_size=int(ckpt.get("hidden_size", 128)),
                )
                actor.load_state_dict(ckpt["actor"])
                actor.eval()
                if cfg is None and ckpt.get("conditioning") == CONDITIONING_VERSION:
                    saved = ckpt["env_config"]
                    if saved.num_anchors != k or tuple(ckpt["anchors"]) != DEFAULT_STYLE_ANCHORS:
                        raise ValueError("Checkpoint anchor bank differs from service")
                    self.cfg = saved
                self.actor = actor
                logging.info("Loaded RL latent steering actor from %s", ckpt_path)
            except Exception:
                logging.exception("Failed to load RL actor; falling back to smooth EMA")

    def reset(self) -> None:
        k = self.cfg.num_anchors
        self.u = np.zeros(k, dtype=np.float32)
        self.delta_u = np.zeros(k, dtype=np.float32)
        self.prev_distance = 0.5
        self.prev_p = None
        self.prev_musiccoca_cfg = None
        self.prev_audio_cfg = None

    def step(
        self,
        prompt: str,
        attention: float = 50.0,
        meditation: float = 50.0,
        distance: float = 0.5,
        jitter: float = 0.0,
        note_density: float = 0.0,
        *,
        zero_action: bool = False,
    ) -> tuple[np.ndarray, dict[str, float]]:
        k = self.cfg.num_anchors
        att = float(np.clip(attention, 0.0, 100.0))
        med = float(np.clip(meditation, 0.0, 100.0))
        dist = float(np.clip(distance, 0.0, 1.0))
        jit = float(np.clip(jitter, 0.0, 1.0))
        nd = float(np.clip(note_density, 0.0, 1.0))

        # Project user prompt + continuous EEG arousal onto anchor target weights
        prompt_emb = embed_style(prompt)
        target_w = text_target_weights(self.anchors, prompt_emb, att, med)
        self.last_target = target_w

        if self.actor is not None:
            obs = build_steering_obs(
                u=self.u,
                delta_u=self.delta_u,
                target_w=target_w,
                distance=dist,
                delta_distance=dist - self.prev_distance,
                jitter=jit,
                note_density=nd,
                attention=att,
                meditation=med,
            )
            with torch.no_grad():
                mu, _ = self.actor(torch.from_numpy(obs).unsqueeze(0))
            action = mu.squeeze(0).numpy()
            if zero_action:
                action = np.zeros_like(action)
            self.last_action = action
            ctrl = apply_steering_action(
                u_prev=self.u,
                raw_action=action,
                anchors=self.anchors,
                cfg=self.cfg,
                prompt_emb=prompt_emb,
                prev_p=self.prev_p,
                prev_musiccoca_cfg=self.prev_musiccoca_cfg,
                prev_audio_cfg=self.prev_audio_cfg,
            )
            self.u = ctrl.u_next
            self.delta_u = ctrl.actual_delta_u
            self.prev_p = ctrl.p_curr
            self.prev_musiccoca_cfg = ctrl.musiccoca_cfg
            self.prev_audio_cfg = ctrl.audio_cfg
            z = ctrl.z_curr
            musiccoca_cfg = ctrl.musiccoca_cfg
            audio_cfg = ctrl.audio_cfg
        else:
            # Smooth fallback when no RL checkpoint is loaded
            target_u = np.log(np.clip(target_w, 1e-4, 1.0)) * self.cfg.softmax_temp
            target_u = np.clip(target_u - target_u.mean(), -1.0, 1.0)
            delta_u = np.clip(
                target_u - self.u, -self.cfg.step_eta * 0.5, self.cfg.step_eta * 0.5
            )
            self.u = np.clip(self.u + delta_u, -1.0, 1.0).astype(np.float32)
            self.delta_u = delta_u.astype(np.float32)
            weights = _softmax(self.u, temp=self.cfg.softmax_temp)
            z_anchor = weights @ self.anchors
            z = 0.5 * z_anchor + 0.5 * prompt_emb
            norm = float(np.linalg.norm(z))
            if norm > 1e-8:
                z = z / norm
            musiccoca_cfg = 2.5
            audio_cfg = float(np.clip(1.6 * (1.0 - jit), 0.2, 1.8))

        self.prev_distance = dist

        cfg_scales = {
            "musiccoca": musiccoca_cfg,
            "audio": audio_cfg,
            "role": 1.0,
        }
        return z.astype(np.float32), cfg_scales


def render(
    prompt: str,
    notes: list[int],
    state,
    controller: LatentSteeringController,
    attention: float = 50.0,
    meditation: float = 50.0,
    distance: float = 0.5,
    jitter: float = 0.0,
    role: str = "bass+drums+other",
):
    note_density = min(len(notes) / 8.0, 1.0)
    z_style, cfg_scales = controller.step(
        prompt=prompt,
        attention=attention,
        meditation=meditation,
        distance=distance,
        jitter=jitter,
        note_density=note_density,
    )
    controls: dict[str, object] = {MUSICCOCA.key: z_style}

    if MODEL_SIZE.startswith("mrt3"):
        role_id = ROLE_NAMES.index(role) if role in ROLE_NAMES else len(ROLE_NAMES) - 1
        controls[ROLE.key] = [role_id]
        # No raw audio stream from frontend yet: mask audio tokens (-1) so MRT3
        # leans on its internal context + continuous MusicCoCa steering.
        controls[INPUT_SPECTROSTREAM.key] = [-1] * INPUT_SPECTROSTREAM.rvq_truncation_level
        call_cfg = cfg_scales
    else:
        if notes:
            roll = [0] * 128
            for pitch in notes:
                roll[pitch] = 3
            controls[PIANOROLL_WITH_ONSETS.key] = roll
        call_cfg = {"musiccoca": cfg_scales["musiccoca"], "notes": 1.0, "drums": 1.0}

    audio, state = model.generate(
        conditioning=controls,
        cfg_scales=call_cfg,
        frames=5,
        state=state,
    )
    pcm = np.asarray(audio.samples, dtype="<f4")
    if pcm.shape != (9600, 2) or not np.isfinite(pcm).all():
        raise RuntimeError("Unexpected audio output")
    return (np.clip(pcm, -1, 1) * 32767).astype("<i2").tobytes(), state


async def stream(request: web.Request) -> web.WebSocketResponse:
    origin = request.headers.get("Origin")
    if request.host.split(":")[0] not in ("localhost", "127.0.0.1") or (
        origin and origin != "http://" + request.host
    ):
        raise web.HTTPForbidden()
    ws = web.WebSocketResponse(max_msg_size=4096, receive_timeout=30)
    await ws.prepare(request)
    state = None
    if lock.locked():
        await ws.close(code=1013, message=b"Busy")
        return ws
    controller.reset()
    async with lock:
        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    break
                data = msg.json()
                if not isinstance(data, dict):
                    raise ValueError()
                prompt = data.get("prompt", DEFAULT_PROMPT)
                notes = data.get("notes", [])
                attention = float(data.get("attention", 50.0))
                meditation = float(data.get("meditation", 50.0))
                distance = float(data.get("distance", 0.5))
                jitter = float(data.get("jitter", 0.0))
                role = str(data.get("role", "bass+drums+other"))
                if not isinstance(prompt, str) or len(prompt) > 300:
                    raise ValueError()
                if not isinstance(notes, list) or len(notes) > 128 or any(
                    type(p) is not int or not 0 <= p < 128 for p in notes
                ):
                    raise ValueError()
                pcm, state = await asyncio.to_thread(
                    render,
                    prompt,
                    notes,
                    state,
                    controller,
                    attention,
                    meditation,
                    distance,
                    jitter,
                    role,
                )
                await ws.send_bytes(pcm)
        except (ValueError, TypeError):
            await ws.close(code=1008)
        except (TimeoutError, ConnectionError):
            pass
        except Exception:
            logging.exception("MRT generation failed")
            await ws.close(code=1011)
    return ws


async def index(request: web.Request) -> web.FileResponse:
    return web.FileResponse(DIST / "index.html", headers={"Cache-Control": "no-cache"})


def initialize_model():
    """Initialize the same backend for serving and offline evaluation."""
    global MODEL_SIZE, model, anchor_embs, controller
    if "model" in globals():
        return
    if jax.default_backend() != "gpu":
        raise RuntimeError("CUDA required")
    MODEL_SIZE = DEFAULT_MODEL_SIZE
    # Unify weights & compute to bfloat16 before AOT compile for ~2x faster decode
    if MODEL_SIZE.startswith("mrt3"):
        mrt_model.MagentaRTA2A.param_dtype = jnp.bfloat16
        mrt_model.MagentaRTA2A.compute_dtype = jnp.bfloat16
    _orig_load = mrt_sys._load_jax_weights
    mrt_sys._load_jax_weights = lambda p: jax.tree.map(
        lambda x: x.astype(jnp.bfloat16) if hasattr(x, "dtype") and x.dtype == jnp.float32 else x,
        _orig_load(p),
    )
    default_cfg = (
        {"musiccoca": 3.0, "audio": 1.0, "role": 1.0}
        if MODEL_SIZE.startswith("mrt3")
        else {"musiccoca": 3.0, "notes": 1.0, "drums": 1.0}
    )
    model = MagentaRTJax(
        size=MODEL_SIZE,
        temperature=1.3,
        top_k=40,
        cfg_scales=default_cfg,
    )
    embed_style.cache_clear()
    anchor_embs = np.stack([embed_style(p) for p in DEFAULT_STYLE_ANCHORS])
    controller = LatentSteeringController(anchor_embs, ACTOR_CKPT_PATH)


if __name__ == "__main__":
    initialize_model()
    render(DEFAULT_PROMPT, [], None, controller)
    app = web.Application()
    app.router.add_get("/mrt", stream)
    app.router.add_get("/", index)
    app.router.add_static("/", DIST)
    web.run_app(app, host="127.0.0.1", port=8765)

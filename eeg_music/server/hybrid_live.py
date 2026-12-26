"""WebSocket server exposing ``/hybrid_mrt`` and ``/health`` for dual-path streaming.

Supports injectable ``HybridBackend`` implementations so tests run offline
without JAX/GPU, and a lazy ``MRT3HybridBackend`` for live GPU serving.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import math
import os
import time
from typing import Any, Protocol

import numpy as np
from aiohttp import WSMsgType, web

from eeg_music.hybrid.eeg_modulation import resolve_header_eeg_modulation

SAMPLE_RATE = 48000
FRAME_SAMPLES = 1920
FRAMES_PER_BLOCK = 5
BLOCK_SAMPLES = FRAME_SAMPLES * FRAMES_PER_BLOCK  # 9600 samples = 200 ms
DEFAULT_PROMPT = "warm ambient piano and soft strings"
DEFAULT_ROLE = "bass+drums+other"
_ALLOWED_SOURCES = {"user_lead", "clean_lead", None}


class HybridBackend(Protocol):
    def reset(self) -> None: ...

    def process_chunk(
        self,
        header: dict[str, Any],
        lead_audio: np.ndarray,
        step_frames: int,
    ) -> tuple[np.ndarray, dict[str, Any]]: ...


def _decode_int16_pcm(raw: bytes, samples: int, channels: int) -> np.ndarray:
    expected_bytes = samples * channels * 2
    if len(raw) != expected_bytes:
        raise ValueError(
            f"PCM byte length mismatch: expected {expected_bytes}, got {len(raw)}"
        )
    arr = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if channels == 1:
        return arr.reshape(samples)
    return arr.reshape(samples, channels)


def _encode_int16_stereo_pcm(audio: np.ndarray, expected_samples: int = BLOCK_SAMPLES) -> bytes:
    arr = np.asarray(audio, dtype=np.float32)
    if arr.shape != (expected_samples, 2) or not np.all(np.isfinite(arr)):
        raise RuntimeError(
            f"Backend produced invalid AI PCM shape={arr.shape} (expected {(expected_samples, 2)})"
        )
    return (np.clip(arr, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()


def _compile_block(live, encoder):
    """Fuse causal guide encoding and MRT sampling, keeping both states on device."""
    import jax
    import jax.numpy as jnp
    import sequence_layers.jax as sl

    model = live.model
    sampler = model._sampler
    rngs = {"params": jax.random.PRNGKey(42), "random": jax.random.PRNGKey(0)}
    start = 0
    for cfg in model._model.input_configs:
        if cfg.key == live.INPUT_SPECTROSTREAM.key:
            break
        start += cfg.rvq_truncation_level
    else:
        raise ValueError("Missing MRT audio conditioning")
    end = start + encoder.n
    offset = cfg.token_offset

    def condition(m, x, state, constants):
        if m.layers[0].encoder_lookahead != 0:
            raise ValueError("Batched MRT3 requires zero encoder lookahead")
        return m.layers[0].encoder.body.step(x, state, training=False, constants=constants)

    # Single-stream A2A has tokenized guidance and no forced outputs. Keep
    # the upstream RNG shape and fold order so seeded replay stays identical.
    top_k = model.top_k

    def decode(m, source, previous, state, constants):
        layer = m.layers[0]
        decoder = layer.decoder
        inputs = {**constants, layer.conditioning_name: source}
        if not top_k or set(constants) != {"temperature", "top_k"}:
            return decoder.step(previous, state, training=False, constants=inputs)

        rng, frame, temporal, step = state
        cfg = decoder.config
        embedded = decoder.embedder(frame, training=False)
        x, temporal = decoder.temporal_body.step(
            embedded.apply_values(jnp.mean, axis=-2), temporal,
            training=False, constants=inputs,
        )
        depth = decoder.depth_body.get_initial_state(1, x.channel_spec, training=False)
        samples = []
        for i in range(cfg.num_codebooks):
            logits, depth = decoder.depth_body.step(x, depth, training=False)
            lo = cfg.num_reserved_tokens + i * cfg.codebook_size
            hi = lo + cfg.codebook_size
            # Only one RVQ codebook is legal at this depth. Avoid a full
            # vocabulary sort, retaining all ties at the kth threshold.
            values = logits.values
            cap = cfg.soft_cap_logits
            if cap is not None:
                values = jnp.tanh(values / cap) * cap
            # Slicing before the full soft cap changes XLA rounding and
            # diverges on seeded A6000 replay. Preserve that boundary.
            values = jax.lax.optimization_barrier(values.astype(jnp.float32))[..., lo:hi]
            cutoff = jax.lax.top_k(values, min(top_k, cfg.codebook_size))[0][..., -1:]
            noise = jax.random.gumbel(rng[0], logits.shape, dtype=jnp.float32)[..., lo:hi]
            scores = values + noise * constants["temperature"]
            ids = jnp.argmax(jnp.where(values >= cutoff, scores, -jnp.inf), axis=-1) + lo
            token = logits.apply_values(lambda _: ids).mask_invalid()
            rng = jax.vmap(jax.random.fold_in)(rng, step)
            samples.append(token.values)
            x = decoder.embedder(token, training=False)
        frame = sl.Sequence.from_values(jnp.stack(samples, axis=-1))
        return frame, (rng, frame, temporal, step + 1)

    def render(m, x, states):
        updated = []
        for layer, state in zip(m.layers[1:], states, strict=True):
            x, state = layer.step(x, state, training=False)
            updated.append(state)
        return x.values, tuple(updated)

    def run(params, state, enc_state, mono, block, constants, latest):
        y, enc_state = encoder.step(mono[None], enc_state)
        codes = y.values.reshape(FRAMES_PER_BLOCK, encoder.n)
        valid = y.mask.reshape(-1) & (codes >= 0).all(axis=1)
        guides = jnp.where(valid[:, None], codes, -1)
        index = jnp.max(jnp.where(valid, jnp.arange(FRAMES_PER_BLOCK), 0))
        inputs = jnp.where(latest, guides[index], guides)
        values = jnp.repeat(block.values, FRAMES_PER_BLOCK, axis=1)
        x = sl.Sequence.from_values(values.at[0, :, start:end].set(inputs + offset))

        # MRT3 A2A has a causal encoder, tokenized CFG and no sampler delay.
        (context, previous, decoder, delay), *audio_states = state
        encoded, context = sampler.apply(
            params, x, context, constants, method=condition, rngs=rngs
        )

        def step(carry, i):
            prev, dec = carry
            source = jax.tree.map(lambda a: jax.lax.dynamic_slice_in_dim(a, i, 1, axis=1), encoded)
            out, dec = sampler.apply(
                params, source, prev, dec, constants, method=decode, rngs=rngs
            )
            return (sl.MaskedSequence(out.values, out.mask), dec), out.values

        (previous, decoder), tokens = jax.lax.scan(
            step, (previous, decoder), jnp.arange(FRAMES_PER_BLOCK)
        )
        pcm, audio_states = sampler.apply(
            params, sl.Sequence.from_values(tokens.reshape(1, FRAMES_PER_BLOCK, -1)),
            audio_states, method=render, rngs=rngs,
        )
        state = ((context, previous, decoder, delay), *audio_states)
        return state, enc_state, pcm.reshape(BLOCK_SAMPLES, 2), guides

    return jax.jit(run, donate_argnums=(1,))


class MRT3HybridBackend:
    """Lazy-initialized MRT3 + streaming SpectroStream GuideEncoder backend.

    Supports ``step_frames=5`` (single MRT3 call using latest encoded 40 ms frame
    for <200 ms real-time throughput) and ``step_frames=1`` (5 causal 1-frame calls).
    """

    def __init__(
        self,
        live: Any | None = None,
        encoder: Any | None = None,
        init_state_fn: Any | None = None,
        seed: int = 0,
    ) -> None:
        self._live = live
        self._encoder = encoder
        self._init_state_fn = init_state_fn
        self._seed = int(seed)
        self._mrt_state: Any = None
        self._enc_state: Any = None
        self._block = None
        self._conditioning_key = None
        self._conditioning = None
        self._styles: dict[str, list[int]] = {}

    def initialize(self) -> None:
        if self._live is None:
            from eeg_music.server import mrt_live as live_mod

            live_mod.initialize_model()
            self._live = live_mod
        if self._encoder is None:
            from eeg_music.rl.mrt_replay import GuideEncoder

            self._encoder = GuideEncoder(self._live)
            self._block = _compile_block(self._live, self._encoder)
        if self._init_state_fn is None:
            from eeg_music.rl.mrt_replay import initial_state

            self._init_state_fn = initial_state

    def reset(self) -> None:
        self.initialize()
        self._mrt_state = self._init_state_fn(self._live.model, self._seed)
        self._enc_state = self._encoder.initial

    def process_chunk(
        self,
        header: dict[str, Any],
        lead_audio: np.ndarray,
        step_frames: int,
    ) -> tuple[np.ndarray, dict[str, Any]]:
        if step_frames not in (1, 5):
            raise ValueError(f"Unsupported step_frames={step_frames}; expected 1 or 5")
        self.initialize()
        if self._mrt_state is None:
            self.reset()

        mono = (
            lead_audio.mean(axis=1).astype(np.float32)
            if lead_audio.ndim == 2
            else lead_audio.astype(np.float32)
        )
        if mono.shape != (BLOCK_SAMPLES,):
            raise ValueError(f"Expected {BLOCK_SAMPLES} lead samples, got {mono.shape}")

        live = self._live
        n_rvq = int(live.INPUT_SPECTROSTREAM.rvq_truncation_level)
        eeg_mod = resolve_header_eeg_modulation(header)
        if eeg_mod is not None:
            prompt = eeg_mod.effective_prompt
            role_name = eeg_mod.role
            cfg_scales = {
                "musiccoca": eeg_mod.musiccoca_cfg,
                "audio": eeg_mod.audio_cfg,
                "role": eeg_mod.role_cfg,
            }
        else:
            prompt = str(header.get("prompt", DEFAULT_PROMPT))
            role_name = str(header.get("role", DEFAULT_ROLE))
            cfg_scales = {
                "musiccoca": float(header.get("musiccoca_cfg", 3.0)),
                "audio": float(header.get("audio_cfg", 1.5)),
                "role": float(header.get("role_cfg", 1.0)),
            }
        role_idx = (
            live.ROLE_NAMES.index(role_name)
            if role_name in live.ROLE_NAMES
            else 0
        )

        t_gen_start = time.time()
        started = time.perf_counter()
        if prompt not in self._styles:
            if len(self._styles) >= 32:
                self._styles.pop(next(iter(self._styles)))
            tokens = live.model.tokenize_style(live.embed_style(prompt))
            limit = live.MUSICCOCA.rvq_truncation_level
            self._styles[prompt] = np.asarray(tokens).reshape(-1)[:limit].tolist()
        style_tokens = self._styles[prompt]

        if self._block is not None:
            model = live.model
            # Guide tokens are inserted on device. Reuse only the static inputs.
            key = (tuple(style_tokens), role_idx, tuple(cfg_scales.items()), model.temperature, model.top_k)
            if key != self._conditioning_key:
                self._conditioning = model._build_conditioning(
                    {live.MUSICCOCA.key: style_tokens, live.ROLE.key: [role_idx]}, cfg_scales
                )
                self._conditioning_key = key
            block, constants = self._conditioning
            self._mrt_state, self._enc_state, samples, guides = self._block(
                model._params, self._mrt_state, self._enc_state, mono,
                block, constants, np.bool_(step_frames == 5),
            )
            pcm = np.asarray(samples, dtype=np.int16).astype(np.float32) / 32768.0
            frame_tokens = np.asarray(guides)
        else:
            # Encode all 5 x 40 ms clean user lead frames through streaming GuideEncoder
            frame_tokens = []
            for f in range(FRAMES_PER_BLOCK):
                sl = mono[f * FRAME_SAMPLES : (f + 1) * FRAME_SAMPLES]
                toks, self._enc_state = self._encoder.frame(sl, self._enc_state)
                if toks is None or len(toks) != n_rvq or any(t < 0 for t in toks):
                    toks = [-1] * n_rvq
                frame_tokens.append([int(t) for t in toks])

            if step_frames == 5:
                frame_tokens_to_use = [next(
                    (t for t in reversed(frame_tokens) if min(t) >= 0), [-1] * n_rvq
                )]
            else:
                frame_tokens_to_use = frame_tokens
            parts = []
            for toks in frame_tokens_to_use:
                audio_out, self._mrt_state = live.model.generate(
                    conditioning={
                        live.MUSICCOCA.key: style_tokens,
                        live.ROLE.key: [role_idx],
                        live.INPUT_SPECTROSTREAM.key: toks,
                    },
                    cfg_scales=cfg_scales,
                    frames=step_frames,
                    state=self._mrt_state,
                )
                parts.append(np.asarray(audio_out.samples, dtype=np.float32))
            pcm = np.concatenate(parts, axis=0)

        t_gen_end = time.time()
        out_meta: dict[str, Any] = {
            "t_generate_start": t_gen_start,
            "t_generate_end": t_gen_end,
            "generate_ms": round(1000.0 * (time.perf_counter() - started), 2),
            "step_frames": step_frames,
            "guide_masked_frac": round(
                float(np.mean(np.asarray(frame_tokens, dtype=np.int32) < 0)), 4
            ),
        }
        if eeg_mod is not None:
            out_meta["eeg_modulation"] = eeg_mod.to_dict()
        return pcm, out_meta


def _validate_header(data: Any, default_step_frames: int) -> tuple[dict[str, Any], int, int, int]:
    if not isinstance(data, dict):
        raise ValueError("Header must be a JSON object")

    source = data.get("source")
    if source not in _ALLOWED_SOURCES:
        raise ValueError(f"Zero-feedback violation: disallowed source={source!r}")

    lead_samples = int(data.get("lead_samples", BLOCK_SAMPLES))
    lead_channels = int(data.get("lead_channels", 1))
    if lead_samples != BLOCK_SAMPLES:
        raise ValueError(f"Expected lead_samples={BLOCK_SAMPLES}, got {lead_samples}")
    if lead_channels not in (1, 2):
        raise ValueError(f"Expected lead_channels in (1, 2), got {lead_channels}")

    step_frames = int(data.get("step_frames", default_step_frames))
    if step_frames not in (1, 5):
        raise ValueError(f"Expected step_frames in (1, 5), got {step_frames}")

    for cfg_key in ("musiccoca_cfg", "audio_cfg", "role_cfg"):
        if cfg_key in data:
            v = float(data[cfg_key])
            if not math.isfinite(v) or v < 0.0:
                raise ValueError(f"Invalid {cfg_key}={v}")

    prompt = data.get("prompt", DEFAULT_PROMPT)
    if not isinstance(prompt, str) or len(prompt) > 300:
        raise ValueError("Invalid prompt")

    # Validate optional EEG modulation payload / preset early.
    resolve_header_eeg_modulation(data)

    return data, lead_samples, lead_channels, step_frames


HYBRID_BACKEND_KEY = web.AppKey("hybrid_backend", Any)
HYBRID_LOCK_KEY = web.AppKey("hybrid_lock", asyncio.Lock)


def create_hybrid_app(
    backend: HybridBackend | None = None,
    default_step_frames: int = 5,
    allowed_hosts: tuple[str, ...] = ("localhost", "127.0.0.1"),
) -> web.Application:
    """Create aiohttp WebSocket app serving ``/hybrid_mrt`` and ``/health``."""
    if default_step_frames not in (1, 5):
        raise ValueError("default_step_frames must be 1 or 5")

    active_backend: HybridBackend = backend if backend is not None else MRT3HybridBackend()
    lock = asyncio.Lock()
    active_sockets: set[web.WebSocketResponse] = set()
    allow_all_hosts = "*" in allowed_hosts

    async def health(request: web.Request) -> web.Response:
        return web.json_response(
            {
                "status": "ok",
                "endpoint": "/hybrid_mrt",
                "busy": lock.locked(),
                "default_step_frames": default_step_frames,
                "block_samples": BLOCK_SAMPLES,
                "sample_rate": SAMPLE_RATE,
            },
            headers={"Access-Control-Allow-Origin": "*"},
        )

    async def hybrid_mrt_ws(request: web.Request) -> web.WebSocketResponse:
        host = request.host.split(":")[0]
        if allowed_hosts and not allow_all_hosts and host not in allowed_hosts:
            raise web.HTTPForbidden()

        ws = web.WebSocketResponse(compress=False, max_msg_size=1024 * 1024, receive_timeout=30.0)
        await ws.prepare(request)

        if lock.locked():
            await ws.close(code=1013, message=b"Busy")
            return ws

        async with lock:
            active_sockets.add(ws)
            try:
                await asyncio.to_thread(active_backend.reset)
                while True:
                    hdr_msg = await ws.receive()
                    if hdr_msg.type in (WSMsgType.CLOSE, WSMsgType.CLOSED, WSMsgType.CLOSING):
                        break
                    if hdr_msg.type != WSMsgType.TEXT:
                        raise ValueError("Expected JSON TEXT header frame")
                    header, lead_samples, lead_channels, step_frames = _validate_header(
                        hdr_msg.json(), default_step_frames
                    )

                    pcm_msg = await ws.receive()
                    if pcm_msg.type in (WSMsgType.CLOSE, WSMsgType.CLOSED, WSMsgType.CLOSING):
                        break
                    if pcm_msg.type != WSMsgType.BINARY:
                        raise ValueError("Expected BINARY int16 clean lead PCM frame")

                    t_server_recv = time.time()
                    lead_audio = _decode_int16_pcm(pcm_msg.data, lead_samples, lead_channels)
                    ai_pcm, meta = await asyncio.to_thread(
                        active_backend.process_chunk, header, lead_audio, step_frames
                    )
                    ai_bytes = _encode_int16_stereo_pcm(ai_pcm, expected_samples=BLOCK_SAMPLES)

                    t_gen_start = float(meta.get("t_generate_start", t_server_recv))
                    t_gen_end = float(meta.get("t_generate_end", time.time()))
                    gen_ms = float(meta.get("generate_ms", 1000.0 * (t_gen_end - t_gen_start)))

                    reply_meta: dict[str, Any] = {
                        "chunk_index": int(header.get("chunk_index", 0)),
                        "t_capture": float(header.get("t_capture", t_server_recv)),
                        "t_server_recv": t_server_recv,
                        "t_generate_start": t_gen_start,
                        "t_generate_end": t_gen_end,
                        "generate_ms": round(gen_ms, 2),
                        "ai_samples": BLOCK_SAMPLES,
                        "ai_channels": 2,
                        "step_frames": int(meta.get("step_frames", step_frames)),
                    }
                    if "eeg_modulation" in meta:
                        reply_meta["eeg_modulation"] = meta["eeg_modulation"]
                    await ws.send_str(json.dumps(reply_meta))
                    await ws.send_bytes(ai_bytes)
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                logging.warning("hybrid_mrt client error: %s", exc)
                if not ws.closed:
                    await ws.close(code=1008, message=str(exc)[:120].encode("utf-8", "ignore"))
            except (asyncio.TimeoutError, ConnectionError):
                pass
            except Exception:
                logging.exception("hybrid_mrt generation failed")
                if not ws.closed:
                    await ws.close(code=1011, message=b"Generation error")
            finally:
                active_sockets.discard(ws)
        return ws

    async def on_shutdown(app: web.Application) -> None:
        for sock in list(active_sockets):
            if not sock.closed:
                await sock.close(code=1001, message=b"Server shutdown")

    app = web.Application()
    app.on_shutdown.append(on_shutdown)
    app.router.add_get("/health", health)
    app.router.add_get("/hybrid_mrt", hybrid_mrt_ws)
    app[HYBRID_BACKEND_KEY] = active_backend
    app[HYBRID_LOCK_KEY] = lock
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="Hybrid MRT3 dual-path WebSocket server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--step-frames", type=int, choices=(1, 5), default=5)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument(
        "--allowed-host",
        action="append",
        default=[],
        help="Additional allowed Host header value (repeatable; use '*' to allow all).",
    )
    args = parser.parse_args()

    allowed: list[str] = ["localhost", "127.0.0.1"]
    if args.host not in ("", "0.0.0.0", "::", *allowed):
        allowed.append(args.host)
    for extra in args.allowed_host:
        if extra and extra not in allowed:
            allowed.append(extra)

    # Set before the lazy JAX import. Respect operator overrides.
    os.environ.setdefault("JAX_COMPILATION_CACHE_DIR", os.path.expanduser("~/.cache/eeg_music_jax"))
    os.environ.setdefault("XLA_PYTHON_CLIENT_PREALLOCATE", "false")
    os.environ.setdefault(
        "XLA_FLAGS",
        "--xla_gpu_experimental_vmm_disabled=true "
        "--xla_gpu_enable_command_buffer=FUSION,CUBLAS,CUBLASLT,CUDNN,WHILE,CONDITIONAL,CUSTOM_CALL",
    )
    backend = MRT3HybridBackend(seed=args.seed)
    backend.reset()
    # Initial and steady-state pytrees can produce distinct executables.
    for _ in range(3):
        _, stats = backend.process_chunk({}, np.zeros(BLOCK_SAMPLES, np.float32), args.step_frames)
        print(f"Hybrid warmup {stats['generate_ms']} ms", flush=True)
    backend.reset()
    app = create_hybrid_app(
        backend=backend,
        default_step_frames=args.step_frames,
        allowed_hosts=tuple(allowed),
    )
    web.run_app(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()

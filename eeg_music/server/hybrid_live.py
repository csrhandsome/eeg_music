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
import time
from typing import Any, Protocol

import numpy as np
from aiohttp import WSMsgType, web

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

    def initialize(self) -> None:
        if self._live is None:
            from eeg_music.server import mrt_live as live_mod

            live_mod.initialize_model()
            self._live = live_mod
        if self._encoder is None:
            from eeg_music.rl.mrt_replay import GuideEncoder

            self._encoder = GuideEncoder(self._live)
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
        prompt = str(header.get("prompt", DEFAULT_PROMPT))
        role_name = str(header.get("role", DEFAULT_ROLE))
        role_idx = (
            live.ROLE_NAMES.index(role_name)
            if role_name in live.ROLE_NAMES
            else 0
        )
        cfg_scales = {
            "musiccoca": float(header.get("musiccoca_cfg", 3.0)),
            "audio": float(header.get("audio_cfg", 1.5)),
            "role": float(header.get("role_cfg", 1.0)),
        }

        t_gen_start = time.time()
        z_style = live.embed_style(prompt)
        style_tokens = (
            np.asarray(live.model.tokenize_style(z_style))
            .reshape(-1)[: live.MUSICCOCA.rvq_truncation_level]
            .tolist()
        )

        # Encode all 5 x 40 ms clean user lead frames through streaming GuideEncoder
        frame_tokens: list[list[int]] = []
        for f in range(FRAMES_PER_BLOCK):
            sl = mono[f * FRAME_SAMPLES : (f + 1) * FRAME_SAMPLES]
            toks, self._enc_state = self._encoder.frame(sl, self._enc_state)
            if toks is None or len(toks) != n_rvq or any(t < 0 for t in toks):
                toks = [-1] * n_rvq
            frame_tokens.append([int(t) for t in toks])

        if step_frames == 5:
            # Choose the latest valid encoded 40 ms frame in this 200 ms block
            chosen = [-1] * n_rvq
            for toks in reversed(frame_tokens):
                if all(t >= 0 for t in toks):
                    chosen = toks
                    break
            audio_out, self._mrt_state = live.model.generate(
                conditioning={
                    live.MUSICCOCA.key: style_tokens,
                    live.ROLE.key: [role_idx],
                    live.INPUT_SPECTROSTREAM.key: chosen,
                },
                cfg_scales=cfg_scales,
                frames=5,
                state=self._mrt_state,
            )
            pcm = np.asarray(audio_out.samples, dtype=np.float32)
        else:
            parts: list[np.ndarray] = []
            for toks in frame_tokens:
                audio_out, self._mrt_state = live.model.generate(
                    conditioning={
                        live.MUSICCOCA.key: style_tokens,
                        live.ROLE.key: [role_idx],
                        live.INPUT_SPECTROSTREAM.key: toks,
                    },
                    cfg_scales=cfg_scales,
                    frames=1,
                    state=self._mrt_state,
                )
                parts.append(np.asarray(audio_out.samples, dtype=np.float32))
            pcm = np.concatenate(parts, axis=0)

        t_gen_end = time.time()
        return pcm, {
            "t_generate_start": t_gen_start,
            "t_generate_end": t_gen_end,
            "generate_ms": round(1000.0 * (t_gen_end - t_gen_start), 2),
            "step_frames": step_frames,
            "guide_masked_frac": round(
                float(np.mean(np.asarray(frame_tokens, dtype=np.int32) < 0)), 4
            ),
        }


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

    async def health(request: web.Request) -> web.Response:
        return web.json_response(
            {
                "status": "ok",
                "endpoint": "/hybrid_mrt",
                "busy": lock.locked(),
                "default_step_frames": default_step_frames,
                "block_samples": BLOCK_SAMPLES,
                "sample_rate": SAMPLE_RATE,
            }
        )

    async def hybrid_mrt_ws(request: web.Request) -> web.WebSocketResponse:
        host = request.host.split(":")[0]
        if allowed_hosts and host not in allowed_hosts:
            raise web.HTTPForbidden()

        ws = web.WebSocketResponse(max_msg_size=1024 * 1024, receive_timeout=30.0)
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

                    reply_meta = {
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
    args = parser.parse_args()

    backend = MRT3HybridBackend(seed=args.seed)
    backend.initialize()
    backend.reset()
    app = create_hybrid_app(backend=backend, default_step_frames=args.step_frames)
    web.run_app(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()

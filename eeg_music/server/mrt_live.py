"""Loopback-only MRT2 stream. Run with the Magenta JAX environment."""
import asyncio
import logging
from functools import lru_cache
from pathlib import Path

import jax
import numpy as np
from aiohttp import web, WSMsgType
from magenta_rt import MagentaRTJax
from magenta_rt.config import MUSICCOCA, PIANOROLL_WITH_ONSETS

DIST = Path(__file__).resolve().parents[2] / "frontend/dist"
DEFAULT = "warm ambient piano"
lock = asyncio.Lock()


@lru_cache(maxsize=16)
def style(prompt):
    return model.embed_style(prompt, use_mapper=True)


def render(prompt, notes, state):
    controls = {MUSICCOCA.key: style(prompt)}
    if notes:
        roll = [0] * 128
        for pitch in notes:
            roll[pitch] = 3
        controls[PIANOROLL_WITH_ONSETS.key] = roll
    audio, state = model.generate(conditioning=controls, frames=5, state=state)
    pcm = np.asarray(audio.samples, dtype="<f4")
    if pcm.shape != (9600, 2) or not np.isfinite(pcm).all():
        raise RuntimeError("Unexpected audio output")
    return (np.clip(pcm, -1, 1) * 32767).astype("<i2").tobytes(), state


async def stream(request):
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
    async with lock:
        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    break
                data = msg.json()
                if not isinstance(data, dict):
                    raise ValueError()
                prompt = data.get("prompt", DEFAULT)
                notes = data.get("notes", [])
                if not isinstance(prompt, str) or len(prompt) > 300:
                    raise ValueError()
                if not isinstance(notes, list) or len(notes) > 128 or any(
                    type(p) is not int or not 0 <= p < 128 for p in notes
                ):
                    raise ValueError()
                pcm, state = await asyncio.to_thread(render, prompt, notes, state)
                await ws.send_bytes(pcm)
        except (ValueError, TypeError):
            await ws.close(code=1008)
        except (TimeoutError, ConnectionError):
            pass
        except Exception:
            logging.exception("MRT generation failed")
            await ws.close(code=1011)
    return ws


async def index(request):
    return web.FileResponse(DIST / "index.html", headers={"Cache-Control": "no-cache"})


if __name__ == "__main__":
    if jax.default_backend() != "gpu":
        raise RuntimeError("CUDA required")
    model = MagentaRTJax(size="mrt2_small", temperature=1.3, top_k=40)
    render(DEFAULT, [], None)
    app = web.Application()
    app.router.add_get("/mrt", stream)
    app.router.add_get("/", index)
    app.router.add_static("/", DIST)
    web.run_app(app, host="127.0.0.1", port=8765)

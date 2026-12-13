"""Persistent stdio worker for running MagentaRTJax in a separate venv.

Used when PyTorch RL training (`eeg_music/.venv`) and MagentaRTJax
(`magenta-realtime/.venv`) live in separate Python environments.
"""

from __future__ import annotations

import argparse
import os
import pickle
import struct
import sys

os.environ.setdefault("XLA_FLAGS", "--xla_gpu_experimental_vmm_disabled=true")
os.environ.setdefault("JAX_PLATFORMS", "cuda")
os.environ.setdefault("XLA_PYTHON_CLIENT_PREALLOCATE", "false")

import numpy as np


def _read_msg() -> dict | None:
    header = sys.stdin.buffer.read(4)
    if not header:
        return None
    (length,) = struct.unpack("<I", header)
    payload = sys.stdin.buffer.read(length)
    if len(payload) != length:
        return None
    return pickle.loads(payload)


def _write_msg(obj: dict) -> None:
    data = pickle.dumps(obj, protocol=pickle.HIGHEST_PROTOCOL)
    sys.stdout.buffer.write(struct.pack("<I", len(data)))
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mrt-model", required=True)
    parser.add_argument("--frames", type=int, default=5)
    args = parser.parse_args()

    from magenta_rt import MagentaRTJax
    from magenta_rt.config import INPUT_SPECTROSTREAM, MUSICCOCA, ROLE

    default_cfg = (
        {"musiccoca": 3.0, "audio": 1.0, "role": 1.0}
        if args.mrt_model.startswith("mrt3")
        else {"musiccoca": 3.0, "notes": 1.0, "drums": 1.0}
    )
    model = MagentaRTJax(
        size=args.mrt_model,
        temperature=1.3,
        top_k=40,
        cfg_scales=default_cfg,
    )
    state = None
    _write_msg({"ok": True, "sample_rate": int(getattr(model, "sample_rate", 48000))})

    while True:
        msg = _read_msg()
        if msg is None:
            break
        cmd = msg.get("cmd")
        try:
            if cmd == "embed_anchors":
                embs = []
                for p in msg["prompts"]:
                    e = np.asarray(model.embed_style(p, use_mapper=True), dtype=np.float32)
                    n = float(np.linalg.norm(e))
                    embs.append((e / n) if n > 1e-8 else e)
                _write_msg({"ok": True, "embeddings": np.stack(embs, axis=0)})
            elif cmd == "reset":
                state = None
                _write_msg({"ok": True})
            elif cmd == "generate":
                z_curr = np.asarray(msg["z_curr"], dtype=np.float32)
                musiccoca_cfg = float(msg["musiccoca_cfg"])
                audio_cfg = float(msg["audio_cfg"])
                controls: dict[str, object] = {MUSICCOCA.key: z_curr}
                if args.mrt_model.startswith("mrt3"):
                    controls[ROLE.key] = [6]
                    controls[INPUT_SPECTROSTREAM.key] = (
                        [-1] * INPUT_SPECTROSTREAM.rvq_truncation_level
                    )
                    cfg_scales = {
                        "musiccoca": musiccoca_cfg,
                        "audio": audio_cfg,
                        "role": 1.0,
                    }
                else:
                    cfg_scales = {"musiccoca": musiccoca_cfg, "notes": 1.0, "drums": 1.0}

                audio, state = model.generate(
                    conditioning=controls,
                    cfg_scales=cfg_scales,
                    frames=args.frames,
                    state=state,
                )
                pcm = np.asarray(audio.samples, dtype=np.float32)
                _write_msg({"ok": True, "pcm": pcm})
            elif cmd == "close":
                _write_msg({"ok": True})
                break
            else:
                _write_msg({"ok": False, "error": f"Unknown cmd: {cmd}"})
        except Exception as exc:
            _write_msg({"ok": False, "error": repr(exc)})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

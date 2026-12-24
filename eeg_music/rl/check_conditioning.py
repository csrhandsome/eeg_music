"""Exercise PPO and live conditioning on real text embeddings without audio generation."""

import argparse
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from eeg_music.rl.envs.steering_control import DEFAULT_STYLE_ANCHORS
from eeg_music.rl.mrt_replay import training_replay, verify_step


def main():
    from magenta_rt.musiccoca import MusicCoCa

    from eeg_music.server import mrt_live as live

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--save-anchors", type=Path)
    parser.add_argument("--checkpoint", type=Path, default=live.ACTOR_CKPT_PATH)
    args = parser.parse_args()
    encoder = MusicCoCa()
    # MRT3's embed_style delegates to this same encoder. Avoid loading the sampler.
    with patch.object(
        live, "model", SimpleNamespace(embed_style=encoder.embed), create=True
    ):
        live.embed_style.cache_clear()
        anchors = np.stack([live.embed_style(p) for p in DEFAULT_STYLE_ANCHORS])
        if args.save_anchors:
            with args.save_anchors.open("xb") as f:
                np.savez(f, prompts=DEFAULT_STYLE_ANCHORS, embeddings=anchors)
        ctl = live.LatentSteeringController(anchors, args.checkpoint)
        if ctl.actor is None:
            raise RuntimeError("Checkpoint failed to load")
        rows = []
        for text in (
            "warm ambient piano",
            "rhythmic electronic dance",
            "acoustic jazz trio",
        ):
            p = live.embed_style(text)
            for zero in (True, False):
                branches = []
                for level in (-1, 1):
                    ctl.reset()
                    env = training_replay(ctl, p, 0, 60)
                    codes = []
                    for i in range(60):
                        a = 50 + 30 * level if 20 <= i < 40 else 50
                        z, scales = ctl.step(text, a, 100 - a, zero_action=zero)
                        train_z = verify_step(env, ctl, a, 100 - a, zero, z, scales)
                        code = encoder.tokenize(z)
                        np.testing.assert_array_equal(code, encoder.tokenize(train_z))
                        codes.append(code)
                    branches.append(np.asarray(codes))
                changed = branches[0] != branches[1]
                if changed[:20].any() or (zero and changed.any()):
                    raise RuntimeError("EEG leaked into the fixed text condition")
                rows.append(
                    {
                        "prompt": text,
                        "zero_action": zero,
                        "changed_fraction": float(changed[20:40].mean()),
                    }
                )
        print(
            json.dumps(
                {
                    "verified_steps": len(rows) * 120,
                    "step_eta": ctl.cfg.step_eta,
                    "prompt_blend": ctl.cfg.prompt_blend,
                    "pairs": rows,
                },
                indent=2,
            )
        )


if __name__ == "__main__":
    main()

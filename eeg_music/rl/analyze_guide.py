"""Check paired B/B0 runs and separate guide changes from musical responses."""

import argparse
import json
from pathlib import Path

import numpy as np
from scipy.io import wavfile

from eeg_music.rl.mrt_replay import BLOCK, SR, onsets


def pulse_strength(pcm, hz=3.0):
    """Normalized magnitude of the 10 ms RMS envelope at the fast guide rate."""
    x = pcm.astype(float).reshape(-1, SR // 100, 2)
    rms = np.sqrt(np.mean(x**2, axis=(1, 2)))
    phase = np.exp(-2j * np.pi * hz * np.arange(len(rms)) / 100)
    return float(abs((rms - rms.mean()) @ phase) / max(rms.sum(), 1e-9))


def analyze_pair(dynamic, fixed, prefix, hold):
    start, stop = prefix * SR, (prefix + hold) * SR

    def read(folder, branch):
        sr, pcm = wavfile.read(folder / f"{branch}.wav")
        if sr != SR or pcm.shape != ((prefix + 2 * hold) * SR, 2):
            raise ValueError(f"Unexpected audio format in {folder}/{branch}")
        return pcm

    base = read(fixed, "neutral")
    for folder, branches in [
        (fixed, ("high", "low", "repeat")),
        (dynamic, ("neutral", "repeat")),
    ]:
        for branch in branches:
            if not np.array_equal(read(folder, branch), base):
                raise ValueError(f"Unmatched control in {folder}/{branch}")

    row = {}
    with np.load(fixed / "neutral.npz") as trace:
        codes = trace["guide"]
        style = trace["style"]
        cfg = trace["cfg"]
    for branch in ("high", "low"):
        pcm = read(dynamic, branch)
        with np.load(dynamic / f"{branch}.npz") as trace:
            if not np.array_equal(style, trace["style"]) or not np.array_equal(
                cfg, trace["cfg"]
            ):
                raise ValueError("Style or CFG varied with guide")
            mismatch = np.any(trace["guide"] != codes, axis=-1).reshape(-1)
            changed = np.flatnonzero(mismatch)
        if (
            not len(changed)
            or changed[0] < prefix * 25
            or changed[0] >= (prefix + hold) * 25
        ):
            raise ValueError("Missing or premature guide intervention")
        first = int(changed[0]) * (BLOCK // 5)
        if not np.array_equal(base[:first], pcm[:first]):
            raise ValueError("Output changed before the guide")
        diff = np.flatnonzero(np.any(pcm[start:stop] != base[start:stop], axis=1))
        row[branch] = {
            "first_guide_s": (first - start) / SR,
            "first_pcm_s": float(diff[0] / SR) if len(diff) else None,
            "guide_frame_change": float(
                mismatch[prefix * 25 : (prefix + hold) * 25].mean()
            ),
            "onsets_hz": float(
                onsets(pcm)[prefix * 50 : (prefix + hold) * 50].sum() / hold
            ),
            "pulse_3hz": pulse_strength(pcm[start:stop]),
        }
    row["fixed_hz"] = float(
        onsets(base)[prefix * 50 : (prefix + hold) * 50].sum() / hold
    )
    row["delta_hz"] = row["high"]["onsets_hz"] - row["low"]["onsets_hz"]
    row["delta_pulse"] = row["high"]["pulse_3hz"] - row["low"]["pulse_3hz"]
    return row


def analyze(root):
    params = json.loads((root / "config.json").read_text())
    rows = []
    for index, prompt in enumerate(params["prompts"]):
        for seed in params["seeds"]:
            tag = f"p{index}_s{seed}"
            result = analyze_pair(
                root / f"{tag}_B", root / f"{tag}_B0", params["prefix"], params["hold"]
            )
            rows.append({"prompt": prompt, "seed": seed, **result})
    return {
        "pairs": rows,
        "positive": sum(r["delta_hz"] > 0 for r in rows),
        "mean_delta_hz": float(np.mean([r["delta_hz"] for r in rows])),
        "median_delta_hz": float(np.median([r["delta_hz"] for r in rows])),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    print(json.dumps(analyze(parser.parse_args().root), indent=2))

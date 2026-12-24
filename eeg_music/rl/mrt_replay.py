"""Paired, causal MRT3 replays. Run with python -m eeg_music.rl.mrt_replay."""

import argparse
import hashlib
import json
import time
from pathlib import Path

import numpy as np
from scipy.io import wavfile

from eeg_music.rl.envs.steering_control import (
    CONDITIONING_VERSION,
    normalize_vec,
    smooth_normalize_prompt,
    text_target_weights,
)
from eeg_music.rl.rewards.audio_reward import (
    AudioRewardConfig,
    SeamQuantiles,
    compute_seam_metrics,
)

SR = 48000
BLOCK = 9600
FIXED = {"musiccoca": 3.0, "audio": 1.0, "role": 1.0}
ACTORS = ("R", "Rfixed", "train", "trainZero", "trainObs", "liveZero")
BRANCHES = ("neutral", "repeat", "high", "low")


def stimulus(branch, index, prefix, hold):
    if prefix <= index < prefix + hold:
        return {"high": 1, "low": -1}.get(branch, 0)
    return 0


def guide(frame, level, previous_level=None):
    """Absolute sample clock, 90 BPM. Change subdivisions without retriggering."""
    samples = frame * 1920 + np.arange(1920)
    subdivision = {-1: 64000, 0: 32000, 1: 16000}[level]
    # Keep tails of notes triggered before a control change. The envelope is
    # shorter than a control block, so only the preceding level is needed.
    start = (frame // 5) * BLOCK
    onset = samples - samples % subdivision
    if previous_level is not None:
        old = {-1: 64000, 0: 32000, 1: 16000}[previous_level]
        onset = np.where(onset < start, (start - 1) // old * old, onset)
    t = (samples - onset) / SR
    return (0.55 * np.sin(2 * np.pi * 150 * t) * np.exp(-55 * t) * (t < 0.15)).astype(
        "f"
    )


class GuideEncoder:
    def __init__(self, live):
        import jax
        import jax.numpy as jnp
        import sequence_layers.jax as sl
        from magenta_rt.jax import spectrostream

        self.n = live.INPUT_SPECTROSTREAM.rvq_truncation_level
        module = spectrostream.stft_spectrostream_40ms_generic_48khz_stereo_config(
            rvq_truncation_level=64, encoded_truncation_level=self.n
        ).make()
        # The checkpoint also contains the input encoder. Mono is tiled by STFT.
        params = {
            "params": jax.tree.map(
                lambda x: x.astype(jnp.float32),
                {
                    k: v
                    for k, v in live.model._params["params"]["soundstream"].items()
                    if k in ("encoder", "quantizer")
                },
            )
        }

        def init(m):
            return m.waveform_to_codes_layer.get_initial_state(
                1, jax.ShapeDtypeStruct((), jnp.float32), training=False
            )

        def encode(m, x, state):
            return m.waveform_to_codes_layer.step(
                sl.Sequence(x, jnp.ones(x.shape, bool)), state, training=False
            )

        self.initial = module.apply(params, method=init)
        self.step = jax.jit(lambda x, s: module.apply(params, x, s, method=encode))

    def frame(self, samples, state):
        y, state = self.step(samples[None], state)
        codes = np.asarray(y.values).reshape(self.n)
        if not np.asarray(y.mask).item():
            return [-1] * self.n, state
        if codes.min() < 0 or codes.max() >= 1024:
            raise ValueError("Invalid guide token")
        return codes.tolist(), state


def initial_state(model, seed):
    import jax
    import jax.numpy as jnp

    state = model._jit_init_state(model._params, {})
    # Depthformer sampler state contains one batched PRNG key. Refuse unknown layouts.
    keys = []

    def reseed(x):
        if getattr(x, "shape", None) == (1, 2) and x.dtype == jnp.uint32:
            keys.append(x)
            return jax.random.PRNGKey(seed)[None]
        return x

    state = jax.tree.map(reseed, state)
    if len(keys) != 1:
        raise RuntimeError(f"Expected one sampler key, got {len(keys)}")
    return state


def training_replay(ctl, prompt, seed, steps):
    """Use the actual PPO environment, without a second audio renderer."""
    from dataclasses import replace

    from eeg_music.rl.envs.latent_steering_env import LatentSteeringEnv

    env = LatentSteeringEnv(
        config=replace(ctl.cfg, max_steps=steps), anchor_embeddings=ctl.anchors
    )
    env.reset(seed=seed, options={"prompt_emb": prompt})
    return env


def verify_step(env, ctl, att, med, zero, z, scales):
    """Fail on any train/live divergence before sending tokens to MRT3."""
    import torch

    obs = env.observe_replay(att, med)
    with torch.no_grad():
        mu, _ = ctl.actor(torch.from_numpy(obs).unsqueeze(0))
    action = mu.squeeze(0).numpy()
    if zero:
        action = np.zeros_like(action)
    _, _, _, _, info = env.step(action)
    for name, a, b in (
        ("action", action, ctl.last_action),
        ("target", info["target"], ctl.last_target),
        ("u", info["u"], ctl.u),
        ("z", info["z"], z),
        ("audio", info["audio_cfg"], scales["audio"]),
        ("musiccoca", info["musiccoca_cfg"], scales["musiccoca"]),
    ):
        np.testing.assert_allclose(a, b, atol=1e-6, rtol=0, err_msg=name)
    return info["z"]


def replay(live, encoder, group, branch, prompt, seed, prefix, hold):
    state = initial_state(live.model, seed)
    enc_state = encoder.initial if encoder else None
    ctl = (
        live.LatentSteeringController(live.anchor_embs)
        if group == "fallback"
        else live.controller
    )
    ctl.reset()
    p = live.embed_style(prompt)
    env = (
        training_replay(ctl, p, seed, prefix + 2 * hold)
        if group.startswith("train")
        else None
    )
    z = p
    anchors = live.anchor_embs
    role = live.ROLE_NAMES.index("bass+drums+other")
    traces = []
    chunks = []
    for i in range(prefix + 2 * hold):
        start = time.perf_counter()
        level = stimulus(branch, i, prefix, hold)
        att, med = 50 + 30 * level, 50 - 30 * level
        w = text_target_weights(anchors, p, att, med)
        scales = FIXED
        if group in ACTORS or group == "fallback":
            z, scales = ctl.step(
                prompt,
                att,
                med,
                zero_action=group in ("trainZero", "liveZero"),
            )
            if env is not None:
                z = verify_step(env, ctl, att, med, group == "trainZero", z, scales)
            w = ctl.last_target
            if group in ("Rfixed", "trainObs", "trainZero", "liveZero"):
                scales = FIXED
        elif group == "S":
            z = smooth_normalize_prompt(
                normalize_vec(p + w @ anchors), z, dt=0.2, tau=1.0
            )
        style = (
            np.asarray(live.model.tokenize_style(z))
            .reshape(-1)[: live.MUSICCOCA.rvq_truncation_level]
            .tolist()
        )
        codes = []
        frames = []
        for j in range(5):
            tokens = [-1] * live.INPUT_SPECTROSTREAM.rvq_truncation_level
            if group in ("B", "B0"):
                tokens, enc_state = encoder.frame(
                    guide(
                        5 * i + j,
                        level if group == "B" else 0,
                        stimulus(branch, i - 1, prefix, hold) if group == "B" else 0,
                    ),
                    enc_state,
                )
            codes.append(tokens)
            audio, state = live.model.generate(
                conditioning={
                    live.MUSICCOCA.key: style,
                    live.ROLE.key: [role],
                    live.INPUT_SPECTROSTREAM.key: tokens,
                },
                cfg_scales=scales,
                frames=1,
                state=state,
            )
            frames.append(np.asarray(audio.samples))
        pcm = np.concatenate(frames)
        if pcm.shape != (BLOCK, 2) or not np.isfinite(pcm).all():
            raise RuntimeError("Invalid PCM")
        chunks.append((np.clip(pcm, -1, 1) * 32767).astype("<i2"))
        traces.append(
            {
                "t": i * 0.2,
                "attention": att,
                "meditation": med,
                "target": w,
                "u": ctl.u.copy(),
                "delta_unclipped": ctl.cfg.step_eta
                * np.tanh(np.clip(ctl.last_action[: len(w)], -1, 1))
                if group in ACTORS
                else np.zeros_like(w),
                "action": ctl.last_action if group in ACTORS else np.zeros(len(w) + 2),
                "z": z,
                "style": style,
                "guide": codes,
                "cfg": list(scales.values()),
                "ms": 1000 * (time.perf_counter() - start),
            }
        )
    return np.concatenate(chunks), {
        k: np.asarray([r[k] for r in traces]) for k in traces[0]
    }


def metrics(pcm, tr, cfg):
    x = pcm.astype("f") / 32768
    result = {
        "block_p95_ms": float(np.percentile(tr["ms"][1:], 95)),
        "saturation": np.mean(abs(tr["u"]) >= 0.98, axis=0).tolist(),
        "clip_fraction": float(np.mean(abs(x) >= 0.9999)),
    }
    for label, offset in [("boundary", 0), ("internal", BLOCK // 2)]:
        rows = []
        for i in range(BLOCK + offset, len(x) - BLOCK + 1, BLOCK):
            seam, raw, valid = compute_seam_metrics(
                x[i - BLOCK : i], x[i : i + BLOCK], SR, cfg
            )
            if valid:
                rows.append((seam, raw["level"]))
        if rows:
            result[label] = {
                "mean": float(np.mean(rows, axis=0)[0]),
                "p95": float(np.percentile(rows, 95, axis=0)[0]),
                "level_p95_db": float(np.percentile(rows, 95, axis=0)[1]),
            }
    for j, col in enumerate((np.abs(tr["u"]) >= 0.98).T):
        switches = np.flatnonzero(np.diff(np.r_[False, col, False].astype(int)))
        result.setdefault("longest_saturation_s", []).append(
            float(0.2 * np.max(switches[1::2] - switches[::2], initial=0))
        )
    return result


def onsets(pcm):
    """Causal spectral flux, 20 ms hop, past-only adaptive threshold."""
    x = pcm.astype("f").mean(1).reshape(-1, 960) / 32768
    mag = np.log1p(abs(np.fft.rfft(x * np.hanning(960))))
    flux = np.maximum(np.diff(mag, axis=0, prepend=mag[:1]), 0).mean(1)
    hits = np.zeros(len(flux))
    last = -5
    for i in range(10, len(flux)):
        hist = flux[max(i - 50, 0) : i]
        if i - last >= 5 and flux[i] > max(0.01, np.median(hist) + 1.5 * np.std(hist)):
            hits[i] = 1
            last = i
    return hits


def compare(data, prefix, hold):
    ref, trace = data["neutral"]
    out = {}
    active = slice(prefix, prefix + hold)
    for name, (pcm, tr) in data.items():
        for key in ("style", "guide", "z", "cfg", "u"):
            if not np.array_equal(trace[key][:prefix], tr[key][:prefix]):
                raise RuntimeError(f"{name} diverged before fork: {key}")
        if not np.array_equal(pcm[: prefix * BLOCK], ref[: prefix * BLOCK]):
            raise RuntimeError("Non-identical audio prefix")
        hits = onsets(pcm)
        out[name] = {
            "pcm_identical": bool(np.array_equal(pcm, ref)),
            "z_distance": float(
                np.mean(1 - (trace["z"][active] * tr["z"][active]).sum(1))
            ),
            "style_change": float(
                np.mean(trace["style"][active] != tr["style"][active])
            ),
            "guide_change": float(
                np.mean(trace["guide"][active] != tr["guide"][active])
            ),
            "onset_hz": {
                str(sec): float(hits[prefix * 10 : prefix * 10 + sec * 50].sum() / sec)
                for sec in (2, 4, 8)
                if sec * 5 <= hold
            },
        }

    # Trailing 1 s windows every 200 ms. Null is a repeat with identical inputs.
    def rates(key):
        hits = onsets(data[key][0])
        return np.convolve(hits, np.ones(50), mode="full")[: len(hits)][9::10]

    baseline = rates("neutral")
    noise = float(np.percentile(abs(rates("repeat") - baseline), 95))
    out["noise_p95_hz"] = noise
    for name, sign in [("high", 1), ("low", -1)]:
        d = sign * (rates(name) - baseline)

        def consecutive(mask):
            hits = np.flatnonzero(mask[1:] & mask[:-1])
            return float((hits[0] + 2) * 0.2) if len(hits) else None

        delay = consecutive(d[active] > noise)
        out[name]["response_s"] = delay
        out[name]["recovery_s"] = (
            consecutive(abs(d[prefix + hold :]) <= noise) if delay else None
        )
        edge = abs(data[name][1]["u"][prefix + hold - 1 :]) >= 0.98
        out[name]["exit_edge_s"] = [
            float(np.argmax(~c) * 0.2) if (~c).any() else None for c in edge.T
        ]
    out["high_minus_low_hz"] = {
        k: v - out["low"]["onset_hz"][k] for k, v in out["high"]["onset_hz"].items()
    }
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--groups",
        nargs="+",
        choices=["F", "S", "B", "B0", "fallback", *ACTORS],
        default=["F", "S", "R", "B", "B0"],
    )
    parser.add_argument(
        "--prompts",
        nargs="+",
        default=[
            "warm ambient piano",
            "rhythmic electronic dance",
            "acoustic jazz trio",
        ],
    )
    parser.add_argument("--seeds", nargs="+", type=int, default=[0, 1, 2])
    parser.add_argument("--prefix", type=int, default=20)
    parser.add_argument("--hold", type=int, default=10)
    parser.add_argument(
        "--calibration",
        type=Path,
        default=Path("data/models/audio_reward_calibration.json"),
    )
    args = parser.parse_args()
    if (
        min(args.prefix, args.hold) < 1
        or len(set(args.groups)) != len(args.groups)
        or len(set(args.seeds)) != len(args.seeds)
        or any(not 0 <= s < 2**32 for s in args.seeds)
    ):
        parser.error("Require positive durations and unique uint32 seeds")
    from eeg_music.server import mrt_live as live

    live.initialize_model()
    if not live.MODEL_SIZE.startswith("mrt3") or (
        set(args.groups).intersection(ACTORS) and live.controller.actor is None
    ):
        raise RuntimeError("Require MRT3 and a loaded actor for R")
    cfg = AudioRewardConfig(
        seam_quantiles=SeamQuantiles(
            **json.loads(args.calibration.read_text())["seam_quantiles"]
        )
    )
    args.out.mkdir(parents=True, exist_ok=False)
    meta = {
        **vars(args),
        "model": live.MODEL_SIZE,
        "conditioning": CONDITIONING_VERSION,
        "calibration_data": json.loads(args.calibration.read_text()),
        "actor_sha256": hashlib.sha256(live.ACTOR_CKPT_PATH.read_bytes()).hexdigest()
        if live.controller.actor
        else None,
    }
    (args.out / "config.json").write_text(json.dumps(meta, default=str, indent=2))
    encoder = GuideEncoder(live) if set(args.groups) & {"B", "B0"} else None
    prefix, hold = args.prefix * 5, args.hold * 5
    summaries = []
    for idx, prompt in enumerate(args.prompts):
        seen = set()
        for seed in args.seeds:
            for group in args.groups:
                folder = args.out / f"p{idx}_s{seed}_{group}"
                folder.mkdir()
                data = {}
                report = {}
                for branch in BRANCHES:
                    pcm, tr = replay(
                        live, encoder, group, branch, prompt, seed, prefix, hold
                    )
                    data[branch] = (pcm, tr)
                    wavfile.write(folder / f"{branch}.wav", SR, pcm)
                    np.savez_compressed(folder / f"{branch}.npz", **tr)
                    report[branch] = metrics(pcm, tr, cfg)
                    print(folder, branch, flush=True)
                report["paired"] = compare(data, prefix, hold)
                if group == args.groups[0]:
                    digest = hashlib.sha256(data["neutral"][0]).hexdigest()
                    if digest in seen:
                        raise RuntimeError("Duplicate output across seeds")
                    seen.add(digest)
                (folder / "report.json").write_text(json.dumps(report, indent=2))
                pair = report["paired"]
                summaries.append(
                    {
                        "prompt": prompt,
                        "seed": seed,
                        "group": group,
                        "repeat_exact": pair["repeat"]["pcm_identical"],
                        "delta_onset_hz": pair["high_minus_low_hz"],
                        "response_s": [pair[b]["response_s"] for b in ("high", "low")],
                        "boundary_p95": [
                            report[b].get("boundary", {}).get("p95")
                            for b in ("high", "low")
                        ],
                        "level_p95_db": [
                            report[b].get("boundary", {}).get("level_p95_db")
                            for b in ("high", "low")
                        ],
                        "max_block_p95_ms": max(
                            report[b]["block_p95_ms"] for b in BRANCHES
                        ),
                    }
                )
                (args.out / "summary.json").write_text(json.dumps(summaries, indent=2))


if __name__ == "__main__":
    main()

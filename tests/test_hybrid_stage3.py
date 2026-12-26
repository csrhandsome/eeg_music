"""Offline unit tests for Stage 3A dual-path server, mixer, logger, and failover."""

from __future__ import annotations

import asyncio
import json
import socket
import tempfile
import time
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import aiohttp
import numpy as np
from aiohttp import web

from eeg_music.hybrid.engine import HybridInstrumentEngine, RemoteAccompanimentClient
from eeg_music.hybrid.mixer import DualPathMixer, DualPathMixerConfig
from eeg_music.hybrid.session_logger import EEG_BAND_KEYS, SessionLogger
from eeg_music.server.hybrid_live import (
    BLOCK_SAMPLES,
    SAMPLE_RATE,
    MRT3HybridBackend,
    create_hybrid_app,
)

FRAME_SAMPLES = 1920


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _sine_stereo(freq: float, n: int, amp: float = 0.2, offset: int = 0) -> np.ndarray:
    t = (offset + np.arange(n, dtype=np.float32)) / float(SAMPLE_RATE)
    w = (amp * np.sin(2.0 * np.pi * freq * t)).astype(np.float32)
    return np.repeat(w[:, None], 2, axis=1)


class _MockGuideEncoder:
    def __init__(self, n_rvq: int = 4) -> None:
        self.n = n_rvq
        self.initial = 0
        self.seen_shapes: list[tuple[int, ...]] = []

    def frame(self, samples: np.ndarray, state: int) -> tuple[list[int], int]:
        self.seen_shapes.append(samples.shape)
        assert samples.shape == (FRAME_SAMPLES,)
        return [int((state + 1) % 1024)] * self.n, state + 1


class _MockLive:
    def __init__(self, n_rvq: int = 4) -> None:
        self.INPUT_SPECTROSTREAM = SimpleNamespace(key="audio", rvq_truncation_level=n_rvq)
        self.MUSICCOCA = SimpleNamespace(key="style", rvq_truncation_level=6)
        self.ROLE = SimpleNamespace(key="role")
        self.ROLE_NAMES = ["bass+drums+other", "drums", "other", "bass+other"]
        self.generate_calls: list[int] = []
        self.seen_prompts: list[str] = []
        self.seen_roles: list[str] = []
        self.seen_cfgs: list[dict[str, float]] = []
        self.tokenizations = 0
        self.model = self._build_model()

    def embed_style(self, prompt: str) -> np.ndarray:
        self.seen_prompts.append(prompt)
        v = np.ones(6, dtype=np.float32)
        return v / np.linalg.norm(v)

    def _build_model(self) -> Any:
        outer = self

        class _Model:
            def tokenize_style(self, z: np.ndarray) -> np.ndarray:
                outer.tokenizations += 1
                return np.rint(100.0 * z).astype(np.int32)

            def generate(
                self,
                conditioning: dict[str, Any],
                cfg_scales: dict[str, float],
                frames: int,
                state: int,
            ) -> tuple[Any, int]:
                outer.generate_calls.append(frames)
                role_idx = int(conditioning[outer.ROLE.key][0])
                outer.seen_roles.append(outer.ROLE_NAMES[role_idx])
                outer.seen_cfgs.append(dict(cfg_scales))
                n = frames * FRAME_SAMPLES
                pcm = _sine_stereo(220.0, n, amp=0.15, offset=state * FRAME_SAMPLES)
                return SimpleNamespace(samples=pcm), state + frames

        return _Model()


class _FakeServerBackend:
    def __init__(self, fail: bool = False) -> None:
        self.resets = 0
        self.fail = fail
        self.step_frames_seen: list[int] = []

    def reset(self) -> None:
        self.resets += 1

    def process_chunk(
        self,
        header: dict[str, Any],
        lead_audio: np.ndarray,
        step_frames: int,
    ) -> tuple[np.ndarray, dict[str, Any]]:
        if self.fail:
            raise RuntimeError("boom")
        self.step_frames_seen.append(step_frames)
        t0 = time.time()
        time.sleep(0.001)
        idx = int(header.get("chunk_index", 0))
        pcm = _sine_stereo(261.63, BLOCK_SAMPLES, amp=0.18, offset=idx * BLOCK_SAMPLES)
        t1 = time.time()
        return pcm, {
            "t_generate_start": t0,
            "t_generate_end": t1,
            "generate_ms": 1000.0 * (t1 - t0),
            "step_frames": step_frames,
        }


class DualPathMixerTests(unittest.TestCase):
    def test_ducking_depth_and_click_free_underrun_fade(self) -> None:
        mixer = DualPathMixer(
            DualPathMixerConfig(
                sample_rate=SAMPLE_RATE,
                lead_gain=1.0,
                ai_gain=0.65,
                duck_db=2.5,
                duck_attack_ms=30.0,
                duck_release_ms=250.0,
                ai_fade_ms=50.0,
            )
        )
        ai = _sine_stereo(261.63, BLOCK_SAMPLES, amp=0.25)
        silent_lead = np.zeros((BLOCK_SAMPLES, 2), dtype=np.float32)
        active_lead = _sine_stereo(392.0, BLOCK_SAMPLES, amp=0.20)

        # Warm up AI with silent lead -> no ducking (~0 dB)
        _, ai_open, st_open = mixer.mix_block(silent_lead, ai)
        self.assertAlmostEqual(st_open["duck_gain_db"], 0.0, delta=0.05)

        # Active lead settles ducking to ~ -2.5 dB
        for _ in range(3):
            _, ai_duck, st_duck = mixer.mix_block(active_lead, ai)
        self.assertAlmostEqual(st_duck["duck_gain_db"], -2.5, delta=0.15)
        rms_open = float(np.sqrt(np.mean(ai_open[4800:] ** 2)))
        rms_duck = float(np.sqrt(np.mean(ai_duck[4800:] ** 2)))
        measured_db = 20.0 * np.log10(rms_duck / rms_open)
        self.assertAlmostEqual(measured_db, -2.5, delta=0.3)

        # Trigger underrun (ai_block=None): local lead uninterrupted, AI fades smoothly to 0
        mix_drop, ai_drop, st_drop = mixer.mix_block(active_lead, None)
        self.assertTrue(st_drop["underrun"])
        self.assertEqual(st_drop["ai_fade_gain"], 0.0)
        # End of underrun block is strictly 0 on AI channel, lead remains intact in mix
        self.assertLess(float(np.max(np.abs(ai_drop[-256:]))), 1e-6)
        np.testing.assert_allclose(mix_drop[-256:], active_lead[-256:], atol=1e-5)

        # Seam step across underrun entry and resume must be smooth (no huge click)
        entry_step = float(np.max(np.abs(ai_drop[0] - ai_duck[-1])))
        self.assertLess(entry_step, 0.02)

        _, ai_resume, st_resume = mixer.mix_block(active_lead, ai)
        self.assertFalse(st_resume["underrun"])
        self.assertEqual(st_resume["ai_fade_gain"], 1.0)
        resume_step = float(np.max(np.abs(ai_resume[0] - ai_drop[-1])))
        self.assertLess(resume_step, 0.02)


class SessionLoggerTests(unittest.TestCase):
    def test_stem_alignment_and_jsonl_schema(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp) / "session"
            with SessionLogger(sdir, sample_rate=SAMPLE_RATE) as log:
                lead = _sine_stereo(261.63, BLOCK_SAMPLES)
                ai = _sine_stereo(329.63, BLOCK_SAMPLES)
                mix = 0.5 * (lead + ai)
                log.log_audio_block(lead, ai, mix)
                log.log_eeg(
                    bands={k: 123.0 for k in EEG_BAND_KEYS},
                    attention=60.0,
                    meditation=55.0,
                    poor_signal=0,
                    t_capture=1.0,
                )
                log.log_height(33.0, True, 3, t_capture=1.0)
                log.log_note(
                    {"kind": "note_on", "note": "G4", "midi": 67, "freq_hz": 392.0, "zone_index": 3, "distance_cm": 33.0, "timestamp_s": 1.0},
                    t_capture=1.0,
                    t_play=1.02,
                )
                log.log_ai_chunk(
                    chunk_index=0,
                    connected=True,
                    underrun=False,
                    t_capture=1.0,
                    t_generate_start=1.01,
                    t_generate_end=1.05,
                    t_play=1.06,
                    ai_rms=0.1,
                    lead_rms=0.12,
                    duck_gain_db=-2.5,
                )
                log.log_policy(
                    action_id=1,
                    action_params={"ai_gain": 0.65},
                    action_prob=0.7,
                    all_probs=[0.3, 0.7],
                    obs_summary={"zone": 3},
                    t_decision=1.01,
                    t_play=1.06,
                )
                log.log_rating(0.0, 0.2, 4.5, 5.0, 4.0, "great")
                manifest = log.finalize()

            self.assertTrue(manifest["stems_aligned"])
            self.assertEqual(manifest["stem_samples"]["user_lead"], BLOCK_SAMPLES)
            for name in ("user_lead", "ai_backing", "mix"):
                with wave.open(str(sdir / f"{name}.wav"), "rb") as wf:
                    self.assertEqual(wf.getnframes(), BLOCK_SAMPLES)
                    self.assertEqual(wf.getnchannels(), 2)
                    self.assertEqual(wf.getframerate(), SAMPLE_RATE)

            events = [json.loads(line) for line in (sdir / "events.jsonl").read_text().splitlines()]
            types = {e["type"] for e in events}
            self.assertEqual(types, {"eeg", "height", "note", "ai_chunk", "policy", "rating"})
            ai_ev = next(e for e in events if e["type"] == "ai_chunk")
            self.assertLess(ai_ev["t_capture"], ai_ev["t_generate_start"])
            self.assertLess(ai_ev["t_generate_start"], ai_ev["t_generate_end"])
            self.assertLess(ai_ev["t_generate_end"], ai_ev["t_play"])
            eeg_ev = next(e for e in events if e["type"] == "eeg")
            self.assertIn("poorSignal", eeg_ev)
            self.assertEqual(set(eeg_ev["bands"].keys()), set(EEG_BAND_KEYS))


class HybridServerAndFailoverTests(unittest.TestCase):
    def test_static_conditioning_cache_keeps_stream_inputs_dynamic(self) -> None:
        live = _MockLive()
        live.model.temperature = 1.3
        live.model.top_k = 40
        live.model._params = {}
        calls = []
        seen = []

        def build(tokens, scales):
            calls.append((tokens, scales))
            return tokens, scales

        def block(params, state, enc, mono, tokens, scales, latest):
            seen.append((state, enc, float(mono[0]), bool(latest)))
            return state + 1, enc + 1, np.zeros((BLOCK_SAMPLES, 2), np.int16), [0]

        live.model._build_conditioning = build
        backend = MRT3HybridBackend(live, _MockGuideEncoder(), lambda model, seed: 0)
        backend._block = block
        lead = np.zeros(BLOCK_SAMPLES, np.float32)
        backend.process_chunk({}, lead, 5)
        backend.process_chunk({}, lead + 1, 1)
        self.assertEqual(seen, [(0, 0, 0., True), (1, 1, 1., False)])
        self.assertEqual(len(calls), 1)
        backend.process_chunk({"role": "drums"}, lead, 5)
        backend.process_chunk({"role": "drums", "audio_cfg": 0.5}, lead, 5)
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[1][0]["role"], [1])
        self.assertEqual(calls[2][1]["audio"], 0.5)

    def test_backend_step_frames_1_and_5(self) -> None:
        live = _MockLive(n_rvq=4)
        enc = _MockGuideEncoder(n_rvq=4)
        backend = MRT3HybridBackend(
            live=live,
            encoder=enc,
            init_state_fn=lambda model, seed: 0,
        )
        backend.reset()
        lead = _sine_stereo(261.63, BLOCK_SAMPLES)

        pcm5, meta5 = backend.process_chunk({"prompt": "test"}, lead, step_frames=5)
        self.assertEqual(pcm5.shape, (BLOCK_SAMPLES, 2))
        self.assertEqual(meta5["step_frames"], 5)
        self.assertEqual(live.generate_calls, [5])

        live.generate_calls.clear()
        pcm1, meta1 = backend.process_chunk({"prompt": "test"}, lead, step_frames=1)
        self.assertEqual(pcm1.shape, (BLOCK_SAMPLES, 2))
        self.assertEqual(meta1["step_frames"], 1)
        self.assertEqual(live.generate_calls, [1, 1, 1, 1, 1])
        self.assertEqual(live.tokenizations, 1)
        backend.process_chunk({"prompt": "different"}, lead, step_frames=5)
        self.assertEqual(live.tokenizations, 2)

    def test_backend_eeg_modulation_and_poor_signal_gating(self) -> None:
        live = _MockLive(n_rvq=4)
        enc = _MockGuideEncoder(n_rvq=4)
        backend = MRT3HybridBackend(
            live=live,
            encoder=enc,
            init_state_fn=lambda model, seed: 0,
        )
        backend.reset()
        lead = _sine_stereo(261.63, BLOCK_SAMPLES)

        _, meta_calm = backend.process_chunk({"eeg_preset": "calm"}, lead, step_frames=5)
        _, meta_focus = backend.process_chunk({"eeg_preset": "focus"}, lead, step_frames=5)
        _, meta_poor = backend.process_chunk({"eeg_preset": "poor_signal"}, lead, step_frames=5)

        self.assertEqual(meta_calm["eeg_modulation"]["regime"], "calm")
        self.assertEqual(meta_focus["eeg_modulation"]["regime"], "focus")
        self.assertEqual(meta_poor["eeg_modulation"]["regime"], "poor_signal_fallback")
        self.assertFalse(meta_poor["eeg_modulation"]["eeg_valid"])
        self.assertEqual(live.seen_roles, ["other", "bass+drums+other", "bass+other"])
        self.assertNotEqual(live.seen_prompts[0], live.seen_prompts[1])

    def test_ws_protocol_busy_error_and_zero_feedback(self) -> None:
        async def _run() -> None:
            port = _free_port()
            backend = _FakeServerBackend()
            app = create_hybrid_app(backend=backend, default_step_frames=5)
            runner = web.AppRunner(app)
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", port)
            await site.start()
            base = f"http://127.0.0.1:{port}"
            ws_url = f"ws://127.0.0.1:{port}/hybrid_mrt"

            try:
                async with aiohttp.ClientSession() as sess:
                    # /health check
                    async with sess.get(f"{base}/health") as resp:
                        self.assertEqual(resp.status, 200)
                        h = await resp.json()
                        self.assertEqual(h["default_step_frames"], 5)

                    # Valid chunk + busy rejection for second concurrent client
                    async with sess.ws_connect(ws_url) as ws1:
                        async with sess.ws_connect(ws_url) as ws2:
                            msg = await ws2.receive()
                            self.assertEqual(msg.type, aiohttp.WSMsgType.CLOSE)
                            self.assertEqual(ws2.close_code, 1013)

                        hdr = {
                            "chunk_index": 0,
                            "t_capture": time.time(),
                            "source": "user_lead",
                            "prompt": "ambient",
                            "role": "bass+drums+other",
                            "musiccoca_cfg": 3.0,
                            "audio_cfg": 1.5,
                            "role_cfg": 1.0,
                            "lead_channels": 1,
                            "lead_samples": BLOCK_SAMPLES,
                            "step_frames": 5,
                        }
                        # Pipeline three complete requests before reading any replies.
                        for i in range(3):
                            await ws1.send_json({**hdr, "chunk_index": i})
                            await ws1.send_bytes(bytes(BLOCK_SAMPLES * 2))
                        for i in range(3):
                            meta = await ws1.receive_json()
                            pcm = await ws1.receive_bytes()
                            self.assertEqual(meta["chunk_index"], i)
                            self.assertEqual(meta["step_frames"], 5)
                            self.assertEqual(len(pcm), BLOCK_SAMPLES * 2 * 2)

                        # Zero-feedback violation rejected with 1008
                        bad_hdr = {**hdr, "source": "mix"}
                        await ws1.send_str(json.dumps(bad_hdr))
                        close_msg = await ws1.receive()
                        self.assertEqual(close_msg.type, aiohttp.WSMsgType.CLOSE)
                        self.assertEqual(ws1.close_code, 1008)
            finally:
                await runner.cleanup()

        asyncio.run(_run())

    def test_ws_disconnect_and_reconnect_failover(self) -> None:
        async def _run() -> None:
            port = _free_port()
            ws_url = f"ws://127.0.0.1:{port}/hybrid_mrt"
            backend = _FakeServerBackend()
            holder: dict[str, web.AppRunner | None] = {"r": None}

            async def start() -> None:
                app = create_hybrid_app(backend=backend, default_step_frames=5)
                r = web.AppRunner(app)
                await r.setup()
                await web.TCPSite(r, "127.0.0.1", port).start()
                holder["r"] = r

            async def stop() -> None:
                if holder["r"] is not None:
                    await holder["r"].cleanup()
                    holder["r"] = None

            client = RemoteAccompanimentClient(
                ws_url, request_timeout_s=0.3, reconnect_delay_s=0.05
            )
            with tempfile.TemporaryDirectory() as tmp:
                logger = SessionLogger(Path(tmp) / "sess")
                engine = HybridInstrumentEngine(ai_client=client, logger=logger)
                await start()
                try:
                    # 2 connected, 3 disconnected, 2 reconnected
                    distances = [33.0] * 7

                    async def hook(i: int) -> None:
                        if i == 2:
                            await stop()
                        elif i == 5:
                            await start()
                            await asyncio.sleep(0.06)

                    out = await engine.run_trajectory_async(distances, on_chunk_hook=hook)
                finally:
                    await client.close()
                    await stop()
                manifest = logger.finalize()

            self.assertTrue(manifest["stems_aligned"])
            self.assertEqual(manifest["stem_samples"]["user_lead"], 7 * BLOCK_SAMPLES)
            # Zero dropped local lead samples across all 7 chunks
            for row in out:
                self.assertEqual(row["lead_block"].shape, (BLOCK_SAMPLES, 2))
                self.assertGreater(row["mixer_status"]["lead_rms"], 0.01)
            # Connected before disconnect, underrun while down, recovered after restart
            self.assertFalse(out[0]["mixer_status"]["underrun"])
            self.assertTrue(out[2]["mixer_status"]["underrun"])
            self.assertTrue(out[3]["mixer_status"]["underrun"])
            self.assertFalse(out[6]["mixer_status"]["underrun"])
            self.assertGreaterEqual(client.reconnect_count, 2)

            # Client refuses non-clean source
            with self.assertRaises(ValueError):
                await client.request_chunk(
                    np.zeros((BLOCK_SAMPLES, 2), dtype=np.float32),
                    0,
                    time.time(),
                    source="mix",
                )

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()

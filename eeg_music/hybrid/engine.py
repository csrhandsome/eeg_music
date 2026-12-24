"""Dual-path hybrid air instrument engine with fault-tolerant WS client."""

from __future__ import annotations

import asyncio
import json
import time
from collections import deque
from typing import Any, Callable

import aiohttp
import numpy as np

from .height_controller import HeightZoneController, NoteEvent
from .lead_sampler import LocalLeadSampler
from .mixer import DualPathMixer, DualPathMixerConfig
from .policy import PolicyDecision, PolicyObservation, apply_policy_to_mixer
from .session_logger import SessionLogger

DEFAULT_SAMPLE_RATE = 48000
DEFAULT_BLOCK_SAMPLES = 9600  # 200 ms @ 48 kHz


class RemoteAccompanimentClient:
    """Async aiohttp WS client for ``/hybrid_mrt`` with auto-reconnect and zero feedback."""

    def __init__(
        self,
        url: str,
        *,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
        block_samples: int = DEFAULT_BLOCK_SAMPLES,
        request_timeout_s: float = 0.8,
        reconnect_delay_s: float = 0.2,
        max_jitter_chunks: int = 3,
        step_frames: int = 5,
    ) -> None:
        self.url = url
        self.sample_rate = int(sample_rate)
        self.block_samples = int(block_samples)
        self.request_timeout_s = float(request_timeout_s)
        self.reconnect_delay_s = float(reconnect_delay_s)
        self.step_frames = int(step_frames)

        self._session: aiohttp.ClientSession | None = None
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._last_connect_attempt: float = 0.0
        self._jitter_buffer: deque[tuple[np.ndarray, dict[str, Any]]] = deque(
            maxlen=max_jitter_chunks
        )
        self.connected: bool = False
        self.reconnect_count: int = 0

    async def _ensure_connected(self) -> bool:
        if self._ws is not None and not self._ws.closed:
            self.connected = True
            return True
        now = time.monotonic()
        if self._last_connect_attempt > 0.0 and (now - self._last_connect_attempt) < self.reconnect_delay_s:
            self.connected = False
            return False
        self._last_connect_attempt = now
        try:
            if self._session is None or self._session.closed:
                self._session = aiohttp.ClientSession()
            ws = await asyncio.wait_for(
                self._session.ws_connect(self.url, max_msg_size=1024 * 1024),
                timeout=self.request_timeout_s,
            )
            had_before = self.reconnect_count > 0 or self._ws is not None
            self._ws = ws
            self.connected = True
            if had_before:
                self.reconnect_count += 1
            else:
                self.reconnect_count = 1
            return True
        except Exception:
            self._ws = None
            self.connected = False
            return False

    async def disconnect(self) -> None:
        if self._ws is not None and not self._ws.closed:
            try:
                await self._ws.close()
            except Exception:
                pass
        self._ws = None
        self.connected = False

    async def close(self) -> None:
        await self.disconnect()
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None

    async def request_chunk(
        self,
        clean_lead_block: np.ndarray,
        chunk_index: int,
        t_capture: float,
        *,
        prompt: str = "warm ambient piano and soft strings",
        role: str = "bass+drums+other",
        musiccoca_cfg: float = 3.0,
        audio_cfg: float = 1.5,
        role_cfg: float = 1.0,
        source: str = "user_lead",
    ) -> tuple[np.ndarray | None, dict[str, Any]]:
        """Send ONLY clean user lead PCM and receive AI-only PCM (or None on failover)."""
        if source not in ("user_lead", "clean_lead"):
            raise ValueError(
                f"Zero-feedback violation: RemoteAccompanimentClient refuses source={source!r}"
            )

        arr = np.asarray(clean_lead_block, dtype=np.float32)
        if arr.ndim == 2:
            mono = arr.mean(axis=1)
        elif arr.ndim == 1:
            mono = arr
        else:
            raise ValueError(f"Unexpected lead block shape: {arr.shape}")
        if mono.shape[0] != self.block_samples:
            raise ValueError(
                f"Expected {self.block_samples} lead samples, got {mono.shape[0]}"
            )

        if not await self._ensure_connected():
            return None, {
                "chunk_index": chunk_index,
                "connected": False,
                "underrun": True,
                "t_capture": t_capture,
                "t_generate_start": None,
                "t_generate_end": None,
                "error": "disconnected",
            }

        assert self._ws is not None
        header = {
            "chunk_index": int(chunk_index),
            "t_capture": float(t_capture),
            "source": "user_lead",
            "prompt": prompt,
            "role": role,
            "musiccoca_cfg": float(musiccoca_cfg),
            "audio_cfg": float(audio_cfg),
            "role_cfg": float(role_cfg),
            "lead_channels": 1,
            "lead_samples": self.block_samples,
            "step_frames": self.step_frames,
        }
        pcm_bytes = (np.clip(mono, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()

        try:
            await asyncio.wait_for(
                self._ws.send_str(json.dumps(header)), timeout=self.request_timeout_s
            )
            await asyncio.wait_for(
                self._ws.send_bytes(pcm_bytes), timeout=self.request_timeout_s
            )
            meta_msg = await asyncio.wait_for(
                self._ws.receive(), timeout=self.request_timeout_s
            )
            if meta_msg.type != aiohttp.WSMsgType.TEXT:
                raise ConnectionError(f"Unexpected meta frame type: {meta_msg.type}")
            meta = meta_msg.json()

            data_msg = await asyncio.wait_for(
                self._ws.receive(), timeout=self.request_timeout_s
            )
            if data_msg.type != aiohttp.WSMsgType.BINARY:
                raise ConnectionError(f"Unexpected PCM frame type: {data_msg.type}")
            ai_pcm = (
                np.frombuffer(data_msg.data, dtype="<i2")
                .astype(np.float32)
                .reshape(self.block_samples, 2)
                / 32768.0
            )
            if not np.all(np.isfinite(ai_pcm)):
                raise ValueError("Non-finite AI PCM received")

            meta["connected"] = True
            meta["underrun"] = False
            self._jitter_buffer.append((ai_pcm, meta))
            out_pcm, out_meta = self._jitter_buffer.popleft()
            return out_pcm, out_meta
        except Exception as exc:
            await self.disconnect()
            return None, {
                "chunk_index": chunk_index,
                "connected": False,
                "underrun": True,
                "t_capture": t_capture,
                "t_generate_start": None,
                "t_generate_end": None,
                "error": str(exc),
            }


class HybridInstrumentEngine:
    """Wires local lead synthesis, height control, ducking mixer, logger, and AI client."""

    def __init__(
        self,
        controller: HeightZoneController | None = None,
        sampler: LocalLeadSampler | None = None,
        mixer: DualPathMixer | None = None,
        logger: SessionLogger | None = None,
        ai_client: RemoteAccompanimentClient | None = None,
        policy: Any | None = None,
        policy_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        block_samples: int = DEFAULT_BLOCK_SAMPLES,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
    ) -> None:
        self.controller = controller if controller is not None else HeightZoneController()
        self.sampler = (
            sampler
            if sampler is not None
            else LocalLeadSampler(instrument="violin", sample_rate=sample_rate)
        )
        self.mixer = (
            mixer
            if mixer is not None
            else DualPathMixer(DualPathMixerConfig(sample_rate=sample_rate))
        )
        self.logger = logger
        self.ai_client = ai_client
        self.policy = policy
        self.policy_fn = policy_fn
        self.block_samples = int(block_samples)
        self.sample_rate = int(sample_rate)
        self.chunk_index: int = 0
        self.total_lead_samples: int = 0
        self.last_policy_obs: PolicyObservation | None = None
        self.last_policy_decision: PolicyDecision | None = None
        self._hover_s: float = 0.0
        self._last_zone: int | None = None
        self._prev_att: float = 50.0
        self._prev_med: float = 50.0
        self._last_ai_rms: float = 0.0
        self._last_lead_rms: float = 0.0
        self._recent_switches: deque[int] = deque(maxlen=10)

    def render_local_lead_step(
        self,
        distance_cm: float | None,
        timestamp_s: float,
    ) -> tuple[np.ndarray, NoteEvent]:
        ev = self.controller.update(distance_cm, timestamp_s)
        if ev.kind in ("note_on", "note_change") and ev.midi is not None:
            self.sampler.note_on(ev.midi)
        elif ev.kind == "note_off":
            self.sampler.note_off()
        lead_block = self.sampler.render_block(self.block_samples)
        self.total_lead_samples += lead_block.shape[0]
        return lead_block, ev

    def step_block(
        self,
        distance_cm: float | None,
        timestamp_s: float,
        *,
        t_capture: float | None = None,
        eeg_sample: dict[str, Any] | None = None,
        ai_block: np.ndarray | None = None,
        ai_meta: dict[str, Any] | None = None,
        pre_rendered_lead: np.ndarray | None = None,
        pre_event: NoteEvent | None = None,
    ) -> dict[str, Any]:
        tc = float(t_capture if t_capture is not None else time.time())
        if pre_rendered_lead is not None and pre_event is not None:
            lead_block, ev = pre_rendered_lead, pre_event
        else:
            lead_block, ev = self.render_local_lead_step(distance_cm, timestamp_s)

        # Optional online policy (never modifies height->pitch mapping!)
        policy_decision: dict[str, Any] | None = None
        typed_decision: PolicyDecision | None = None
        t_decision: float | None = None
        if self.policy is not None:
            t_decision = time.time()
            dt = self.block_samples / float(self.sample_rate)
            cur_zone = self.controller.active_zone
            switched = 1 if (ev.kind == "note_change") else 0
            self._recent_switches.append(switched)
            if cur_zone is not None and cur_zone == self._last_zone:
                self._hover_s += dt
            else:
                self._hover_s = 0.0
            self._last_zone = cur_zone

            att = float(eeg_sample.get("attention", 50.0)) if eeg_sample else 50.0
            med = float(eeg_sample.get("meditation", 50.0)) if eeg_sample else 50.0
            bands = (eeg_sample or {}).get("bands", {})
            alpha = float(bands.get("lowAlpha", 0.0)) + float(bands.get("highAlpha", 0.0))
            beta = float(bands.get("lowBeta", 0.0)) + float(bands.get("highBeta", 0.0))
            theta = float(bands.get("theta", 0.0))
            poor_sig = float((eeg_sample or {}).get("poorSignal", 200.0 if eeg_sample is None else 0.0))

            lead_rms_est = float(np.sqrt(np.mean(lead_block.astype(np.float64) ** 2)))
            ai_rms_est = self._last_ai_rms
            obs_obj = PolicyObservation(
                pitch_stability=1.0 - min(1.0, sum(self._recent_switches) / 5.0),
                switch_rate=sum(self._recent_switches) / max(dt * len(self._recent_switches), 1e-6),
                hover_duration_s=self._hover_s,
                active_ratio=1.0 if cur_zone is not None else 0.0,
                lead_rms=lead_rms_est,
                ai_rms=ai_rms_est,
                lead_to_ai_ratio=lead_rms_est / max(ai_rms_est, 1e-4),
                recent_chroma_compat=float((ai_meta or {}).get("chroma_compat", 0.5)),
                attention=att,
                meditation=med,
                alpha_beta_ratio=(alpha + 1.0) / (beta + 1.0),
                theta_beta_ratio=(theta + 1.0) / (beta + 1.0),
                delta_attention=att - self._prev_att,
                delta_meditation=med - self._prev_med,
                poor_signal=poor_sig,
            )
            self._prev_att = att
            self._prev_med = med
            typed_decision = self.policy.select_action(obs_obj)
            apply_policy_to_mixer(self.mixer, typed_decision.action)
            self.last_policy_obs = obs_obj
            self.last_policy_decision = typed_decision
            policy_decision = {
                "action_id": typed_decision.action_id,
                "action_params": typed_decision.action.to_params(),
                "action_prob": typed_decision.prob,
                "all_probs": typed_decision.all_probs,
                "obs_summary": obs_obj.to_summary_dict(),
                "eeg_valid": typed_decision.eeg_valid,
                "policy_name": typed_decision.policy_name,
            }
        elif self.policy_fn is not None:
            t_decision = time.time()
            obs = {
                "chunk_index": self.chunk_index,
                "zone_index": self.controller.active_zone,
                "active_note": self.controller.active_note,
                "distance_cm": distance_cm,
                "has_eeg": eeg_sample is not None,
            }
            policy_decision = self.policy_fn(obs)

        mix_block, ai_effective, status = self.mixer.mix_block(lead_block, ai_block)
        self._last_ai_rms = status["ai_rms_effective"]
        self._last_lead_rms = status["lead_rms"]
        t_play = time.time()
        # Guarantee strictly monotonic separation if clock granularity ties in fast offline runs
        if t_play <= tc:
            t_play = tc + 1e-4

        if self.logger is not None:
            self.logger.log_audio_block(lead_block, ai_effective, mix_block)
            self.logger.log_height(
                raw_distance_cm=distance_cm,
                valid=(distance_cm is not None and np.isfinite(distance_cm) and distance_cm >= 0.0),
                zone_index=self.controller.active_zone,
                t_capture=tc,
            )
            if eeg_sample is not None:
                self.logger.log_eeg(
                    bands=eeg_sample.get("bands", {}),
                    attention=float(eeg_sample.get("attention", 0.0)),
                    meditation=float(eeg_sample.get("meditation", 0.0)),
                    poor_signal=int(eeg_sample.get("poorSignal", 0)),
                    t_capture=float(eeg_sample.get("t_capture", tc)),
                )
            if ev.kind != "none":
                self.logger.log_note(ev, t_capture=tc, t_play=t_play)

            meta = ai_meta or {}
            self.logger.log_ai_chunk(
                chunk_index=self.chunk_index,
                connected=bool(meta.get("connected", ai_block is not None)),
                underrun=bool(status["underrun"]),
                t_capture=float(meta.get("t_capture", tc)),
                t_generate_start=meta.get("t_generate_start"),
                t_generate_end=meta.get("t_generate_end"),
                t_play=t_play,
                ai_rms=status["ai_rms_effective"],
                lead_rms=status["lead_rms"],
                duck_gain_db=status["duck_gain_db"],
            )
            if policy_decision is not None and t_decision is not None:
                extra_pol = {}
                if "eeg_valid" in policy_decision:
                    extra_pol["eeg_valid"] = policy_decision["eeg_valid"]
                if "policy_name" in policy_decision:
                    extra_pol["policy_name"] = policy_decision["policy_name"]
                self.logger.log_policy(
                    action_id=policy_decision.get("action_id", 0),
                    action_params=policy_decision.get("action_params", {}),
                    action_prob=float(policy_decision.get("action_prob", 1.0)),
                    all_probs=policy_decision.get("all_probs", []),
                    obs_summary=policy_decision.get("obs_summary", {}),
                    t_decision=t_decision,
                    t_play=t_play,
                    **extra_pol,
                )

        idx = self.chunk_index
        self.chunk_index += 1
        return {
            "chunk_index": idx,
            "lead_block": lead_block,
            "ai_effective": ai_effective,
            "mix_block": mix_block,
            "note_event": ev,
            "mixer_status": status,
            "policy_decision": typed_decision,
            "t_capture": tc,
            "t_play": t_play,
        }

    async def run_trajectory_async(
        self,
        distances_cm: list[float | None],
        *,
        eeg_samples: list[dict[str, Any] | None] | None = None,
        prompt: str = "warm ambient piano and soft strings",
        role: str = "bass+drums+other",
        audio_cfg: float = 1.5,
        musiccoca_cfg: float = 3.0,
        role_cfg: float = 1.0,
        on_chunk_hook: Callable[[int], Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Execute trajectory asynchronously; local lead never stalls on WS failures."""
        dt = self.block_samples / float(self.sample_rate)
        results: list[dict[str, Any]] = []
        for i, dist in enumerate(distances_cm):
            if on_chunk_hook is not None:
                hook_res = on_chunk_hook(i)
                if asyncio.iscoroutine(hook_res):
                    await hook_res

            t_sim = i * dt
            t_cap = time.time()
            # Always render local lead FIRST with 0 ms dependency on AI WS!
            lead_block, ev = self.render_local_lead_step(dist, t_sim)

            ai_block: np.ndarray | None = None
            ai_meta: dict[str, Any] | None = None
            if self.ai_client is not None:
                ai_block, ai_meta = await self.ai_client.request_chunk(
                    lead_block,
                    chunk_index=i,
                    t_capture=t_cap,
                    prompt=prompt,
                    role=role,
                    musiccoca_cfg=musiccoca_cfg,
                    audio_cfg=audio_cfg,
                    role_cfg=role_cfg,
                    source="user_lead",
                )

            eeg = eeg_samples[i] if eeg_samples is not None else None
            out = self.step_block(
                dist,
                t_sim,
                t_capture=t_cap,
                eeg_sample=eeg,
                ai_block=ai_block,
                ai_meta=ai_meta,
                pre_rendered_lead=lead_block,
                pre_event=ev,
            )
            results.append(out)
        return results

    def run_live_sounddevice(
        self,
        get_distance_cm: Callable[[], float | None],
        device: int | str | None = None,
    ) -> Any:
        """Optional lazy sounddevice output stream wrapper (never needed offline)."""
        import sounddevice as sd

        t0 = time.monotonic()

        def _callback(outdata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
            dist = get_distance_cm()
            lead_block, ev = self.render_local_lead_step(dist, time.monotonic() - t0)
            res = self.step_block(
                dist,
                time.monotonic() - t0,
                ai_block=None,
                pre_rendered_lead=lead_block,
                pre_event=ev,
            )
            outdata[:] = res["mix_block"][:frames]

        stream = sd.OutputStream(
            samplerate=self.sample_rate,
            channels=2,
            dtype="float32",
            blocksize=self.block_samples,
            device=device,
            callback=_callback,
        )
        stream.start()
        return stream

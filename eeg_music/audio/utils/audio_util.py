from typing import Any, cast
import os
import subprocess
import tempfile
import wave

import numpy as np
import pyo

DEFAULT_SAMPLE_RATE = 44100
DEFAULT_CHANNELS = 2
DEFAULT_BUFFER_SIZE = 256

_PYO_SERVER = None


def ensure_server() -> Any:
    global _PYO_SERVER
    if _PYO_SERVER is None:
        _PYO_SERVER = pyo.Server(
            sr=DEFAULT_SAMPLE_RATE,
            nchnls=DEFAULT_CHANNELS,
            buffersize=DEFAULT_BUFFER_SIZE,
            duplex=0,
            audio="portaudio",
        )
        # Hardcode to PortAudio's default output device (matches system default).
        print(f"pyo的default输出设备ID:", {pyo.pa_get_default_output()})
        # 使用系统默认输出设备
        _PYO_SERVER.setOutputDevice(int(pyo.pa_get_default_output()))
        _PYO_SERVER.boot()
        _PYO_SERVER.start()
    else:
        if not _PYO_SERVER.getIsBooted():
            _PYO_SERVER.boot()
        if not _PYO_SERVER.getIsStarted():
            _PYO_SERVER.start()
    return _PYO_SERVER


def make_fader(duration: float) -> Any:
    duration = max(duration, 0.01)
    fade = min(0.05, max(0.005, duration * 0.1))
    return cast(Any, pyo.Fader(fadein=fade, fadeout=fade, dur=duration)).play()


def clamp(value, min_value, max_value):
    try:
        return min(max(float(value), min_value), max_value)
    except (TypeError, ValueError):
        return min_value


def resolve_cutoff(cutoff):
    if cutoff is None:
        return None
    try:
        cutoff_val = float(cutoff)
    except (TypeError, ValueError):
        return None
    # 归一化输入映射到 200-8000 Hz
    if 0.0 <= cutoff_val <= 1.0:
        return 200.0 + cutoff_val * 7800.0
    return max(20.0, cutoff_val)


def resolve_reverb(reverb):
    if reverb is None:
        return 0.0
    try:
        return clamp(reverb, 0.0, 1.0)
    except (TypeError, ValueError):
        return 0.0


def resolve_rate(rate):
    if rate is None:
        return 1.0
    return clamp(rate, 0.25, 4.0)


def apply_fx(source, cutoff, reverb):
    signal = source
    fx_nodes = []

    cutoff_hz = resolve_cutoff(cutoff)
    if cutoff_hz is not None:
        signal = pyo.ButLP(signal, freq=cutoff_hz)
        fx_nodes.append(signal)

    reverb_mix = resolve_reverb(reverb)
    if reverb_mix > 0.0:
        signal = pyo.Freeverb(signal, size=0.8, damp=0.5, bal=reverb_mix)
        fx_nodes.append(signal)

    return signal, fx_nodes


def play_waveform_aplay(waveform: np.ndarray, sample_rate: int = DEFAULT_SAMPLE_RATE) -> bool:
    """Play waveform via aplay for reliable ALSA output."""
    if waveform is None or len(waveform) == 0:
        return False
    tmp_path = None
    try:
        data = np.asarray(waveform, dtype=np.float32)
        data = np.clip(data, -1.0, 1.0)
        int16 = (data * 32767).astype(np.int16)
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            tmp_path = tmp.name
        with wave.open(tmp_path, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(int16.tobytes())

        # 调试信息
        print(f"[DEBUG] 临时 WAV 文件: {tmp_path}")
        print(f"[DEBUG] 波形长度: {len(waveform)} samples ({len(waveform)/sample_rate:.2f}s)")
        print(f"[DEBUG] 波形范围: [{data.min():.4f}, {data.max():.4f}]")

        # 使用 aplay 播放，捕获输出
        result = subprocess.run(
            ["aplay", "-q", tmp_path],
            check=False,
            capture_output=True,
            text=True
        )

        if result.returncode != 0:
            print(f"[DEBUG] aplay 返回码: {result.returncode}")
            if result.stderr:
                print(f"[DEBUG] aplay 错误: {result.stderr}")
            return False

        print(f"[DEBUG] aplay 播放成功")
        return True
    except Exception as exc:
        print(f"aplay fallback failed: {exc}")
        return False
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass

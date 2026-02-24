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

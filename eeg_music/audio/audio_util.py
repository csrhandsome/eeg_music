from typing import Any, cast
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
        ).boot()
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

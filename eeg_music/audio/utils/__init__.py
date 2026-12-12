from __future__ import annotations

from importlib import import_module
from . import macro_mapping, projection
from .macro_mapping import MacroAction, macro_to_action
from .projection import LatentProjector

_AUDIO_EXPORTS = {
    "DEFAULT_BUFFER_SIZE",
    "DEFAULT_CHANNELS",
    "DEFAULT_SAMPLE_RATE",
    "apply_fx",
    "clamp",
    "ensure_server",
    "make_fader",
    "resolve_cutoff",
    "resolve_rate",
    "resolve_reverb",
}

__all__ = [
    "audio_util",
    "macro_mapping",
    "projection",
    "MacroAction",
    "macro_to_action",
    "LatentProjector",
    *_AUDIO_EXPORTS,
]


def __getattr__(name: str):
    # `audio_util` 依赖 pyo。采用懒加载，避免仅使用 macro_mapping/projection 时引入 pyo 副作用。
    if name == "audio_util":
        _audio_util = import_module(".audio_util", __name__)

        return _audio_util
    if name in _AUDIO_EXPORTS:
        _audio_util = import_module(".audio_util", __name__)

        return getattr(_audio_util, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

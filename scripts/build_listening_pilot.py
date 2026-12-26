"""Build a local, participant-blind arrangement density pilot from existing stems."""
import base64
import io
import json
import wave
from itertools import combinations
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "runs/eeg_accompaniment_eval"
OUT = ROOT / "runs/listening_pilot"


def read(path):
    with wave.open(str(path)) as f:
        if (f.getframerate(), f.getnchannels(), f.getsampwidth()) != (48000, 2, 2):
            raise ValueError(path)
        return np.frombuffer(f.readframes(f.getnframes()), "<i2").astype(float) / 32768


def rms(x):
    return np.sqrt(np.mean(x ** 2))


def render(source):
    lead = read(source / "neutral/user_lead.wav")
    if not rms(lead):
        raise ValueError("silent lead")
    mixes = {}
    for name in ("calm", "neutral", "focus"):
        if not np.array_equal(lead, read(source / name / "user_lead.wav")):
            raise ValueError("lead mismatch")
        raw = read(source / name / "ai_raw.wav")
        if raw.shape != lead.shape or not rms(raw):
            raise ValueError(name)
        mixes[name] = lead + raw * (0.3 * rms(lead) / rms(raw))
    gain = min(1, 0.95 / max(np.max(np.abs(x)) for x in mixes.values()))
    return {k: v * gain for k, v in mixes.items()}


def encode(x):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as f:
        f.setparams((2, 2, 48000, 0, "NONE", "NONE"))
        f.writeframes(np.rint(x * 32768).astype("<i2").tobytes())
    return "data:audio/wav;base64," + base64.b64encode(buf.getvalue()).decode()


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    mixes = render(SOURCE)
    pairs = list(combinations(mixes, 2)) + [("neutral", "neutral")]
    page = Path(__file__).with_suffix(".html").read_text(encoding="utf8")
    page = page.replace("PAIRS_JSON", json.dumps(pairs)).replace(
        "AUDIO_JSON", json.dumps({k: encode(x) for k, x in mixes.items()})
    )
    (OUT / "index.html").write_text(page, encoding="utf8")

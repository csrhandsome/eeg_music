"""Run node scripts/browser_guide.mjs first, then execute with the MRT3 environment."""
from pathlib import Path
import json
import numpy as np
from eval_eeg_accompaniment import (
    MRT3HybridBackend, DEFAULT_NOTES, resolve_eeg_modulation, run_condition,
    harmonic_compatibility_report, write_wav_pcm16, SAMPLE_RATE, BLOCK_SAMPLES,
)

out = Path("runs/browser_follow")
lead = np.fromfile(out/"guide.f32", dtype=np.float32)
lead = np.repeat(lead[:, None], 2, axis=1)
backend = MRT3HybridBackend(seed=0)
results = {}
for seed in (0, 1):
    for label, style, audio in (("old", 3, 2), ("follow", 2.4, 2.5), ("strong", 2.2, 3)):
        name = f"{label}_{seed}"
        mod = resolve_eeg_modulation(None, base_musiccoca_cfg=style, base_audio_cfg=audio)
        result = run_condition(backend, lead, name=name, seed=seed,
                               schedule=[(mod, 1)] * (len(lead)//BLOCK_SAMPLES))
        ai = result["ai_raw"]
        write_wav_pcm16(out/f"{name}.wav", SAMPLE_RATE, ai)
        summary = harmonic_compatibility_report(ai, segment_notes=DEFAULT_NOTES,
                                                segment_duration_s=3, sr=SAMPLE_RATE)["summary"]
        summary["p95_ms"] = round(float(np.percentile(result["gen_ms"][1:], 95)), 2)
        results[name] = summary
        print(name, summary, flush=True)
        (out/"metrics.json").write_text(json.dumps(results, indent=2))

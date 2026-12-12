#!/usr/bin/env bash
# Use the sibling Magenta checkout (tested at 2adbefa) with JAX CUDA 12,
# aiohttp, MusicCoCa, SpectroStream and the MRT2 Small checkpoint installed.
set -eu
cd "$(dirname "$0")/.."
python="${MRT_PYTHON:-../magenta-realtime/.venv/bin/python}"
if [[ ! -x "$python" ]]; then
    echo "Set MRT_PYTHON to the Python executable in your Magenta JAX environment." >&2
    exit 1
fi
# The WSL2 CUDA driver on the test host requires the legacy allocator.
export XLA_FLAGS="${XLA_FLAGS:---xla_gpu_experimental_vmm_disabled=true}"
export JAX_PLATFORMS=cuda
export XLA_PYTHON_CLIENT_PREALLOCATE=false
exec "$python" -u eeg_music/server/mrt_live.py

#!/usr/bin/env bash
# Keep JAX and the codec from the Magenta environment ahead of the PPO packages.
set -eu
cd "$(dirname "$0")/.."
export XLA_PYTHON_CLIENT_PREALLOCATE=false
export JAX_PLATFORMS=cuda
exec "${MRT_PYTHON:-../magenta-realtime/.venv/bin/python}" -u -c '
import site, sys
site.addsitedir(f".venv/lib/python{sys.version_info.major}.{sys.version_info.minor}/site-packages")
from scripts.eval_stage2_accompaniment import main
main()
' "$@"

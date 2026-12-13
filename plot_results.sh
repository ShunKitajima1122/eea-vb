#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
uv=$(command -v uv || printf '%s/.local/bin/uv' "$HOME")
[[ -x $uv ]] || { echo 'Install uv or put it on PATH before measurement.' >&2; exit 1; }
# Resolve packages at preflight. Reuse the uv cache after acquisition.
if [[ ${1:-} == --offline ]]; then export UV_OFFLINE=1; shift; fi
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
exec "$uv" run --no-project --python "$(command -v python3)" \
    --with 'matplotlib>=3.7,<4' --with 'numpy>=1.24,<3' \
    python -I -B "$root/plot_results.py" "$@"

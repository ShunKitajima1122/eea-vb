#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
uv=$(command -v uv || printf '%s/.local/bin/uv' "$HOME")
[[ -x $uv ]] || { echo 'Install uv or put it on PATH before measurement.' >&2; exit 1; }
exec "$uv" run --offline --no-project --python "$(command -v python3)" python -I -B "$root/plot_results.py" "$@"

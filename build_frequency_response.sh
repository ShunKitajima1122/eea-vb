#!/usr/bin/env bash
set -euo pipefail
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
[[ $# == 0 ]] || { echo 'Usage: bash build_frequency_response.sh' >&2; exit 2; }
mkdir -p "$ROOT/build"
gcc -std=c11 -O2 -Wall -Wextra -Werror "$ROOT/frequency_response.c" -o "$ROOT/build/frequency_response"
# Same source/options/path as the existing dedicated-helper build; no install.
gcc -std=c11 -O2 -Wall -Wextra -Werror "$ROOT/ftalat_hotplug_helper.c" -o "$ROOT/build/ftalat_hotplug_helper"
"$ROOT/build/ftalat_hotplug_helper" --self-test

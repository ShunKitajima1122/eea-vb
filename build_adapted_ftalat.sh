#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
mkdir -p -- "$ROOT/build"
if [[ ${1:-} == --intel-transitions ]]; then
 common=(-std=gnu11 -fgnu89-inline -O3 -march=native -Wall -Wextra -Werror -Wno-unused-function
         -Wno-unused-variable -DFTALAT_INTEL_TRANSITIONS -ffunction-sections -fdata-sections -Wl,--gc-sections)
 sources=("$ROOT/patched/FreqGetter.c" "$ROOT/patched/FreqSetter.c" "$ROOT/patched/utils.c" "$ROOT/patched/portability.c")
 build_transition(){
  gcc "${common[@]}" -DFTALAT_WALL_SECONDS="$1" "$ROOT/$2.c" "${sources[@]}" -o "$ROOT/build/$3" -lm
 }
 build_transition 660 intel_scan intel_scan
 build_transition 210 latency_only intel_latency
 build_transition 120 adapted_ftalat intel_trace30
 exit 0
fi
if [[ ${1:-} == --latency-only ]]; then
 gcc -std=gnu11 -fgnu89-inline -O3 -march=native -Wall -Wextra -Werror -Wno-unused-function \
  -Wno-unused-variable -ffunction-sections -fdata-sections -Wl,--gc-sections -DFTALAT_WALL_SECONDS=210 \
  "$ROOT/latency_only.c" "$ROOT/patched/FreqSetter.c" "$ROOT/patched/utils.c" \
  "$ROOT/patched/portability.c" -o "$ROOT/build/latency_only" -lm
 exit 0
fi
gcc -std=gnu11 -fgnu89-inline -O3 -g -march=native -Wall -Wextra -Werror -Wno-unused-function \
 -DFTALAT_WALL_SECONDS=120 "$ROOT/adapted_ftalat.c" \
 "$ROOT/patched/FreqGetter.c" "$ROOT/patched/FreqSetter.c" \
 "$ROOT/patched/CoreRelation.c" "$ROOT/patched/utils.c" \
 "$ROOT/patched/ConfInterval.c" "$ROOT/patched/portability.c" \
 -o "$ROOT/build/adapted_ftalat" -lm -pthread

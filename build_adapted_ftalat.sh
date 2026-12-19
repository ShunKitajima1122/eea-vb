#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
mkdir -p -- "$ROOT/build"
if [[ ${1:-} == --latency-only ]]; then
 for variant in latency_only latency_acpi; do
  flags=(-DFTALAT_NO_CYCLES -DFTALAT_WALL_SECONDS=120)
  if [[ $variant == latency_acpi ]]; then flags=(-DFTALAT_ACPI_PMU -DFTALAT_WALL_SECONDS=210); fi
  gcc -std=gnu11 -fgnu89-inline -O3 -march=native -Wall -Wextra -Werror -Wno-unused-function \
   -Wno-unused-variable -ffunction-sections -fdata-sections -Wl,--gc-sections "${flags[@]}" \
   "$ROOT/latency_only.c" "$ROOT/patched/FreqSetter.c" "$ROOT/patched/utils.c" \
   "$ROOT/patched/portability.c" -o "$ROOT/build/$variant" -lm
 done
 exit 0
fi
gcc -std=gnu11 -fgnu89-inline -O3 -g -march=native -Wall -Wextra -Werror -Wno-unused-function \
 -DFTALAT_WALL_SECONDS=120 "$ROOT/adapted_ftalat.c" \
 "$ROOT/patched/FreqGetter.c" "$ROOT/patched/FreqSetter.c" \
 "$ROOT/patched/CoreRelation.c" "$ROOT/patched/utils.c" \
 "$ROOT/patched/ConfInterval.c" "$ROOT/patched/portability.c" \
 -o "$ROOT/build/adapted_ftalat" -lm -pthread

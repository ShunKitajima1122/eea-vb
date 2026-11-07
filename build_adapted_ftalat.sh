#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
mkdir -p -- "$ROOT/build"
gcc -std=gnu11 -fgnu89-inline -O3 -g -march=native -Wall -Wextra -Werror -Wno-unused-function \
 -DFTALAT_WALL_SECONDS=120 "$ROOT/adapted_ftalat.c" \
 "$ROOT/patched/FreqGetter.c" "$ROOT/patched/FreqSetter.c" \
 "$ROOT/patched/CoreRelation.c" "$ROOT/patched/utils.c" \
 "$ROOT/patched/ConfInterval.c" "$ROOT/patched/portability.c" \
 -o "$ROOT/build/adapted_ftalat" -lm -pthread

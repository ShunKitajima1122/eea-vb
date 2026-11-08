#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
mkdir -p "$ROOT/build"
gcc -std=c11 -O2 -Wall -Wextra -Werror "$ROOT/ftalat_hotplug_helper.c" -o "$ROOT/build/ftalat_hotplug_helper"
gcc -std=gnu11 -fgnu89-inline -O3 -g -march=native -Wall -Wextra -Werror -Wno-unused-function \
 -DFTALAT_WALL_SECONDS=120 "$ROOT/offline_probe.c" "$ROOT/patched/FreqGetter.c" \
 "$ROOT/patched/FreqSetter.c" "$ROOT/patched/CoreRelation.c" "$ROOT/patched/utils.c" \
 "$ROOT/patched/ConfInterval.c" "$ROOT/patched/portability.c" -o "$ROOT/build/offline_probe" -lm -pthread
gcc -O2 -Wall -Wextra "$ROOT/tsc_calibrate.c" -o "$ROOT/build/tsc_calibrate"
"$ROOT/build/ftalat_hotplug_helper" --self-test
if [[ ${1:-} == --install-helper && $# == 1 ]];then
 for path in / /usr /usr/local /usr/local/libexec;do
  [[ ! -e $path && $path == /usr/local/libexec ]] && continue
  [[ -d $path && ! -L $path && $(stat -c %u "$path") == 0 ]] || exit 1
  mode=$(stat -c %a "$path");(( (8#$mode&0022)==0 )) || exit 1
 done
 sudo -v
 cat "$ROOT/build/ftalat_hotplug_helper" | sudo -- /usr/bin/install -D -o root -g root -m 0755 /dev/stdin /usr/local/libexec/ftalat-hotplug-helper
 cmp -s "$ROOT/build/ftalat_hotplug_helper" /usr/local/libexec/ftalat-hotplug-helper
elif (($#));then echo 'Usage: bash build_offline_probe.sh [--install-helper]' >&2;exit 2;fi

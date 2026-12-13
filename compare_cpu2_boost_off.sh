#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Controlled comparison for EPYC 9175F CPU2 only. Run as the experiment user.
set -Eeuo pipefail
export LC_ALL=C
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
POLICY=/sys/devices/system/cpu/cpufreq/policy2
BOOST=$POLICY/boost
GLOBAL_BOOST=/sys/devices/system/cpu/cpufreq/boost
OUT=${1:-cpu2-boost-off-$(date +%Y%m%d-%H%M%S)}
run_pid='' changed=0
fail(){ printf 'ERROR: %s\n' "$*" >&2;exit 1; }
((EUID!=0)) || fail 'Run without sudo. Only writes to the CPU2 boost attribute use sudo.'
[[ $# -le 1 ]] || fail 'Usage: bash compare_cpu2_boost_off.sh [NEW_RESULT_DIRECTORY]'
python3 -I -B "$ROOT/cpu_identity.py" epyc9175f 2
[[ -f $ROOT/run_ftalat.sh ]] || fail 'Place this script beside the v4 run_ftalat.sh.'
[[ $(readlink -f /sys/devices/system/cpu/cpu2/cpufreq) == "$POLICY" ]] || fail 'CPU2 does not map to policy2.'
[[ $(cat "$POLICY/scaling_driver") == acpi-cpufreq ]] || fail 'Expected acpi-cpufreq.'
for name in related_cpus affected_cpus freqdomain_cpus;do
 [[ $(cat "$POLICY/$name") == 2 ]] || fail "$name is not exactly CPU2; refusing a wider scope."
done
[[ -r $BOOST && $(cat "$GLOBAL_BOOST") == 1 ]] || fail 'Per-policy boost unavailable or global boost is not enabled.'
original_boost=$(cat "$BOOST")
[[ $original_boost == 1 ]] || fail 'CPU2 boost is already disabled; this would not be an ON-to-OFF comparison.'
mkdir -m 0700 -- "$OUT"
OUT=$(cd -- "$OUT" && pwd -P)
printf '%s\n' "$original_boost" > "$OUT/boost-before.txt"
printf 'policy=%s\ncpu=2\noriginal_boost=%s\nglobal_boost=%s\n' "$POLICY" "$original_boost" "$(cat "$GLOBAL_BOOST")" > "$OUT/control.txt"
sudo -v
cleanup(){
 local rc=$? restored=0
 trap - EXIT INT TERM HUP
 if [[ -n $run_pid ]];then
  kill -TERM "$run_pid" 2>/dev/null || :
  wait "$run_pid" 2>/dev/null || :
 fi
 if ((changed));then
  if [[ $(cat "$BOOST" 2>/dev/null) == "$original_boost" ]];then restored=1
  elif printf '%s\n' "$original_boost" | sudo -n -- /usr/bin/tee "$BOOST" >/dev/null;then
   [[ $(cat "$BOOST") == "$original_boost" ]] && restored=1
  fi
  if ((restored));then
   printf '%s\n' "$(cat "$BOOST")" > "$OUT/boost-after.txt"
   printf 'BOOST_RESTORATION errors=0 policy=2 value=%s\n' "$original_boost" >&2
  else
   printf 'BOOST_RESTORATION errors=1. Saved value: %s/boost-before.txt. Check CPU2 boost manually.\n' "$OUT" >&2
   rc=1
  fi
 fi
 printf 'comparison_exit_status=%s\n' "$rc" >> "$OUT/control.txt"
 exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP
changed=1
printf '0\n' | sudo -n -- /usr/bin/tee "$BOOST" >/dev/null
[[ $(cat "$BOOST") == 0 ]] || fail 'CPU2 boost did not read back as disabled.'
printf '%s\n' "$(cat "$BOOST")" > "$OUT/boost-during.txt"
printf 'CPU2_BOOST_COMPARISON boost=0 global_boost=%s output=%s\n' "$(cat "$GLOBAL_BOOST")" "$OUT" >&2
bash "$ROOT/run_ftalat.sh" --run --cpu 2 --from-khz 2800000 --to-khz 1500000 \
 --samples 100 --scope core --rt-priority 0 --wall-seconds 120 --out "$OUT/measurement" &
run_pid=$!
run_rc=0
wait "$run_pid" || run_rc=$?
run_pid=''
exit "$run_rc"

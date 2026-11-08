#!/usr/bin/env bash
# EPYC 9175F / CPU2 pilot: background 1.5 GHz by default; global Boost off.
set -Eeuo pipefail
export LC_ALL=C
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
HELPER=/usr/local/libexec/ftalat-cpufreq-helper
die(){ echo "ERROR: $*" >&2;exit 1; }
# Optional leading selector; omitted means the original background-low protocol.
BACKGROUND=1500000
if [[ ${1:-} == --background-khz ]];then
 [[ $# -ge 2 && ( $2 == 1500000 || $2 == 2800000 ) ]] || { echo 'ERROR: background must be 1500000 or 2800000 kHz' >&2;exit 2; }
 BACKGROUND=$2;shift 2
fi
[[ ( $# == 2 && $1 == --check ) || ( $# == 3 && ( $1 == --measure || $1 == --diagnose ) ) ]] || {
 echo 'Usage: bash experiment_background_low.sh [--background-khz 1500000|2800000] --check NEW_DIRECTORY' >&2
 echo '       bash experiment_background_low.sh --measure|--diagnose PASSED_CHECK_DIRECTORY NEW_DIRECTORY' >&2;exit 2;
}
((EUID!=0)) || die 'Run without sudo. This experiment changes ALL online policies.'
grep -q '^model name.*AMD EPYC 9175F' /proc/cpuinfo || die 'This pilot is scoped to EPYC 9175F.'
[[ $("$HELPER" --version) == ftalat-privsep-3-background* ]] || die 'Install helper v3: bash run_ftalat.sh --install-helper'
[[ $(readlink -f /sys/devices/system/cpu/cpu2/cpufreq) == /sys/devices/system/cpu/cpufreq/policy2 ]] || die 'CPU2 policy changed'
for attr in related_cpus affected_cpus freqdomain_cpus;do
 [[ $(cat "/sys/devices/system/cpu/cpufreq/policy2/$attr") == 2 ]] || die "Unexpected target $attr"
done
[[ $(cat /sys/devices/system/cpu/cpu2/topology/thread_siblings_list) == 2 ]] || die 'SMT topology changed'
mode=$1
destination=${!#}
mkdir -m 0700 -- "$destination"
OUT=$(cd -- "$destination" && pwd -P)
bash "$ROOT/run_ftalat.sh" --build-only
cmp -s "$ROOT/build/ftalat_cpufreq_helper" "$HELPER" || die 'Installed helper differs; run --install-helper'
(cd -- "$ROOT" && sha256sum -c SHA256SUMS) > "$OUT/source-checksums.txt"
{
 uname -r
 cat /proc/sys/kernel/random/boot_id
 sha256sum "$HELPER" "$ROOT/SHA256SUMS"
} > "$OUT/identity.txt"
printf 'protocol=background-low-v1\ncpu=2\nscope=all\nbackground_khz=%s\nsequence=2800000,1500000,2800000\nboost=off\nrt_priority=0\n' "$BACKGROUND" > "$OUT/conditions.txt"
if [[ $mode != --check ]];then
 [[ $(cat "$2/exit-status.txt") == 0 ]] && grep -q '^STATIC_CHECK pass=1;' "$2/helper.log" && \
  grep -qx 'MSR_STATIC_CHECK pass=1 reference_khz=4200000' "$2/msr-check.txt" && \
  grep -qx 'BOOST_RESTORATION errors=0' "$2/helper.log" && grep -q 'HELPER_RESTORATION errors=0' "$2/helper.log" && \
  cmp -s "$2/identity.txt" "$OUT/identity.txt" && cmp -s "$2/conditions.txt" "$OUT/conditions.txt" || \
  die 'A successful check from this boot, source and background-low protocol is required.'
fi
sudo -v
if [[ $mode == --diagnose ]];then
 # Same acceptance criteria and scheduling; keep recording outside the timed path.
 bash "$ROOT/run_ftalat.sh" --run --trial-diagnostics --boost-off-all --cpu 2 --from-khz 2800000 --to-khz 1500000 \
  --samples 100 --scope all --background-khz "$BACKGROUND" --rt-priority 0 --wall-seconds 120 --out "$OUT/forward"
 exit
fi
if [[ $mode == --measure ]];then
 for direction in forward reverse;do
  start=2800000 target=1500000
  [[ $direction == forward ]] || { start=1500000;target=2800000; }
  bash "$ROOT/run_ftalat.sh" --run --boost-off-all --cpu 2 --from-khz "$start" --to-khz "$target" \
   --samples 100 --scope all --background-khz "$BACKGROUND" --rt-priority 0 --wall-seconds 120 --out "$OUT/$direction"
 done
 echo 'Both directed 100-trial pilots completed. Review both restoration logs and accepted sample counts.'
 exit
fi
bash "$ROOT/production_cpu_preflight.sh" --cpu 2 --out "$OUT/before"
[[ -c /dev/cpu/2/msr ]] || die 'CPU2 MSR device is required; no module was loaded.'
: > "$OUT/msr-monitor.log"
bash "$ROOT/monitor_cpu2_control_state.sh" 20 > "$OUT/msr.csv" 2> "$OUT/msr-monitor.log" &
monitor_pid=$!
ready=0
for ((i=0;i<100;i++));do
 if grep -q '^READ_ONLY_MONITOR_READY' "$OUT/msr-monitor.log";then ready=1;break;fi
 kill -0 "$monitor_pid" 2>/dev/null || break
 sleep 0.05
done
if ((!ready));then
 wait "$monitor_pid" || :
 cat "$OUT/msr-monitor.log" >&2
 die 'MSR monitor not ready. No Boost or CPUFreq settings were changed.'
fi
rc=0
sudo -n -- "$HELPER" --cpu 2 --from-khz 2800000 --to-khz 1500000 --scope all --background-khz "$BACKGROUND" \
 --rt-priority 0 --boost-off-all --watch-pid "$$" -- /usr/bin/python3 -I -B \
 "$ROOT/global_boost_probe.py" --cpu 2 --background-khz "$BACKGROUND" > "$OUT/static.csv" 2> "$OUT/helper.log" || rc=$?
cat -- "$OUT/helper.log" >&2
wait "$monitor_pid" || rc=1
python3 -I -B "$ROOT/check_global_boost_msr.py" "$OUT/msr.csv" "$OUT/static.csv" > "$OUT/msr-check.txt" 2>&1 || rc=1
cat -- "$OUT/msr-check.txt"
bash "$ROOT/production_cpu_preflight.sh" --cpu 2 --out "$OUT/after" || rc=1
grep -q 'HELPER_RESTORATION errors=0' "$OUT/helper.log" || rc=1
grep -qx 'BOOST_RESTORATION errors=0' "$OUT/helper.log" || rc=1
printf '%s\n' "$rc" > "$OUT/exit-status.txt"
if ((rc==0));then echo 'Background-low check passed. Review logs before --measure.'
else echo 'Check failed. Do not start latency measurement; review frequency and restoration logs.' >&2;fi
exit "$rc"

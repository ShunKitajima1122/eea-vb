#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# v8 companion: all-server settings; no claim of valid latency measurements.
set -Eeuo pipefail
export LC_ALL=C
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
HELPER=/usr/local/libexec/ftalat-cpufreq-helper
die(){ printf 'ERROR: %s\n' "$*" >&2;exit 1; }
[[ $# == 3 && ( $1 == --run || $1 == --control || $1 == --settling ) ]] || {
 echo 'Usage: bash experiment_settling.sh --run|--control|--settling PASSED_V8_CHECK NEW_DIRECTORY' >&2;exit 2;
}
((EUID!=0)) || die 'Run without sudo; only the guardian is privileged.'
mode=all;[[ $1 != --control ]] || mode=control;[[ $1 != --settling ]] || mode=settling
grep -q '^model name.*AMD EPYC 9175F' /proc/cpuinfo || die 'This companion is scoped to EPYC 9175F.'
[[ $(readlink -f /sys/devices/system/cpu/cpu2/cpufreq) == /sys/devices/system/cpu/cpufreq/policy2 ]] || die 'CPU2 policy changed'
for attr in related_cpus affected_cpus freqdomain_cpus;do
 [[ $(cat "/sys/devices/system/cpu/cpufreq/policy2/$attr") == 2 ]] || die "Unexpected target $attr"
done
[[ $(cat /sys/devices/system/cpu/cpu2/topology/thread_siblings_list) == 2 ]] || die 'SMT topology changed'
for directory in / /usr /usr/local /usr/local/libexec;do
 [[ -d $directory && ! -L $directory && $(stat -c %u "$directory") == 0 ]] || die 'Untrusted helper directory'
 permissions=$(stat -c %a "$directory")
 (( (8#$permissions&0022)==0 )) || die 'Writable helper directory'
done
[[ -x $HELPER && ! -L $HELPER && $(stat -c %u "$HELPER") == 0 ]] || die 'Untrusted helper owner/path'
permissions=$(stat -c %a "$HELPER");(( (8#$permissions&06022)==0 )) || die 'Unsafe helper permissions'
[[ $("$HELPER" --version) == ftalat-privsep-3-background* ]] || die 'Helper v3 required'
bash "$ROOT/run_ftalat.sh" --build-only
cmp -s "$ROOT/build/ftalat_cpufreq_helper" "$HELPER" || die 'Installed helper differs; run --install-helper'
bash "$ROOT/build_settling_probe.sh"
mkdir -m 0700 -- "$3"
OUT=$(cd -- "$3" && pwd -P)
(cd -- "$ROOT" && sha256sum -c SHA256SUMS) > "$OUT/source-checksums.txt"
{
 uname -r
 cat /proc/sys/kernel/random/boot_id
 sha256sum "$HELPER" "$ROOT/SHA256SUMS"
} > "$OUT/identity.txt"
printf 'protocol=background-low-v1\ncpu=2\nscope=all\nbackground_khz=1500000\nsequence=2800000,1500000,2800000\nboost=off\nrt_priority=0\n' > "$OUT/conditions.txt"
[[ $(cat "$2/exit-status.txt") == 0 ]] && grep -q '^STATIC_CHECK pass=1;' "$2/helper.log" && \
 grep -qx 'MSR_STATIC_CHECK pass=1 reference_khz=4200000' "$2/msr-check.txt" && \
 grep -qx 'BOOST_RESTORATION errors=0' "$2/helper.log" && grep -q 'HELPER_RESTORATION errors=0' "$2/helper.log" && \
 cmp -s "$2/identity.txt" "$OUT/identity.txt" && cmp -s "$2/conditions.txt" "$OUT/conditions.txt" || \
 die 'Successful --check from this boot and v8 source package is required.'
printf 'version=8\nmode=%s\ncalibration_warmup_us=200000\ncalibration_block_samples=100\ncalibration_blocks=100\ncalibration_gap_us=1000\ndiagnostic_only=1\nlatency_validated=0\n' "$mode" > "$OUT/probe-settings.txt"
cp -- "$ROOT/build/settling_probe" "$ROOT/build/tsc_calibrate" "$ROOT/settling_probe.c" "$ROOT/METHODS-ja.md" "$OUT/"
gcc --version > "$OUT/compiler.txt"
sha256sum "$OUT/settling_probe" "$HELPER" > "$OUT/binaries.sha256"
if command -v objdump >/dev/null;then objdump -d "$OUT/settling_probe" > "$OUT/settling_probe.disassembly.txt";fi
bash "$ROOT/production_cpu_preflight.sh" --cpu 2 --out "$OUT/before"
"$OUT/tsc_calibrate" 2 > "$OUT/tsc.csv" 2> "$OUT/tsc.txt"
sudo -v
rc=0
sudo -n -- "$HELPER" --cpu 2 --from-khz 2800000 --to-khz 1500000 --scope all \
 --background-khz 1500000 --rt-priority 0 --boost-off-all --watch-pid "$$" -- \
 "$OUT/settling_probe" "$mode" "$OUT/calibration-samples.csv" > "$OUT/probe.csv" 2> "$OUT/helper.log" || rc=$?
cat -- "$OUT/helper.log" >&2
bash "$ROOT/production_cpu_preflight.sh" --cpu 2 --out "$OUT/after" || rc=1
grep -qx 'BOOST_RESTORATION errors=0' "$OUT/helper.log" || rc=1
grep -qx 'HELPER_RESTORATION errors=0 child_status=0' "$OUT/helper.log" || rc=1
expected_rows=356;[[ $mode != control ]] || expected_rows=266;[[ $mode != settling ]] || expected_rows=294
grep -qx "PROBE_COMPLETE diagnostic_only=1 latency_validated=0 rows=$expected_rows" "$OUT/helper.log" || rc=1
grep -q "^PROBE_MODE version=8 mode=$mode " "$OUT/helper.log" || rc=1
if ((rc==0));then
 python3 -I -B "$ROOT/summarize_settling.py" "$OUT/probe.csv" "$OUT/calibration-samples.csv" > "$OUT/diagnosis.txt" || rc=1
fi
printf '%s\n' "$rc" > "$OUT/exit-status.txt"
state=failed;((rc!=0)) || state=diagnostic_complete
printf 'state=%s\ndiagnostic_only=1\nlatency_validated=0\n' "$state" > "$OUT/diagnostic-status.txt"
if ((rc==0));then cat -- "$OUT/diagnosis.txt";echo 'Diagnostic complete. This does not authorize or validate a latency measurement.'
else echo 'Diagnostic execution or restoration failed; inspect helper.log and before/after.' >&2;fi
exit "$rc"

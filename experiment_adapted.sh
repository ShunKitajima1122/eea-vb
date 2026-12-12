#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later; v9 adapted 100-trial comparison.
set -Eeuo pipefail
export LC_ALL=C
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
HELPER=/usr/local/libexec/ftalat-cpufreq-helper
die(){ echo "ERROR: $*" >&2;exit 1; }
# The static prerequisite always uses normal scheduling, even for a FIFO pilot.
RT=0
median_args=()
if [[ ${1:-} == --rt-priority ]];then
 [[ ${2:-} == 0 || ${2:-} == 99 ]] || { echo 'Expected --rt-priority 0 or 99' >&2;exit 2; }
 RT=$2;shift 2
fi
if [[ ${1:-} == --compare-median ]];then median_args=(--compare-median);shift;fi
POST=0
if [[ ${1:-} == --post-5ms ]];then POST=1;median_args=(--compare-median);shift;fi
BACKGROUND=1500000
if [[ ${1:-} == --background-khz ]];then
 [[ $# -ge 2 && ( $2 == 1500000 || $2 == 2800000 ) ]] || { echo 'ERROR: background must be 1500000 or 2800000 kHz' >&2;exit 2; }
 BACKGROUND=$2;shift 2
fi
[[ $# == 3 && ( $1 == --compare || $1 == --iqr-stable || $1 == --wait-5ms ) ]] || {
 echo 'Usage: bash experiment_adapted.sh [--rt-priority 0|99] [--compare-median | --post-5ms] [--background-khz 1500000|2800000] --compare|--iqr-stable|--wait-5ms PASSED_CHECK NEW_DIRECTORY' >&2;exit 2;
}
if ((POST));then
 [[ $RT == 0 && $BACKGROUND == 1500000 && $1 == --wait-5ms && $(hostname -s) == epychost ]] ||
  die '--post-5ms requires epychost, RT0, background 1500000 and --wait-5ms'
fi
((EUID!=0)) || die 'Run without sudo; only guardian is privileged.'
methods=(iqr-stable wait-5ms);[[ $1 != --iqr-stable ]] || methods=(iqr-stable);[[ $1 != --wait-5ms ]] || methods=(wait-5ms)
grep -q '^model name.*AMD EPYC 9175F' /proc/cpuinfo || die 'EPYC 9175F required'
[[ $(readlink -f /sys/devices/system/cpu/cpu2/cpufreq) == /sys/devices/system/cpu/cpufreq/policy2 ]] || die 'CPU2 policy changed'
for attr in related_cpus affected_cpus freqdomain_cpus;do [[ $(cat "/sys/devices/system/cpu/cpufreq/policy2/$attr") == 2 ]] || die 'CPU2 topology changed';done
[[ $(cat /sys/devices/system/cpu/cpu2/topology/thread_siblings_list) == 2 ]] || die 'SMT topology changed'
if ((RT));then
 [[ $(hostname -s) == epychost && $BACKGROUND == 1500000 ]] || die 'FIFO pilot requires epychost with 1.5 GHz background'
 runtime=$(cat /proc/sys/kernel/sched_rt_runtime_us)
 period=$(cat /proc/sys/kernel/sched_rt_period_us)
 [[ $runtime =~ ^[1-9][0-9]*$ && $period =~ ^[1-9][0-9]*$ ]] && ((runtime<period)) ||
  die 'FIFO pilot requires finite RT bandwidth with time reserved for other tasks'
fi
for directory in / /usr /usr/local /usr/local/libexec;do
 [[ -d $directory && ! -L $directory && $(stat -c %u "$directory") == 0 ]] || die 'Untrusted helper directory'
 permissions=$(stat -c %a "$directory");(( (8#$permissions&0022)==0 )) || die 'Writable helper directory'
done
[[ -x $HELPER && ! -L $HELPER && $(stat -c %u "$HELPER") == 0 ]] || die 'Untrusted helper'
permissions=$(stat -c %a "$HELPER");(( (8#$permissions&06022)==0 )) || die 'Unsafe helper permissions'
[[ $("$HELPER" --version) == ftalat-privsep-3-background* ]] || die 'Helper v3 required'
bash "$ROOT/run_ftalat.sh" --build-only
cmp -s "$ROOT/build/ftalat_cpufreq_helper" "$HELPER" || die 'Installed helper differs; run --install-helper'
bash "$ROOT/build_adapted_ftalat.sh"
mkdir -m 0700 -- "$3";OUT=$(cd -- "$3" && pwd -P)
finalized=0;active_dir=''
on_exit(){ local rc=$?;if ((!finalized));then
 printf 'state=failed\nmethod=adapted_v9\npaper_equivalent=0\nexit_status=%s\n' "$rc" > "$OUT/comparison-status.txt"
 if [[ -n $active_dir ]];then printf 'state=failed\nmethod=adapted_v9\npaper_equivalent=0\n' > "$active_dir/measurement-status.txt";fi
fi; }
trap on_exit EXIT
(cd -- "$ROOT" && sha256sum -c SHA256SUMS) > "$OUT/source-checksums.txt"
{ uname -r;cat /proc/sys/kernel/random/boot_id;sha256sum "$HELPER" "$ROOT/SHA256SUMS"; } > "$OUT/identity.txt"
# Match the RT0 static check separately from the actual pilot settings.
printf 'protocol=background-low-v1\ncpu=2\nscope=all\nbackground_khz=%s\nsequence=2800000,1500000,2800000\nboost=off\nrt_priority=0\n' "$BACKGROUND" > "$OUT/check-conditions.txt"
[[ $(cat "$2/exit-status.txt") == 0 ]] && grep -q '^STATIC_CHECK pass=1;' "$2/helper.log" && \
 grep -qx 'MSR_STATIC_CHECK pass=1 reference_khz=4200000' "$2/msr-check.txt" && \
 grep -qx 'BOOST_RESTORATION errors=0' "$2/helper.log" && grep -q 'HELPER_RESTORATION errors=0' "$2/helper.log" && \
 cmp -s "$2/identity.txt" "$OUT/identity.txt" && cmp -s "$2/conditions.txt" "$OUT/check-conditions.txt" || die 'Matching successful check from this v9 source/boot required'
sed "s/^rt_priority=0$/rt_priority=$RT/" "$OUT/check-conditions.txt" > "$OUT/conditions.txt"
cp -- "$ROOT/build/adapted_ftalat" "$ROOT/build/tsc_calibrate" "$ROOT/adapted_ftalat.c" "$ROOT/settling_probe.c" "$ROOT/METHODS-ja.md" "$OUT/"
gcc --version > "$OUT/compiler.txt";sha256sum "$OUT/adapted_ftalat" "$HELPER" > "$OUT/binaries.sha256"
if command -v objdump >/dev/null;then objdump -d "$OUT/adapted_ftalat" > "$OUT/adapted_ftalat.disassembly.txt";fi
bash "$ROOT/production_cpu_preflight.sh" --cpu 2 --out "$OUT/before"
"$OUT/tsc_calibrate" 2 > "$OUT/tsc.csv" 2> "$OUT/tsc.txt"
ticks=$(awk -F= '$1=="tsc_ticks_per_us"{print $2}' "$OUT/tsc.txt");[[ -n $ticks ]] || die 'TSC calibration failed'
printf 'version=9\nmethod=adapted_v9\npaper_equivalent=0\ntrials_per_condition=100\nmethods=%s\n' "${methods[*]}" > "$OUT/settings.txt"
printf 'background_khz=%s\nrt_priority=%s\ncompare_median=%s\n' "$BACKGROUND" "$RT" "${#median_args[@]}" >> "$OUT/settings.txt"
printf 'calibration_warmup_us=200000\ncalibration_blocks=100\ncalibration_block_samples=100\nreturn_deadline_us=100000\nguard_consecutive_blocks=3\nguard_gap_us=100\nfixed_wait_us=5000\nrandom_wait_us=[0,10000)\nbaseline_is_observational=1\n' >> "$OUT/settings.txt"
if ((RT));then printf 'rt_runtime_us=%s\nrt_period_us=%s\n' "$runtime" "$period" >> "$OUT/settings.txt";fi
if ((POST));then echo 'post_detection_us=5000' >> "$OUT/settings.txt";fi
printf 'strategy,direction,state\n' > "$OUT/comparison.csv"
sudo -v
overall=0
for strategy in "${methods[@]}";do
 mkdir -- "$OUT/$strategy"
 for direction in forward reverse;do
  start=2800000;target=1500000;[[ $direction != reverse ]] || { start=1500000;target=2800000; }
  dir=$OUT/$strategy/$direction;mkdir -- "$dir";active_dir=$dir
  printf 'method=adapted_v9\nstrategy=%s\nstart_khz=%s\ntarget_khz=%s\npaper_equivalent=0\n' "$strategy" "$start" "$target" > "$dir/settings.txt"
  child_args=("${median_args[@]}")
  if ((POST));then child_args+=("$dir/post.csv");fi
  rc=0
  sudo -n -- "$HELPER" --cpu 2 --from-khz "$start" --to-khz "$target" --scope all \
   --background-khz "$BACKGROUND" --rt-priority "$RT" --boost-off-all --watch-pid "$$" -- \
   "$OUT/adapted_ftalat" "$strategy" "$start" "$target" "$dir/calibration-samples.csv" "$dir/raw.txt" "$dir/trials.csv" "$BACKGROUND" "${child_args[@]}" > "$dir/probe.csv" 2> "$dir/helper.log" || rc=$?
  cat -- "$dir/helper.log" >&2
  printf '%s\n' "$rc" > "$dir/child-exit-status.txt"
  bash "$ROOT/production_cpu_preflight.sh" --cpu 2 --out "$dir/after" || die 'After snapshot failed'
  grep -qx 'BOOST_RESTORATION errors=0' "$dir/helper.log" && grep -qx 'HELPER_RESTORATION errors=0 child_status=0' "$dir/helper.log" || die 'Restoration/child success is not recorded; stop comparison'
  ((rc==0)) || die 'Measurement child failed; stop comparison'
  grep -qx "SCHEDULING requested_rt_priority=$RT" "$dir/helper.log" &&
   grep -Eq "^MEASUREMENT uid=[1-9][0-9]* euid=[1-9][0-9]* cpu=2 scheduler=$((RT>0)) priority=$RT " "$dir/helper.log" ||
   die 'Requested and observed scheduling do not match'
  grep -qx "ADAPTED_COMPLETE trials=100 strategy=$strategy paper_equivalent=0 probe_rows=566" "$dir/helper.log" || die 'Incomplete pilot'
  grep -qx "ADAPTED_MODE version=9 strategy=$strategy start_khz=$start target_khz=$target trials=100 paper_equivalent=0" "$dir/helper.log" || die 'Wrong pilot mode'
  analysis_rc=0
  python3 -I -B "$ROOT/analyze_adapted.py" "$dir" "$ticks" "$strategy" "$start" "$target" > "$dir/analysis.txt" 2>&1 || analysis_rc=$?
  cat -- "$dir/analysis.txt"
  [[ $analysis_rc == 0 || $analysis_rc == 2 ]] || die 'Malformed/incomplete analysis; stop comparison'
  if ((${#median_args[@]}));then
   python3 -I -B "$ROOT/analyze_median_comparison.py" "$dir" "$ticks" 100 "$start" "$target" ||
    die 'Incomplete median comparison; stop pilot'
  fi
  if ((POST));then
   python3 -I -B "$ROOT/analyze_post.py" "$dir" || die 'Invalid post-detection trace; stop pilot'
  fi
  state=complete;if ((analysis_rc==2));then state=no_samples;overall=2;fi
  printf 'state=%s\nmethod=adapted_v9\npaper_equivalent=0\n' "$state" > "$dir/measurement-status.txt"
  printf '%s,%s,%s\n' "$strategy" "$direction" "$state" >> "$OUT/comparison.csv"
  active_dir=''
 done
done
bash "$ROOT/production_cpu_preflight.sh" --cpu 2 --out "$OUT/after"
state=complete;((overall==0)) || state=no_samples
printf 'state=%s\nmethod=adapted_v9\npaper_equivalent=0\nexit_status=%s\n' "$state" "$overall" > "$OUT/comparison-status.txt"
finalized=1
echo "Comparison finished: $state. Review each condition's acceptance and restoration logs."
exit "$overall"

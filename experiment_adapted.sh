#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later; v9 adapted 100-trial comparison.
set -Eeuo pipefail
export LC_ALL=C
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
HELPER=/usr/local/libexec/ftalat-cpufreq-helper
die(){ echo "ERROR: $*" >&2;exit 1; }
profile=epyc9175f
cpu_count=16
base_mhz=3050
milan_trace=0
matched_trace=0
global_trace=0
allow_global=0
latency=0
trace_trials=10
level_args=()
if [[ ${1:-} == --epyc9175f || ${1:-} == --epyc7373x || ${1:-} == --epyc7443p ]];then
 profile=${1#--}
 if [[ $profile == epyc7443p ]];then cpu_count=24;base_mhz=2850;fi
 shift
 if [[ ${1:-} == --allow-global ]];then allow_global=1;shift;fi
 if [[ ${1:-} != --latency-only* ]];then
  if [[ $profile == epyc9175f ]];then
   global_trace=1
   case "${1:-}:$#" in
    --trace-20ms-check:1) ;;
    --trace-20ms-pilot:2|--trace-20ms:3)
     ((allow_global)) || die 'EPYC 9175F requires --allow-global for all 16 policies and global Boost off' ;;
    *) die 'EPYC 9175F: expected --trace-20ms or --latency-only mode' ;;
   esac
  else
   if [[ ${1:-} == --match-latency ]];then
    [[ $profile == epyc7373x ]] || die '--match-latency requires EPYC 7373X'
    shift
    [[ ${1:-} == --trace-20ms-check || $allow_global == 1 ]] ||
      die '--match-latency changes all policies and global Boost. Use --allow-global before --match-latency in an approved time slot.'
    matched_trace=1
   else
    ((!allow_global)) || die "$profile 20 ms traces only change policy2; omit --allow-global"
   fi
   milan_trace=1
   case "${1:-}:$#" in
    --trace-20ms-check:1) ;;
    --trace-20ms:3) [[ -n $2 ]] || die 'Pilot directory required' ;;
    --trace-20ms:2|--trace-20ms-pilot:2)
     [[ $1 == --trace-20ms-pilot || ( $profile == epyc7373x && $matched_trace == 0 ) ]] || die 'Pilot directory required'
     [[ $1 != --trace-20ms-pilot ]] || trace_trials=2
     set -- "$1" "" "$2" ;;
    *) die "$profile: expected --trace-20ms or --latency-only mode" ;;
   esac
  fi
 fi
fi
# EPYC 7443P latency runs also accept SMT on: CPUs 0-47 online, sibling of
# CPU n is n+24 and every logical CPU keeps its own policy. Other modes and
# models keep one thread per core (SMT off in firmware or nosmt).
threads=1
if [[ $profile == epyc7443p && $(cat /sys/devices/system/cpu/online) == "0-$((2*cpu_count-1))" ]];then threads=2;fi
online_count=$((cpu_count*threads))
sibling2=''
if ((threads==2));then sibling2=$((2+cpu_count));fi
smt_state=off;((threads==1)) || smt_state=on
check_msr_devices(){
 local i
 for ((i=0;i<online_count;i++));do
  [[ -c /dev/cpu/$i/msr ]] || die "Missing /dev/cpu/$i/msr"
 done
}
sweep_preflight(){
 if ((global_trace));then
  python3 -I -B "$ROOT/grid_sweep.py" epyc9175f-trace /sys/devices/system/cpu
  check_msr_devices
  echo 'EPYC 9175F: endpoints_khz=1500000,2800000 scope=all background_khz=1500000 Boost=off during measurement'
 elif ((milan_trace && !matched_trace));then
  local selected
  selected=$(python3 -I -B "$ROOT/grid_sweep.py" "$profile-trace" /sys/devices/system/cpu) || die 'CPU2 preflight failed'
  [[ $selected == "${levels:-$selected}" ]] || die 'CPU2 endpoints changed'
  levels=$selected
  echo "$profile: endpoints_khz=$levels scope=policy2 Boost=unchanged socket=1 cores=$cpu_count SMT=off"
 elif ((latency || matched_trace));then
  local selected
  selected=$(python3 -I -B "$ROOT/grid_sweep.py" "$profile" /sys/devices/system/cpu) || die "$profile preflight failed"
  [[ $selected == "${levels:-$selected}" ]] || die 'Frequency table changed'
  levels=$selected
  if [[ $profile != epyc9175f ]];then level_args=("$levels");fi
  BACKGROUND=${levels%%,*}
  check_msr_devices
  echo "$profile: levels_khz=$levels background_khz=$BACKGROUND scope=all Boost=off during measurement"
  if ((threads==2));then echo "$profile: SMT=on online=0-$((online_count-1)) policies=$online_count CPU2_sibling=CPU$sibling2 sibling_request_khz=$BACKGROUND";fi
 else
  python3 -I -B "$ROOT/grid_sweep.py" preflight /sys/devices/system/cpu
 fi
}
if [[ $# == 1 && ( $1 == --latency-only-check || $milan_trace == 1 || $global_trace == 1 ) ]] ||
   [[ $global_trace == 1 && $1 == --trace-20ms-pilot ]];then
 ((EUID!=0)) || die 'Run without sudo'
 python3 -I -B "$ROOT/cpu_identity.py" "$profile" 2
 if [[ $1 == --latency-only-check ]];then latency=1;fi
 sweep_preflight
 python3 -I -B -c 'import os,sys; a=os.sched_getaffinity(0); sys.exit(0 if 2 in a and a-{2} else 1)'
 (cd "$ROOT" && sha256sum -c --quiet SHA256SUMS)
 if ((global_trace || milan_trace));then
  python3 -I -B "$ROOT/voltage_trace.py" source
 fi
 if [[ $1 == --trace-20ms-pilot ]];then
  bash "$ROOT/experiment_background_low.sh" --check "$2"
  grep -q '^STATIC_CHECK pass=1;' "$2/helper.log" &&
   grep -qx 'MSR_STATIC_CHECK pass=1 reference_khz=4200000' "$2/msr-check.txt" &&
   grep -qx 'BOOST_RESTORATION errors=0' "$2/helper.log" &&
   grep -qx 'HELPER_RESTORATION errors=0 child_status=0' "$2/helper.log" &&
   cmp "$2/before/cpufreq.txt" "$2/after/cpufreq.txt" ||
    die "Static check or restoration failed. See $2/helper.log and $2/msr-check.txt"
 elif [[ $1 == --trace-20ms-check ]];then
  if ((matched_trace));then python3 -I -B "$ROOT/grid_sweep.py" plan trace-20ms "$levels";fi
  echo 'Read-only checks OK. Normal priority, 20 ms per request.'
 else
  python3 -I -B "$ROOT/grid_sweep.py" plan latency-only "${level_args[@]}"
  echo "Read-only checks OK. Requires all $online_count policies and global Boost off during each batch."
 fi
 exit 0
fi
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
SWEEP=0;pilot=''
program=adapted_ftalat
helper_args=()
if [[ ${1:-} == --latency-only* ]];then
 case "$1:$#" in
  --latency-only-pilot:2) set -- "$1" "" "$2" ;;
  --latency-only:3) pilot=$2; [[ -n $pilot ]] || die 'Pilot directory required' ;;
  *) die 'Usage: bash experiment_adapted.sh --epyc9175f|--epyc7373x|--epyc7443p --allow-global --latency-only-pilot NEW_DIRECTORY | --latency-only PASSED_PILOT NEW_DIRECTORY' ;;
 esac
 ((allow_global)) || die "Latency measurements change all $online_count policies and disable global Boost. Use the CPU model option followed by --allow-global in an approved time slot."
 latency=1
 program=latency_only
 helper_args=(--no-cycles)
fi
if [[ ${1:-} == --grid-sweep && $# == 4 ]];then
 pilot=$4
 set -- "$1" "$2" "$3"
elif [[ ${1:-} == --grid-sweep ]];then
 die 'Usage: bash experiment_adapted.sh --grid-sweep PASSED_CHECK NEW_DIRECTORY PASSED_PILOT'
fi
[[ $# == 3 && ( $1 == --compare || $1 == --iqr-stable || $1 == --wait-5ms || $1 == --trace-20ms || $1 == --grid-latency || $1 == --grid-sweep-pilot || $1 == --grid-sweep || $latency == 1 || $milan_trace == 1 ) ]] || {
 echo 'Usage: bash experiment_adapted.sh [--rt-priority 0|99] [--compare-median | --post-5ms] [--background-khz 1500000|2800000] --compare|--iqr-stable|--wait-5ms|--trace-20ms|--grid-latency|--grid-sweep-pilot|--grid-sweep PASSED_CHECK NEW_DIRECTORY [PASSED_PILOT]' >&2;exit 2;
}
if ((POST));then
 [[ $RT == 0 && $BACKGROUND == 1500000 && $1 == --wait-5ms ]] ||
  die '--post-5ms requires EPYC 9175F, RT0, background 1500000 and --wait-5ms'
fi
((EUID!=0)) || die 'Run without sudo; only guardian is privileged.'
methods=(iqr-stable wait-5ms);[[ $1 != --iqr-stable ]] || methods=(iqr-stable);[[ $1 != --wait-5ms ]] || methods=(wait-5ms)
TRACE=0;GRID=0
method=adapted_v9
if [[ $1 == --trace-20ms || $1 == --grid-latency || $1 == --grid-sweep* || $latency == 1 || $milan_trace == 1 ]];then
 [[ $RT == 0 && $BACKGROUND == 1500000 && ${#median_args[@]} == 0 ]] ||
  die 'Trace experiments require normal scheduling, default background and no detector options'
 [[ $(cat /sys/devices/system/cpu/online) == "0-$((online_count-1))" ]] || die "Expected all $online_count CPUs online"
 ((threads==1 || latency)) || die "$profile with SMT on is supported only for latency-only runs"
 python3 -I -B -c 'import os,sys; a=os.sched_getaffinity(0); sys.exit(0 if 2 in a and a-{2} else 1)' ||
  die 'CPU2 and a separate control CPU must be available'
 TRACE=1;methods=("${1#--}");method=request_trace_v1
 if ((milan_trace));then method=${profile}_trace_v1; fi
 if ((matched_trace));then method=epyc7373x_matched_trace_v1;fi
 if [[ $1 == --grid-latency ]];then GRID=1;method=grid_latency_v1;fi
 if [[ $1 == --grid-sweep* ]];then GRID=1;SWEEP=1;method=grid_sweep_v1;fi
 if ((latency));then SWEEP=1;method=latency_only_v1;fi
fi
python3 -I -B "$ROOT/cpu_identity.py" "$profile" 2
if ((SWEEP || milan_trace || global_trace));then
 sweep_preflight
fi
bash "$ROOT/plot_results.sh" --check
[[ $(readlink -f /sys/devices/system/cpu/cpu2/cpufreq) == /sys/devices/system/cpu/cpufreq/policy2 ]] || die 'CPU2 policy changed'
for attr in related_cpus affected_cpus;do [[ $(cat "/sys/devices/system/cpu/cpufreq/policy2/$attr") == 2 ]] || die 'CPU2 topology changed';done
# With nosmt, ACPI _PSD still lists the disabled SMT sibling (EPYC 7443P: "2 26").
# With SMT on, that sibling is online and has its own policy (background request).
read -ra domain < /sys/devices/system/cpu/cpufreq/policy2/freqdomain_cpus || die 'CPU2 topology changed'
[[ " ${domain[*]} " == *' 2 '* ]] || die 'CPU2 topology changed'
for c in "${domain[@]}";do
 [[ $c == 2 || ( -n $sibling2 && $c == "$sibling2" ) ]] || [[ $c =~ ^[0-9]+$ && $(cat "/sys/devices/system/cpu/cpu$c/online" 2>/dev/null) == 0 ]] || die 'CPU2 shares its frequency domain with an online CPU'
done
[[ $(cat /sys/devices/system/cpu/cpu2/topology/thread_siblings_list) == "2${sibling2:+,$sibling2}" ]] || die 'SMT topology changed'
if ((RT));then
 [[ $BACKGROUND == 1500000 ]] || die 'FIFO pilot requires EPYC 9175F with 1.5 GHz background'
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
if ((latency));then
 bash "$ROOT/build_adapted_ftalat.sh" --latency-only
else
 bash "$ROOT/build_adapted_ftalat.sh"
fi
mkdir -m 0700 -- "$3";OUT=$(cd -- "$3" && pwd -P)
finalized=0;active_dir=''
on_exit(){ local rc=$?;if ((!finalized));then
 printf 'state=failed\nmethod=%s\npaper_equivalent=0\nexit_status=%s\n' "$method" "$rc" > "$OUT/comparison-status.txt"
 if [[ -n $active_dir ]];then printf 'state=failed\nmethod=%s\npaper_equivalent=0\n' "$method" > "$active_dir/measurement-status.txt";fi
fi; }
trap on_exit EXIT
(cd -- "$ROOT" && sha256sum -c SHA256SUMS) > "$OUT/source-checksums.txt"
{ uname -r;cat /proc/sys/kernel/random/boot_id;sha256sum "$HELPER" "$ROOT/SHA256SUMS"; } > "$OUT/identity.txt"
if ((milan_trace));then
 printf 'cpu_profile=%s\nmethod=%s\n' "$profile" "$method" >> "$OUT/identity.txt"
 if ((matched_trace));then
  printf 'levels_khz=%s\n' "$levels" >> "$OUT/identity.txt"
  cp -- "$ROOT/grid_latency.py" "$OUT/"
 else
  printf 'endpoints_khz=%s\n' "$levels" >> "$OUT/identity.txt"
 fi
 cp -- "$ROOT/build/adapted_ftalat" "$ROOT/build/tsc_calibrate" "$ROOT/adapted_ftalat.c" "$ROOT/settling_probe.c" "$ROOT/grid_sweep.py" "$ROOT/plot_results.py" "$OUT/"
elif ((latency));then
 printf 'cpu_profile=%s\nlevels_khz=%s\nonline_cpus=0-%s\nsmt=%s\n' "$profile" "$levels" "$((online_count-1))" "$smt_state" >> "$OUT/identity.txt"
 # TSC-only mode checks both stationary endpoints inside each guarded batch.
 cp -- "$ROOT/build/latency_only" "$ROOT/latency_only.c" "$ROOT/settling_probe.c" "$ROOT/plot_results.py" "$ROOT/grid_latency.py" "$ROOT/EPYC-LATENCY-ja.md" "$OUT/"
else
 # Match the RT0 static check separately from the actual pilot settings.
 printf 'protocol=background-low-v1\ncpu=2\nscope=all\nbackground_khz=%s\nsequence=2800000,1500000,2800000\nboost=off\nrt_priority=0\n' "$BACKGROUND" > "$OUT/check-conditions.txt"
 [[ $(cat "$2/exit-status.txt") == 0 ]] && grep -q '^STATIC_CHECK pass=1;' "$2/helper.log" && \
  grep -qx 'MSR_STATIC_CHECK pass=1 reference_khz=4200000' "$2/msr-check.txt" && \
  grep -qx 'BOOST_RESTORATION errors=0' "$2/helper.log" && grep -q 'HELPER_RESTORATION errors=0' "$2/helper.log" && \
  cmp -s "$2/identity.txt" "$OUT/identity.txt" && cmp -s "$2/conditions.txt" "$OUT/check-conditions.txt" || die 'Matching successful check from this v9 source/boot required'
 sed "s/^rt_priority=0$/rt_priority=$RT/" "$OUT/check-conditions.txt" > "$OUT/conditions.txt"
 cp -- "$ROOT/build/adapted_ftalat" "$ROOT/build/tsc_calibrate" "$ROOT/adapted_ftalat.c" "$ROOT/settling_probe.c" "$ROOT/METHODS-ja.md" "$OUT/"
fi
gcc --version > "$OUT/compiler.txt";sha256sum "$OUT/$program" "$HELPER" > "$OUT/binaries.sha256"
if ((!latency)) && command -v objdump >/dev/null;then objdump -d "$OUT/adapted_ftalat" > "$OUT/adapted_ftalat.disassembly.txt";fi
bash "$ROOT/production_cpu_preflight.sh" --cpu 2 --out "$OUT/before"
record_voltage=0
if [[ $1 == --trace-20ms || $1 == --trace-20ms-pilot ]];then
 record_voltage=1
 cp -- "$ROOT/EPYC-20MS-ja.md" "$ROOT/voltage_trace.py" "$OUT/"
 python3 -I -B "$ROOT/voltage_trace.py" source > "$OUT/voltage-source.json"
 cat "$OUT/voltage-source.json"
fi
trace_plan(){
 if ((matched_trace));then
  python3 -I -B "$ROOT/grid_sweep.py" plan "$1" "$levels"
 else
  local low=${levels%%,*} high=${levels##*,} n=10
  if [[ $1 == trace-20ms-pilot ]];then n=2;fi
  printf '0 %s %s %s\n' "$high" "$low" "$n" "$low" "$high" "$n"
 fi
}
trace_direction(){
 if ((matched_trace));then echo "$(($1/1000))-to-$(($2/1000))"
 elif (($1>$2));then echo forward
 else echo reverse;fi
}
if ((milan_trace)) && [[ -n $2 ]];then
 cmp -s "$2/identity.txt" "$OUT/identity.txt" &&
  cmp -s "$2/voltage-source.json" "$OUT/voltage-source.json" &&
  cmp -s "$2/before/cpufreq.txt" "$2/after/cpufreq.txt" &&
  cmp -s "$2/after/cpufreq.txt" "$OUT/before/cpufreq.txt" &&
  grep -qx 'state=complete' "$2/comparison-status.txt" &&
  grep -qx "method=$method" "$2/comparison-status.txt" ||
   die "A completed $profile pilot from this source, boot and CPU configuration is required"
 trace_plan trace-20ms-pilot > "$OUT/pilot-plan.txt"
 while read -r batch start target n;do
  direction=$(trace_direction "$start" "$target")
  previous=$2/trace-20ms-pilot/$direction
  if ((matched_trace));then
   grep -qx "levels_khz=$levels" "$previous/settings.txt" &&
    grep -q '^HELPER .* scope=all policies=16 ' "$previous/helper.log" &&
    grep -q '^MEASUREMENT .* fd_cycles=4$' "$previous/helper.log" &&
    grep -qx 'BOOST_RESTORATION errors=0' "$previous/helper.log" ||
     die "Invalid frequency plan or Boost restoration: $previous"
  fi
  grep -qx 'strategy=trace-20ms-pilot' "$previous/settings.txt" &&
   grep -qx "method=$method" "$previous/settings.txt" &&
   grep -qx "start_khz=$start" "$previous/settings.txt" &&
   grep -qx "target_khz=$target" "$previous/settings.txt" &&
   grep -qx 'state=complete' "$previous/measurement-status.txt" &&
   grep -qx "TRACE_COMPLETE trials=2 start_khz=$start target_khz=$target duration_us=20000" "$previous/helper.log" &&
   grep -qx 'HELPER_RESTORATION errors=0 child_status=0' "$previous/helper.log" &&
   cmp -s "$previous/after/cpufreq.txt" "$OUT/before/cpufreq.txt" &&
   cmp -s "$previous/voltage-source.json" "$OUT/voltage-source.json" &&
   python3 -I -B "$ROOT/plot_results.py" --validate "$previous" ||
    die "Incomplete $profile pilot or restoration failure: $previous"
  python3 -I -B "$ROOT/voltage_trace.py" verify "$previous"
 done < "$OUT/pilot-plan.txt"
fi
if ((latency));then
 "$ROOT/build/tsc_calibrate" 2 > /dev/null 2> "$OUT/tsc.txt"
else
 "$OUT/tsc_calibrate" 2 > "$OUT/tsc.csv" 2> "$OUT/tsc.txt"
fi
ticks=$(awk -F= '$1=="tsc_ticks_per_us"{print $2}' "$OUT/tsc.txt");[[ -n $ticks ]] || die 'TSC calibration failed'
duration=20000;warmup=30000;total=10;window_key=trace_us
if ((latency));then window_key=timeout_us;fi
if ((TRACE));then
 rate_ns=4.2
 if [[ $profile != epyc9175f ]];then
  rate_ns=$(awk -v t="$ticks" -v b="$base_mhz" 'BEGIN{if(!(t>=b*.98 && t<=b*1.02))exit 1;printf "%.9f",t/1000}') || die "Expected $base_mhz ticks/us within 2%"
 else
  awk -v t="$ticks" 'BEGIN{exit !(t>=4179 && t<=4221)}' || die 'Expected TSC rate 4200 ticks/us within 0.5%'
 fi
 if ((SWEEP));then
  duration=40000;warmup=40000
  cp -- "$ROOT/grid_sweep.py" "$OUT/"
  if ((!latency));then cp -- "$ROOT/EPYC9175F-SWEEP-ja.md" "$OUT/";fi
  if [[ $1 == --grid-sweep || $1 == --latency-only ]];then
   cmp -s "$OUT/identity.txt" "$pilot/identity.txt" &&
    cmp -s "$OUT/before/cpufreq.txt" "$pilot/after/cpufreq.txt" &&
    python3 -I -B "$ROOT/grid_sweep.py" pilot "$pilot" "$method" ||
     die 'Successful pilot from matching source, boot and CPU settings required'
  fi
  python3 -I -B "$ROOT/grid_sweep.py" plan "${1#--}" "${level_args[@]}" > "$OUT/plan.txt"
  # Plan column four gives the number of trials in each direction.
  total=$(awk 'NR==1{n=$4} NF!=4 || $4!=n || n<=0{exit 1} END{if(NR!=6)exit 1;print n}' "$OUT/plan.txt") || die 'Invalid sweep plan'
  printf 'strategy=%s\n' "${1#--}" > "$OUT/settings.txt"
  if ((latency));then
   printf 'cpu_profile=%s\nlevels_khz=%s\nscope=all\nboost=off\nonline_cpus=0-%s\nsmt=%s\n' "$profile" "$levels" "$((online_count-1))" "$smt_state" >> "$OUT/settings.txt"
  fi
  if [[ $profile != epyc9175f ]];then
   printf 'quantum=observed_only\nband_reference_mhz=100\n' >> "$OUT/settings.txt"
  else
   printf 'expected_q=42\ntimebase_mhz=100\n' >> "$OUT/settings.txt"
  fi
 fi
 if ((matched_trace));then
  total=$trace_trials;warmup=40000
  printf 'cpu_profile=%s\nlevels_khz=%s\nscope=all\nboost=off\nbackground_khz=%s\nextra_wait_us=[0,1000)\n' "$profile" "$levels" "$BACKGROUND" > "$OUT/settings.txt"
 elif ((milan_trace));then
  total=$trace_trials
  printf 'cpu_profile=%s\nendpoints_khz=%s\nscope=policy2\nboost=unchanged\nbackground=unchanged\n' "$profile" "$levels" > "$OUT/settings.txt"
 else
  printf 'background_khz=%s\n' "$BACKGROUND" >> "$OUT/settings.txt"
 fi
 printf 'method=%s\npaper_equivalent=0\ntrials_per_condition=%s\nrt_priority=0\nwarmup_us=%s\nblock_samples=100\nbaseline_blocks=5\nzero=write_done\n%s=%s\ntsc_ticks_per_ns=%s\n' "$method" "$total" "$warmup" "$window_key" "$duration" "$rate_ns" >> "$OUT/settings.txt"
 if ((GRID));then
  cp -- "$ROOT/grid_latency.py" "$ROOT/plot_results.py" "$ROOT/EPYC9175F-GRID-ja.md" "$OUT/"
 fi
 if ((GRID || latency));then
  printf 'step_mhz=100\ncalibration_warmup_us=200000\nfixed_blocks_per_frequency=100\nextra_wait_us=[0,1000)\n' >> "$OUT/settings.txt"
 fi
 if ((!latency && !milan_trace));then
  cmp "$2/before/cpufreq.txt" "$2/after/cpufreq.txt" && cmp "$2/after/cpufreq.txt" "$OUT/before/cpufreq.txt" || die 'Static check restoration or CPU configuration mismatch'
 fi
else
 printf 'version=9\nmethod=%s\npaper_equivalent=0\ntrials_per_condition=100\nmethods=%s\n' "$method" "${methods[*]}" > "$OUT/settings.txt"
 printf 'background_khz=%s\nrt_priority=%s\ncompare_median=%s\n' "$BACKGROUND" "$RT" "${#median_args[@]}" >> "$OUT/settings.txt"
 printf 'calibration_warmup_us=200000\ncalibration_blocks=100\ncalibration_block_samples=100\nreturn_deadline_us=100000\nguard_consecutive_blocks=3\nguard_gap_us=100\nfixed_wait_us=5000\nrandom_wait_us=[0,10000)\nbaseline_is_observational=1\n' >> "$OUT/settings.txt"
 if ((RT));then printf 'rt_runtime_us=%s\nrt_period_us=%s\n' "$runtime" "$period" >> "$OUT/settings.txt";fi
 if ((POST));then echo 'post_detection_us=5000' >> "$OUT/settings.txt";fi
fi
printf 'strategy,direction,state\n' > "$OUT/comparison.csv"
if ((milan_trace && !matched_trace));then
 scope_args=(--scope policy --cycles-times)
else
 scope_args=(--scope all --background-khz "$BACKGROUND" --boost-off-all)
 if ((matched_trace));then scope_args+=(--cycles-times);fi
fi
sudo -v
overall=0;deadline=$((SECONDS+1800))
for strategy in "${methods[@]}";do
 if ((SWEEP));then
  mapfile -t tasks < "$OUT/plan.txt"
 else
  mkdir -- "$OUT/$strategy"
  if ((milan_trace));then
   trace_plan "$strategy" > "$OUT/plan.txt"
   mapfile -t tasks < "$OUT/plan.txt"
   if ((matched_trace));then [[ ${#tasks[@]} == 6 ]] || die 'Expected six trace directions';fi
  else
   tasks=("0 2800000 1500000 $trace_trials" "0 1500000 2800000 $trace_trials")
  fi
 fi
 for task in "${tasks[@]}";do
  read -r batch start target n <<< "$task"
  direction=$(trace_direction "$start" "$target")
  dir=$OUT/$strategy/$direction
  if ((milan_trace || global_trace));then
   ((SECONDS<deadline)) || die 'Time budget exhausted before next direction'
   sweep_preflight
  fi
  if ((SWEEP));then
   ((SECONDS<deadline)) || die 'Sweep time budget exhausted before next batch'
   direction="$((start/1000))-to-$((target/1000))/batch-$batch"
   dir=$OUT/$direction
   mkdir -p -- "${dir%/*}"
   sweep_preflight
   printf 'Starting %s (%s trials)\n' "$direction" "$n"
  fi
  mkdir -- "$dir";active_dir=$dir
  printf 'method=%s\nstrategy=%s\nstart_khz=%s\ntarget_khz=%s\npaper_equivalent=0\n' "$method" "$strategy" "$start" "$target" > "$dir/settings.txt"
  child_args=("$strategy" "$start" "$target")
  if ((milan_trace));then
   printf 'cpu_profile=%s\ntrials=%s\ntsc_ticks_per_ns=%s\n' "$profile" "$n" "$rate_ns" >> "$dir/settings.txt"
   child_args+=("$profile")
   if ((matched_trace));then
    printf 'levels_khz=%s\n' "$levels" >> "$dir/settings.txt"
    child_args+=("$levels")
   fi
  elif ((latency));then
   printf 'cpu_profile=%s\nlevels_khz=%s\n' "$profile" "$levels" >> "$dir/settings.txt"
   if [[ $profile != epyc9175f ]];then child_args+=("$profile" "$levels" "$ticks");fi
   if ((threads==2));then child_args+=(smt);fi
  fi
  if ((GRID));then child_args+=("$dir/grid-control.csv");fi
  if ((SWEEP));then
   if ((GRID));then child_args+=("$batch");fi
   printf 'batch=%s\ntrials=%s\n' "$batch" "$n" >> "$dir/settings.txt"
  fi
  if ((!TRACE));then
   child_args+=("$dir/calibration-samples.csv" "$dir/raw.txt" "$dir/trials.csv" "$BACKGROUND" "${median_args[@]}")
  fi
  if ((POST));then child_args+=("$dir/post.csv");fi
  rc=0
  raw=probe.csv
  if ((latency));then raw=latency.csv;fi
  monitor=()
  if ((record_voltage));then
   cp -- "$OUT/voltage-source.json" "$dir/"
   monitor=(python3 -I -B "$ROOT/voltage_trace.py" capture "$dir")
  fi
  "${monitor[@]}" sudo -n -- "$HELPER" "${helper_args[@]}" --cpu 2 --from-khz "$start" --to-khz "$target" "${scope_args[@]}" \
   --rt-priority "$RT" --watch-pid "$$" -- \
   "$OUT/$program" "${child_args[@]}" > "$dir/$raw" 2> "$dir/helper.log" || rc=$?
  cat -- "$dir/helper.log" >&2
  printf '%s\n' "$rc" > "$dir/child-exit-status.txt"
  bash "$ROOT/production_cpu_preflight.sh" --cpu 2 --out "$dir/after" || die 'After snapshot failed'
  grep -qx 'HELPER_RESTORATION errors=0 child_status=0' "$dir/helper.log" || die 'Restoration/child success is not recorded; stop comparison. See helper.log for Recovery needed and --recover PID'
  if ((matched_trace));then
   grep -q '^HELPER .* scope=all policies=16 ' "$dir/helper.log" &&
    grep -qx 'BOOST_RESTORATION errors=0' "$dir/helper.log" &&
    grep -q '^MEASUREMENT .* fd_cycles=4$' "$dir/helper.log" ||
    die 'Unexpected matched scope, PMU or Boost restoration'
  elif ((milan_trace));then
   grep -q '^HELPER .* scope=policy policies=1 ' "$dir/helper.log" && grep -q '^MEASUREMENT .* fd_cycles=4$' "$dir/helper.log" || die 'Unexpected CPU policy scope or counter'
  else
   grep -qx 'BOOST_RESTORATION errors=0' "$dir/helper.log" || die 'Boost restoration failed. See helper.log for Recovery needed and --recover PID'
  fi
  ((rc==0)) || die 'Measurement child failed; stop comparison'
  grep -qx "SCHEDULING requested_rt_priority=$RT" "$dir/helper.log" &&
   grep -Eq "^MEASUREMENT uid=[1-9][0-9]* euid=[1-9][0-9]* cpu=2 scheduler=$((RT>0)) priority=$RT " "$dir/helper.log" ||
   die 'Requested and observed scheduling do not match'
  if ((TRACE));then
   cmp "$OUT/before/cpufreq.txt" "$dir/after/cpufreq.txt" || die "Restoration mismatch; stop and compare $OUT/before and $dir/after"
   if ((latency));then
    grep -q '^MEASUREMENT .* fd_cycles=none$' "$dir/helper.log" &&
     grep -qx "LATENCY_COMPLETE trials=$n start_khz=$start target_khz=$target" "$dir/helper.log" || die 'Incomplete latency-only batch'
   else
    grep -qx "TRACE_COMPLETE trials=$n start_khz=$start target_khz=$target duration_us=$duration" "$dir/helper.log" || die 'Incomplete request trace'
   fi
   state=complete
   if ((SWEEP));then
    python3 -I -B "$ROOT/grid_sweep.py" batch "$dir" || die 'Invalid sweep data or no accepted trials in batch. Check controls and restoration before continuing'
   elif ((GRID));then
    analysis_rc=0
    python3 -I -B "$ROOT/grid_latency.py" "$dir" || analysis_rc=$?
    if ((analysis_rc==2));then state=no_samples;overall=2
    elif ((analysis_rc));then die 'Invalid controls or request trace; stop comparison';fi
   else
    bash "$ROOT/plot_results.sh" --offline --validate "$dir"
    if ((record_voltage));then python3 -I -B "$ROOT/voltage_trace.py" analyze "$dir";fi
   fi
   printf 'state=%s\nmethod=%s\npaper_equivalent=0\n' "$state" "$method" > "$dir/measurement-status.txt"
   printf '%s,%s,%s\n' "$strategy" "$direction" "$state" >> "$OUT/comparison.csv"
   active_dir=''
   continue
  fi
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
  printf 'state=%s\nmethod=%s\npaper_equivalent=0\n' "$state" "$method" > "$dir/measurement-status.txt"
  printf '%s,%s,%s\n' "$strategy" "$direction" "$state" >> "$OUT/comparison.csv"
  active_dir=''
 done
done
bash "$ROOT/production_cpu_preflight.sh" --cpu 2 --out "$OUT/after"
if ((SWEEP || milan_trace || global_trace));then
 cmp "$OUT/before/cpufreq.txt" "$OUT/after/cpufreq.txt" || die 'Final restoration mismatch'
fi
state=complete;((overall==0)) || state=no_samples
printf 'state=%s\nmethod=%s\npaper_equivalent=0\nexit_status=%s\n' "$state" "$method" "$overall" > "$OUT/comparison-status.txt"
finalized=1
bash "$ROOT/plot_results.sh" --offline "$OUT" || die "Plot failed; keep data and retry bash plot_results.sh '$OUT'"
echo "Comparison finished: $state. Review each condition's acceptance and restoration logs."
exit "$overall"

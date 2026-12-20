#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -Eeuo pipefail
export LC_ALL=C
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
HELPER=/usr/local/libexec/ftalat-cpufreq-helper
CPU='' FROM='' TO='' SAMPLES=100 WAIT_MIN=0 WAIT_MAX=10000 RT=0 WALL=3600 SCOPE=core OUT=''
AMD_TOOLS=0
RUN=0 BUILD=0 INSTALL=0 TEST=0 ALL=0
BOOST_OFF_ALL=0
BACKGROUND=''
TRIAL_DIAG=0
CAL_WARMUP_US=0 CAL_SAMPLES=0
FIXED_CONTROL=0 FIXED_TIMESTAMPS=0
COMPARE_MEDIAN=0
usage(){ cat <<'HELP'
Usage: bash run_ftalat.sh [options]   (do NOT prefix with sudo)
  --run                  Measure using the installed privilege-separated guardian
  --cpu N                Logical CPU (default: first allowed CPU)
  --from-khz N --to-khz N Frequencies within existing policy limits
  --samples N            Trials per directed pair (default: 100; paper: 100000)
  --min-wait-us N         Minimum random active wait (default: 0)
  --max-wait-us N         Exclusive maximum random active wait (default: 10000)
  --scope core|all        Modified policies (default: target physical core)
  --boost-off-all         Temporarily disable Boost on ALL active policies; restore each saved value
  --background-khz N      Other policies' request (requires --scope all; bounds are preserved)
  --trial-diagnostics    Diagnostic build: buffer rejection details, print after trials (first 256 rows)
  --calibration-warmup-us N  Run the measured loop after each calibration frequency check (0..1000000; default 0)
  --calibration-samples   Save ordered calibration samples to calibration-samples.csv
  --compare-median       Compare author CI and block medians on the same 2..100000 transition trials
  --fixed-control         Hold --to-khz and compare calibration with --samples blocks (2..1000);
                          distinct --from-khz is only checked for helper compatibility
  --fixed-timestamps      In fixed control, capture TSC after each loop (extra sampling overhead)
  --rt-priority N        0 = normal scheduling (default); 1..99 = explicit SCHED_FIFO
  --wall-seconds N        Per-pair process time limit (default: 3600)
  --all                  Every ordered pair within the target policy limits
  --out NEW_DIRECTORY    Result directory
  --transition-tools     Alias of --amd-tools for Intel and AMD transitions
  --amd-tools            Limit --build-only or --install-helper to the guardian and TSC tool
  --build-only           Compile as the regular user
  --install-helper       Compare the build; sudo install only if different or missing
  --self-test            Compile and run tests with no CPUFreq changes
Continuous-range drivers without a table need BOTH --from-khz and --to-khz.
Modes without userspace/scaling_setspeed are unsupported; no automatic mode switch.
No operation flag: save a read-only server snapshot.
HELP
}
die(){ printf 'ERROR: %s\n' "$*" >&2;exit 1; }
while (($#));do
 case "$1" in
  --run)RUN=1;shift;; --all)ALL=1;shift;; --build-only)BUILD=1;shift;; --install-helper)INSTALL=1;shift;; --self-test)TEST=1;shift;;
  --amd-tools|--transition-tools)AMD_TOOLS=1;shift;;
  --boost-off-all)BOOST_OFF_ALL=1;shift;;
  --trial-diagnostics)TRIAL_DIAG=1;shift;;
  --calibration-samples)CAL_SAMPLES=1;shift;;
  --compare-median)COMPARE_MEDIAN=1;shift;;
  --fixed-control)FIXED_CONTROL=1;shift;;
  --fixed-timestamps)FIXED_TIMESTAMPS=1;shift;;
  --cpu|--from-khz|--to-khz|--samples|--min-wait-us|--max-wait-us|--scope|--rt-priority|--wall-seconds|--out|--background-khz|--calibration-warmup-us)
   (($#>=2))||die "Missing value: $1"
   case "$1" in
    --cpu)CPU=$2;;--from-khz)FROM=$2;;--to-khz)TO=$2;;--samples)SAMPLES=$2;;--min-wait-us)WAIT_MIN=$2;;--max-wait-us)WAIT_MAX=$2;;
    --calibration-warmup-us)CAL_WARMUP_US=$2;;
    --scope)SCOPE=$2;;--rt-priority)RT=$2;;--wall-seconds)WALL=$2;;--out)OUT=$2;;
    --background-khz)BACKGROUND=$2;;
   esac;shift 2;;
  --help|-h)usage;exit 0;;*)die "Unknown option: $1";;
 esac
done
[[ $(uname -s) == Linux && $(uname -m) == x86_64 ]]||die 'Linux x86-64 required'
((EUID!=0))||die 'Run this script without sudo.'
for n in "$CPU" "$FROM" "$TO" "$BACKGROUND";do [[ -z $n || ( $n =~ ^(0|[1-9][0-9]*)$ && ${#n} -le 9 ) ]]||die 'CPU/frequency must be an integer';done
for n in "$SAMPLES" "$WAIT_MIN" "$WAIT_MAX" "$RT" "$WALL" "$CAL_WARMUP_US";do [[ $n =~ ^(0|[1-9][0-9]*)$ && ${#n} -le 9 ]]||die 'Invalid integer option';done
((SAMPLES>=2 && SAMPLES<=1000000 && WAIT_MIN<WAIT_MAX && WAIT_MAX<=1000000 && RT<=99 && CAL_WARMUP_US<=1000000 && WALL>=1 && WALL<=86400))||die 'Numeric option out of range'
[[ $SCOPE == core || $SCOPE == all ]]||die 'Invalid scope'
[[ -z $BACKGROUND || ( $SCOPE == all && $BACKGROUND != 0 ) ]]||die '--background-khz requires --scope all and a positive frequency'
((!ALL))||[[ -z $FROM && -z $TO ]]||die '--all cannot be combined with explicit frequency arguments'
((!FIXED_TIMESTAMPS || FIXED_CONTROL))||die '--fixed-timestamps requires --fixed-control'
if ((FIXED_CONTROL));then
 ((RUN && !ALL && !BUILD && !INSTALL && !TEST && !CAL_SAMPLES && !TRIAL_DIAG && SAMPLES<=1000)) &&
  [[ -n $FROM && -n $TO ]] || die '--fixed-control needs --run, explicit distinct frequencies and at most 1000 blocks; omit transition diagnostics'
fi
if ((COMPARE_MEDIAN));then
 ((RUN && !ALL && !FIXED_CONTROL && !BUILD && !TEST && !INSTALL && SAMPLES>=2 && SAMPLES<=100000)) &&
  [[ -n $FROM && -n $TO ]] || die '--compare-median needs --run, an explicit directed pair and 2..100000 trials'
 command -v python3 >/dev/null || die 'python3 is required for --compare-median'
 CAL_SAMPLES=1
 TRIAL_DIAG=1
fi
if ((AMD_TOOLS && (RUN || TEST || !(BUILD || INSTALL))));then
 die '--amd-tools requires --build-only or --install-helper without --run or --self-test'
fi
build(){
 command -v gcc >/dev/null||die 'gcc required'
 mkdir -p -- "$ROOT/build"
 gcc -std=c11 -O2 -Wall -Wextra -Werror "$ROOT/ftalat_cpufreq_helper.c" -o "$ROOT/build/ftalat_cpufreq_helper"
 gcc -O2 -Wall -Wextra "$ROOT/tsc_calibrate.c" -o "$ROOT/build/tsc_calibrate"
 if ((!AMD_TOOLS));then
  gcc -std=gnu11 -fgnu89-inline -O3 -g -march=native -Wall -Wextra \
   -DNB_WAIT_RANDOM -DNB_WAIT_MIN_US="$WAIT_MIN" -DNB_WAIT_US="$WAIT_MAX" -DNB_REPORT_TIMES="$SAMPLES" -DFTALAT_WALL_SECONDS="$WALL" -DFTALAT_TRIAL_DIAGNOSTICS="$TRIAL_DIAG" \
   -DFTALAT_CAL_WARMUP_US="$CAL_WARMUP_US" -DFTALAT_CAL_SAMPLES="$CAL_SAMPLES" \
   -DFTALAT_FIXED_CONTROL="$FIXED_CONTROL" -DFTALAT_FIXED_TIMESTAMPS="$FIXED_TIMESTAMPS" -DFTALAT_COMPARE_MEDIAN="$COMPARE_MEDIAN" \
   "$ROOT/patched/main.c" "$ROOT/patched/CoreRelation.c" "$ROOT/patched/FreqGetter.c" "$ROOT/patched/FreqSetter.c" \
   "$ROOT/patched/measure.c" "$ROOT/patched/utils.c" "$ROOT/patched/ConfInterval.c" "$ROOT/patched/portability.c" \
   -o "$ROOT/build/ftalat" -lm -pthread 2> "$ROOT/build/ftalat-build.log" || { cat "$ROOT/build/ftalat-build.log" >&2;return 1; }
  gcc -std=c11 -O2 -Wall -Wextra -Werror -pthread "$ROOT/intel_response.c" -o "$ROOT/build/intel_response"
  gcc -std=c11 -O2 -Wall -Wextra -Werror -pthread "$ROOT/intel_tsc.c" -o "$ROOT/build/intel_tsc"
 fi
 "$ROOT/build/ftalat_cpufreq_helper" --self-test
}
trusted_path(){
 local p mode
 for p in / /usr /usr/local /usr/local/libexec;do
  if [[ ! -e $p && $p == /usr/local/libexec ]];then continue;fi
  [[ -d $p && ! -L $p && $(stat -c %u "$p") == 0 ]]||die "Untrusted install directory: $p"
  mode=$(stat -c %a "$p");(( (8#$mode&0022)==0 ))||die "Writable install directory: $p"
 done
}
check_helper_idle(){
 if compgen -G '/run/vb-cpufreq-*.state' >/dev/null;then
  die 'Active measurement or pending recovery. Resolve it before installing the helper.'
 fi
}
install_helper_if_needed(){
 local built="$ROOT/build/ftalat_cpufreq_helper" mode backup=''
 trusted_path
 [[ ! -L $HELPER ]] || die 'Refusing a symlink at the helper path'
 if [[ -e $HELPER ]];then
  [[ -f $HELPER && -r $HELPER && $(stat -c %u "$HELPER") == 0 ]] || die 'Untrusted or unreadable installed helper'
  mode=$(stat -c %a "$HELPER")
  (( (8#$mode&06022)==0 )) || die 'Unsafe installed helper permissions'
  if cmp -s -- "$built" "$HELPER";then
   [[ -x $HELPER ]] || die 'Matching helper is not executable'
   echo 'Installed helper matches the build. Skipping installation.'
   return 0
  else
   [[ $? == 1 ]] || die 'Cannot compare installed helper'
  fi
  echo 'Installed helper differs from the build. Backing up and updating it.'
 else
  echo 'Helper is missing. Installing it now.'
 fi
 check_helper_idle
 if [[ -e $HELPER ]];then
  backup=$(mktemp -d "$ROOT/build/helper-backup.XXXXXXXX")
  cp -- "$HELPER" "$backup/ftalat-cpufreq-helper"
  cmp -s -- "$HELPER" "$backup/ftalat-cpufreq-helper" || die 'Helper backup verification failed'
  (cd "$backup" && sha256sum ftalat-cpufreq-helper > SHA256SUMS && cat SHA256SUMS)
  printf 'Previous helper saved in build/%s/\n' "${backup##*/}"
 fi
 sudo -v
 # A password prompt may have left time for another job or update to start.
 check_helper_idle
 if [[ -n $backup ]];then
  [[ ! -L $HELPER && -f $HELPER ]] && cmp -s -- "$HELPER" "$backup/ftalat-cpufreq-helper" ||
   die 'Installed helper changed during setup'
 else
  [[ ! -e $HELPER && ! -L $HELPER ]] || die 'Helper appeared during setup'
 fi
 # Read the home/NFS source as the caller. Root reads an anonymous pipe only.
 cat -- "$built" | sudo -- /usr/bin/install -D -o root -g root -m 0755 -- /dev/stdin "$HELPER"
 [[ -f $HELPER && ! -L $HELPER && -x $HELPER && $(stat -c %u:%g:%a "$HELPER") == 0:0:755 ]] ||
  die 'Unexpected installed helper ownership or permissions'
 cmp -s -- "$built" "$HELPER" || die 'Installed helper bytes differ from the local build'
 echo 'Verified the installed helper against the build.'
}
if ((BUILD||INSTALL||TEST));then
 build
 if ((TEST));then bash "$ROOT/tests/test.sh";fi
 if ((INSTALL));then install_helper_if_needed;fi
 exit 0
fi
allowed=$(awk '/^Cpus_allowed_list:/ {print $2}' /proc/self/status)
CPU=${CPU:-${allowed%%[-,]*}}
if ((!RUN));then
 args=(--cpu "$CPU");[[ -z $OUT ]]||args+=(--out "$OUT")
 exec bash "$ROOT/production_cpu_preflight.sh" "${args[@]}"
fi
for flag in rdtscp constant_tsc nonstop_tsc;do grep -qw "$flag" /proc/cpuinfo||die "Missing CPU flag $flag; TSC-based comparison requires review";done
POLICY=$(readlink -f "/sys/devices/system/cpu/cpu$CPU/cpufreq")
[[ -d $POLICY ]]||die 'CPUFreq interface unavailable'
grep -qw userspace "$POLICY/scaling_available_governors" || die 'userspace governor unavailable: cannot reproduce the author request path. No driver/mode is switched automatically.'
[[ -e $POLICY/scaling_setspeed ]] || die 'scaling_setspeed interface unavailable'
LOW=$(cat "$POLICY/scaling_min_freq");HIGH=$(cat "$POLICY/scaling_max_freq")
[[ $LOW =~ ^[0-9]+$ && $HIGH =~ ^[0-9]+$ ]] && ((LOW>0 && HIGH>=LOW)) || die 'Invalid policy bounds'
FREQS=()
if [[ -e $POLICY/scaling_available_frequencies ]];then
 [[ -r $POLICY/scaling_available_frequencies ]] || die 'Cannot read frequency table'
 table=$(cat "$POLICY/scaling_available_frequencies")
 for f in $table;do [[ $f =~ ^[0-9]+$ ]] || die 'Malformed frequency table';done
 mapfile -t FREQS < <(printf '%s\n' $table | awk -v low="$LOW" -v high="$HIGH" 'NF && $1>=low && $1<=high' | sort -nu)
 [[ -z $table || ${#FREQS[@]} -ge 2 ]] || die 'Need at least two table entries inside current bounds'
fi
if ((${#FREQS[@]}));then
 if ((!ALL));then
  FROM=${FROM:-${FREQS[0]}};TO=${TO:-${FREQS[${#FREQS[@]}-1]}}
  for f in "$FROM" "$TO";do printf '%s\n' "${FREQS[@]}" | grep -qx "$f" || die "Frequency $f is not in the available table";done
 fi
else
 ((!ALL)) || die '--all needs a discrete frequency table; use explicit directed pairs for a continuous-range driver'
 [[ -n $FROM && -n $TO ]] || die 'No discrete frequency table: give both --from-khz and --to-khz within current bounds (kHz).'
fi
for f in "$FROM" "$TO";do [[ -z $f ]] || ((f>=LOW && f<=HIGH)) || die "Frequency $f is outside current policy bounds";done
[[ -z $FROM || $FROM != "$TO" ]]||die 'Need different frequencies'
python3 -I -B "$ROOT/cpu_identity.py" x86 "$CPU"
trusted_path
[[ -x $HELPER && ! -L $HELPER && $(stat -c %u "$HELPER") == 0 ]]||die 'Install the reviewed guardian using --install-helper'
mode=$(stat -c %a "$HELPER");(( (8#$mode&06022)==0 ))||die 'Helper permissions are unsafe'
[[ $("$HELPER" --version) == ftalat-privsep-3-background* ]]||die 'Wrong installed helper version; run --install-helper'
if ((!FIXED_CONTROL));then bash "$ROOT/plot_results.sh" --check;fi
build
cmp -s -- "$ROOT/build/ftalat_cpufreq_helper" "$HELPER"||die 'Installed helper differs from this build; run --install-helper again'
OUT=${OUT:-ftalat-results-$(date +%Y%m%d-%H%M%S)}
mkdir -m 0700 -- "$OUT";OUT=$(cd -- "$OUT"&&pwd -P)
bash "$ROOT/production_cpu_preflight.sh" --cpu "$CPU" --out "$OUT/before"
cp -- "$ROOT/build/ftalat" "$ROOT/build/tsc_calibrate" "$ROOT/UPSTREAM.txt" "$ROOT/LICENSE" "$OUT/"
cp -- "$ROOT/build/ftalat-build.log" "$OUT/"
gcc --version > "$OUT/compiler.txt"
sha256sum "$HELPER" "$OUT/ftalat" > "$OUT/binaries.sha256"
printf 'samples=%s\nwait_min_us=%s\nwait_max_exclusive_us=%s\nscope=%s\nrt_priority=%s\nwall_seconds=%s\n' \
 "$SAMPLES" "$WAIT_MIN" "$WAIT_MAX" "$SCOPE" "$RT" "$WALL" > "$OUT/settings.txt"
printf 'cpu=%s\ndriver=%s\npolicy=%s\nfrequency_table_entries=%s\n' "$CPU" "$(cat "$POLICY/scaling_driver")" "$POLICY" "${#FREQS[@]}" >> "$OUT/settings.txt"
printf 'boost_off_all=%s\n' "$BOOST_OFF_ALL" >> "$OUT/settings.txt"
printf 'background_khz=%s\n' "${BACKGROUND:-policy_minimum}" >> "$OUT/settings.txt"
printf 'trial_diagnostics=%s\n' "$TRIAL_DIAG" >> "$OUT/settings.txt"
printf 'calibration_warmup_us=%s\ncalibration_samples=%s\n' "$CAL_WARMUP_US" "$CAL_SAMPLES" >> "$OUT/settings.txt"
if ((COMPARE_MEDIAN));then
 printf 'method=median_shadow_v1\n' >> "$OUT/settings.txt"
fi
if ((FIXED_CONTROL));then
 printf 'method=fixed_control_v1\nfixed_khz=%s\nfixed_timestamps=%s\n' "$TO" "$FIXED_TIMESTAMPS" >> "$OUT/settings.txt"
fi
(cd -- "$ROOT" && sha256sum -c SHA256SUMS) > "$OUT/source-checksums.txt" || die 'Source checksums do not match this package'
cp -- "$ROOT/CHANGES.patch" "$ROOT/METHODS-ja.md" "$OUT/"
"$OUT/tsc_calibrate" "$CPU" > "$OUT/tsc.csv" 2> "$OUT/tsc.txt"
ticks=$(awk -F= '$1=="tsc_ticks_per_us"{print $2}' "$OUT/tsc.txt")
[[ -n $ticks ]]||die 'TSC calibration failed'
run_pair(){
 local start=$1 target=$2 dir=$OUT/${1}-to-${2} rc=0
 local boost_args=();((!BOOST_OFF_ALL)) || boost_args+=(--boost-off-all)
 [[ -z $BACKGROUND ]] || boost_args+=(--background-khz "$BACKGROUND")
 mkdir -- "$dir"
 sudo -- "$HELPER" --cpu "$CPU" --from-khz "$start" --to-khz "$target" --scope "$SCOPE" --rt-priority "$RT" "${boost_args[@]}" --watch-pid "$$" -- \
  "$OUT/ftalat" -c "$CPU" "$start" "$target" > "$dir/raw.txt" 2> "$dir/log.txt"||rc=$?
 cat -- "$dir/log.txt" >&2
 if ((CAL_SAMPLES));then
  awk 'BEGIN {print "phase,requested_khz,sample_index,ticks"} /^# CALIBRATION_SAMPLE,/ {sub(/^# CALIBRATION_SAMPLE,/,"");print}' \
   "$dir/raw.txt" > "$dir/calibration-samples.csv"
 fi
 if ((TRIAL_DIAG));then
  awk '/^TRIAL_DIAGNOSTICS,/{sub(/^TRIAL_DIAGNOSTICS,/,"");print} /^TRIAL_DIAGNOSTIC,/{sub(/^TRIAL_DIAGNOSTIC,/,"");print}' "$dir/log.txt" > "$dir/trial-diagnostics.csv"
 fi
 printf '%s\n' "$rc" > "$dir/exit-status.txt"
 if ((rc!=0));then
  printf 'state=failed\nchild_status=%s\nplanned_trials=%s\npartial_data_for_diagnosis_only=1\n' "$rc" "$SAMPLES" > "$dir/measurement-status.txt"
  # The guardian has returned; record observed post-failure settings even on a failed run.
  bash "$ROOT/production_cpu_preflight.sh" --cpu "$CPU" --out "$OUT/after-failure" || printf 'Could not save after-failure snapshot.\n' >&2
  if grep -q '^time-long' "$dir/raw.txt";then
   mkdir -- "$dir/partial-analysis"
   bash "$ROOT/analyze_ftalat.sh" "$dir/raw.txt" "$ticks" "$dir/partial-analysis" || printf 'Partial data had no accepted rows.\n' >&2
  fi
  die "Measurement failed (status $rc): $dir/log.txt. Partial output is diagnostic only; check restoration before continuing."
 fi
 grep -q 'HELPER_RESTORATION errors=0' "$dir/log.txt"||die 'Restoration success is not recorded in the log'
 if ((BOOST_OFF_ALL));then grep -qx 'BOOST_RESTORATION errors=0' "$dir/log.txt" || die 'Global Boost restoration success is not recorded';fi
 if ((FIXED_CONTROL));then
  awk -F, -v blocks="$SAMPLES" -v freq="$target" -v timed="$FIXED_TIMESTAMPS" -v dir="$dir" '
   BEGIN {
    samples=dir "/fixed-samples.csv"; blocks_file=dir "/fixed-blocks.csv"; reference=dir "/fixed-reference.csv"
    print "phase,sample_index,ticks,tsc_after" > samples
    print "block,mean_ticks,sd_ticks,ci_low,ci_high,ci_overlap" > blocks_file
    print "requested_khz,mean_ticks,sd_ticks,ci_low,ci_high,cycles,thread_cpu_ns,thread_cpu_khz" > reference
   }
   /^FIXED_SAMPLE,/ {
    if (NF!=5 || $4 !~ /^[1-9][0-9]*$/ || (timed && $5 !~ /^[1-9][0-9]*$/) ||
        (!timed && $5!="") || ($2!="calibration" && $2!="validation") ||
        $3 !~ /^[0-9]+$/ || $3!=next_sample[$2]++) invalid=1
    sub(/^FIXED_SAMPLE,/,""); print > samples
   }
   /^FIXED_BLOCK,/ {
    if (NF!=7 || $2 !~ /^[0-9]+$/ || $2!=next_block++ || $7 !~ /^[01]$/) invalid=1
    sub(/^FIXED_BLOCK,/,""); print > blocks_file
   }
   /^FIXED_REFERENCE,/ {
    if (NF!=9 || $2!=freq) invalid=1
    sub(/^FIXED_REFERENCE,/,""); print > reference; refs++
   }
   END {if (invalid || refs!=1 || next_sample["calibration"]!=10000 ||
            next_sample["validation"]!=100*blocks || next_block!=blocks) exit 1}
  ' "$dir/raw.txt" || die 'Incomplete fixed-control data; inspect raw.txt and restoration log'
  printf 'state=diagnostic_complete\ndiagnostic_only=1\nlatency_validated=0\n' > "$dir/diagnostic-status.txt"
  return
 fi
 if ((COMPARE_MEDIAN));then
  if ! python3 "$ROOT/analyze_median_comparison.py" "$dir" "$ticks" "$SAMPLES" "$start" "$target";then
   bash "$ROOT/production_cpu_preflight.sh" --cpu "$CPU" --out "$OUT/after-analysis-failure"
   die 'Median comparison failed; inspect captured data'
  fi
  printf 'state=comparison_complete\ndiagnostic_only=1\nlatency_validated=0\n' > "$dir/comparison-status.txt"
  return
 fi
 if ! bash "$ROOT/analyze_ftalat.sh" "$dir/raw.txt" "$ticks" "$dir";then
  printf 'state=failed\nchild_status=0\nfailure_phase=analysis\nplanned_trials=%s\nno_successful_latency_distribution=1\n' "$SAMPLES" > "$dir/measurement-status.txt"
  bash "$ROOT/production_cpu_preflight.sh" --cpu "$CPU" --out "$OUT/after-analysis-failure" || printf 'Could not save after-analysis-failure snapshot.\n' >&2
  if [[ -s $dir/converted.csv ]];then bash "$ROOT/plot_results.sh" --offline "$dir" || echo 'Plot failed' >&2;fi
  die "No usable complete rows; inspect rejection diagnostics and $dir/raw.txt"
 fi
 printf 'state=complete\nplanned_trials=%s\n' "$SAMPLES" > "$dir/measurement-status.txt"
}
if ((ALL));then
 for start in "${FREQS[@]}";do for target in "${FREQS[@]}";do [[ $start == "$target" ]]||run_pair "$start" "$target";done;done
else run_pair "$FROM" "$TO";fi
bash "$ROOT/production_cpu_preflight.sh" --cpu "$CPU" --out "$OUT/after"
if ((!FIXED_CONTROL));then
 bash "$ROOT/plot_results.sh" --offline "$OUT" || die "Plot failed; keep data and retry bash plot_results.sh '$OUT'"
fi
printf 'Complete. Compare %s/before/cpufreq.txt and %s/after/cpufreq.txt before returning the service to traffic.\n' "$OUT" "$OUT"

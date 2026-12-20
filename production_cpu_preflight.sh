#!/usr/bin/env bash
# Read-only preparation for CPU-frequency experiments; no sudo and no workloads.
set -euo pipefail
export LC_ALL=C
CPU='' OUT='' CPUFREQ_ONLY=0
while (($#)); do
    case "$1" in
        --cpufreq-only) CPUFREQ_ONLY=1; shift;;
        --cpu|--out)
            (($#>=2)) || { echo "Missing value: $1" >&2; exit 1; }
            if [[ $1 == --cpu ]]; then CPU=$2; else OUT=$2; fi
            shift 2;;
        --help|-h) echo 'Usage: bash production_cpu_preflight.sh [--cpu N] [--out NEW_DIRECTORY] [--cpufreq-only]'; exit 0;;
        *) echo "Unknown option: $1" >&2; exit 1;;
    esac
done
[[ $(uname -s) == Linux && $(uname -m) == x86_64 ]] || { echo 'Linux x86-64 required.' >&2; exit 1; }
((EUID!=0)) || { echo 'Run without sudo, as the experiment user.' >&2; exit 1; }
[[ -z $CPU || $CPU =~ ^(0|[1-9][0-9]*)$ ]] || { echo 'Invalid CPU number.' >&2; exit 1; }
allowed=$(awk '/^Cpus_allowed_list:/ {print $2}' /proc/self/status)
if [[ -z $CPU ]]; then CPU=${allowed%%[-,]*}; fi
OUT=${OUT:-cpu-preflight-$(date +%Y%m%d-%H%M%S)}
mkdir -m 0700 -- "$OUT"
OUT=$(cd -- "$OUT" && pwd -P)
if ((!CPUFREQ_ONLY)); then
{
    printf 'captured_utc=%s\n' "$(date -u +%FT%TZ)"
    printf 'selected_cpu=%s\nallowed_cpus=%s\n' "$CPU" "$allowed"
    uname -srm
    lscpu
    printf '\n=== CPU topology ===\n'
    lscpu -e=CPU,CORE,SOCKET,ONLINE
    printf '\n=== Virtualization ===\n'
    if command -v systemd-detect-virt >/dev/null; then systemd-detect-virt || :; fi
    # Do not copy boot device identifiers, paths or session information.
    printf '\n=== CPU boot options ===\n'
    tr ' ' '\n' < /proc/cmdline | grep -E '^(nosmt(=force)?|amd_pstate=(disable|active|passive|guided)|intel_pstate=(disable|active|passive)|nohz_full=[0-9,-]+|isolcpus=[0-9,-]+)$' || :
    printf '\n=== Tools ===\n'
    for name in gcc make git perf tmux python3; do
        if command -v "$name" >/dev/null; then echo "$name"; fi
    done
    printf '\n=== Realtime priority limit ===\n'
    ulimit -r
    printf '\n=== Perf and realtime kernel settings ===\n'
    for p in /proc/sys/kernel/perf_event_paranoid /proc/sys/kernel/sched_rt_runtime_us; do
        if [[ -r $p ]]; then printf '%s=%s\n' "$p" "$(cat "$p")"; fi
    done
} > "$OUT/system.txt"
fi
{
    printf 'selected_cpu=%s\n' "$CPU"
    for name in thread_siblings_list core_id physical_package_id; do
        p=/sys/devices/system/cpu/cpu$CPU/topology/$name
        if [[ -r $p ]]; then printf '%s=%s\n' "$name" "$(cat "$p")"; fi
    done
    printf 'cpufreq_policy=%s\n' "$(readlink -f "/sys/devices/system/cpu/cpu$CPU/cpufreq" || :)"
    for p in /sys/devices/system/cpu/cpufreq/policy*; do
        [[ -d $p ]] || continue
        printf '\n[%s]\n' "$p"
        for name in scaling_driver scaling_governor scaling_available_governors scaling_available_frequencies \
            scaling_min_freq scaling_max_freq cpuinfo_min_freq cpuinfo_max_freq related_cpus affected_cpus freqdomain_cpus boost cpb; do
            if [[ -r $p/$name ]]; then printf '%s=%s\n' "$name" "$(cat "$p/$name")"; fi
        done
        # scaling_setspeed is meaningful only for userspace; omit otherwise.
        if [[ -r $p/scaling_governor && $(cat "$p/scaling_governor") == userspace && -r $p/scaling_setspeed ]]; then
            printf 'scaling_setspeed=%s\n' "$(cat "$p/scaling_setspeed")"
        fi
    done
    for name in amd_pstate/status cpufreq/boost smt/control cpuidle/current_driver; do
        if [[ -r /sys/devices/system/cpu/$name ]]; then printf '%s=%s\n' "$name" "$(cat "/sys/devices/system/cpu/$name")"; fi
    done
} > "$OUT/cpufreq.txt"
printf 'Saved read-only snapshot: %s\n' "${OUT##*/}"
printf 'No CPU settings or services were changed. No benchmark was started.\n'

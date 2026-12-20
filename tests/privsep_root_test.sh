#!/usr/bin/env bash
# Developer test ONLY: root in disposable Linux/WSL; fake CPUFreq files under /tmp.
set -Eeuo pipefail
((EUID==0)) || { echo 'This fake-sysfs integration test needs root.' >&2; exit 1; }
SOURCE_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
fixture=$(mktemp -d /tmp/vb-privsep-test.XXXXXX)
watcher='' guardian=''
cleanup() {
    if [[ -n $guardian ]]; then kill -TERM "$guardian" 2>/dev/null || :; wait "$guardian" 2>/dev/null || :; fi
    if [[ -n $watcher ]]; then kill -TERM "$watcher" 2>/dev/null || :; wait "$watcher" 2>/dev/null || :; fi
    local resolved
    resolved=$(realpath -- "$fixture")
    [[ $resolved == /tmp/vb-privsep-test.* ]] || return 1
    rm -rf -- "$resolved"
}
trap cleanup EXIT
chmod 0755 "$fixture"
mkdir -- "$fixture/state" "$fixture/results"
chmod 0700 "$fixture/state"
chown 65534:65534 "$fixture/results"
# Compiling as root occurs only in this isolated developer test, never in the runner.
gcc -std=c11 -O2 -Wall -Wextra -Werror -DVB_HELPER_TESTING -o "$fixture/helper" "$SOURCE_DIR/ftalat_cpufreq_helper.c"
gcc -std=c11 -O2 -Wall -Wextra -Werror -o "$fixture/child" "$SOURCE_DIR/tests/privsep_child_test.c"
chmod 0755 "$fixture/helper" "$fixture/child"
for n in 0 1 2; do
    p=$fixture/sys/cpufreq/policy$n
    mkdir -p -- "$p" "$fixture/sys/cpu$n/topology"
    ln -s -- "$p" "$fixture/sys/cpu$n/cpufreq"
    printf '0,1\n' > "$fixture/sys/cpu$n/topology/thread_siblings_list"
    printf '%s\n' "$n" > "$p/related_cpus"
    printf '%s\n' "$n" > "$p/affected_cpus"
    printf 'userspace schedutil performance\n' > "$p/scaling_available_governors"
    printf '1000000 2000000\n' > "$p/scaling_available_frequencies"
    printf '1000000\n' > "$p/scaling_min_freq"
    printf '2000000\n' > "$p/scaling_max_freq"
    printf 'userspace\n' > "$p/scaling_governor"
    printf '1500000\n' > "$p/scaling_setspeed"
    chmod 0644 "$p"/*
done
pa=$fixture/sys/cpufreq/policy0
pb=$fixture/sys/cpufreq/policy1
pc=$fixture/sys/cpufreq/policy2
printf 'schedutil\n' > "$pa/scaling_governor"
printf 'performance\n' > "$pc/scaling_governor"
pc_expected=1500000
start_watcher() {
    setpriv --reuid 65534 --regid 65534 --clear-groups /bin/sleep 120 & watcher=$!
    for ((i=0;i<100;i++)); do
        [[ $(stat -c %u "/proc/$watcher") == 65534 ]] && return 0
        sleep 0.01
    done
    return 1
}
start_watcher
boost_args=()
run_helper() {
    SUDO_UID=65534 "$fixture/helper" --test-sysfs "$fixture/sys" --test-state "$fixture/state" \
        --cpu 0 --from-khz 1000000 --to-khz 2000000 --scope core "${boost_args[@]}" --watch-pid "$watcher" -- \
        "$fixture/child" "$fixture/results/$1" "$fixture/sys" "$2"
}
restored() {
    [[ $(cat "$pa/scaling_governor") == schedutil ]]
    [[ $(cat "$pb/scaling_governor") == userspace && $(cat "$pb/scaling_setspeed") == 1500000 ]]
    [[ $(cat "$pc/scaling_governor") == performance && $(cat "$pc/scaling_setspeed") == "$pc_expected" ]]
    [[ $(cat "$pa/scaling_min_freq") == 1000000 && $(cat "$pa/scaling_max_freq") == 2000000 ]]
    [[ -z $(find "$fixture/state" -name '*.state' -print -quit) ]]
}
wait_report() {
    for ((i=0;i<500;i++)); do [[ -s $fixture/results/$1 ]] && return 0; sleep 0.01; done
    return 1
}
run_helper success success > "$fixture/success.log" 2>&1
restored
[[ $(stat -c %u "$fixture/results/success") == 65534 ]]
grep -qx 'uid=65534' "$fixture/results/success"
printf 'PASS: child UID/GID/caps/no_new_privs/FD restriction; user-owned output; scope core; normal restore\n'
rc=0;run_helper failure failure > "$fixture/failure.log" 2>&1 || rc=$?
[[ $rc == 42 ]];restored
rc=0;run_helper killed kill-self > "$fixture/killed.log" 2>&1 || rc=$?
[[ $rc == 137 ]];restored
printf 'PASS: failure and worker SIGKILL restore\n'
# Losing the user's logging pipe must not kill the root restorer through SIGPIPE.
run_helper closed-log success 2> >(head -n 1 > "$fixture/closed-log.txt")
restored
# A sibling-only background request must leave the other physical core alone.
boost_args=(--background-khz 2000000)
run_helper sibling-background success > "$fixture/sibling-background.log" 2>&1
grep -qx 'BACKGROUND requested_khz=2000000 policies=1' "$fixture/sibling-background.log"
grep -q '^POLICY id=1 .*baseline=2000000$' "$fixture/sibling-background.log"
! grep -q '^POLICY id=2 ' "$fixture/sibling-background.log"
restored
printf '1 2\n' > "$pb/related_cpus"
rc=0;run_helper sibling-shared success > "$fixture/sibling-shared.log" 2>&1 || rc=$?
[[ $rc != 0 && ! -e $fixture/results/sibling-shared ]]
restored
printf '1\n' > "$pb/related_cpus"
boost_args=()
printf 'PASS: sibling background request and restore; policy crossing physical cores rejected\n'
# Explicit global scope must include the unrelated online policy and restore it.
SUDO_UID=65534 "$fixture/helper" --test-sysfs "$fixture/sys" --test-state "$fixture/state" --cpu 0 \
    --from-khz 1000000 --to-khz 2000000 --scope all --watch-pid "$watcher" -- \
    "$fixture/child" "$fixture/results/all" "$fixture/sys" success > "$fixture/all.log" 2>&1
# For a non-userspace governor the cached request is inactive and is not restored.
pc_expected=1000000
restored
grep -q 'policies=3' "$fixture/all.log"
printf 'PASS: closed log pipe; explicit scope all and restoration\n'
# Background the actual helper, not a shell function, so guardian is its PID.
SUDO_UID=65534 "$fixture/helper" --test-sysfs "$fixture/sys" --test-state "$fixture/state" --cpu 0 \
    --from-khz 1000000 --to-khz 2000000 --scope core --watch-pid "$watcher" -- \
    "$fixture/child" "$fixture/results/ignore" "$fixture/sys" ignore-term > "$fixture/ignore.log" 2>&1 & guardian=$!
wait_report ignore
rc=0;run_helper concurrent success > "$fixture/concurrent.log" 2>&1 || rc=$?
[[ $rc != 0 && ! -e $fixture/results/concurrent ]]
kill -TERM "$guardian"
rc=0;wait "$guardian" || rc=$?;guardian=''
[[ $rc == 143 ]];restored
printf 'PASS: exclusive lock; helper SIGTERM; forced worker termination and restore\n'
SUDO_UID=65534 "$fixture/helper" --test-sysfs "$fixture/sys" --test-state "$fixture/state" --cpu 0 \
    --from-khz 1000000 --to-khz 2000000 --scope core --watch-pid "$watcher" -- \
    "$fixture/child" "$fixture/results/watch" "$fixture/sys" hold > "$fixture/watch.log" 2>&1 & guardian=$!
wait_report watch
kill -KILL "$watcher"; wait "$watcher" 2>/dev/null || :;watcher=''
rc=0;wait "$guardian" || rc=$?;guardian=''
[[ $rc == 143 ]];restored
printf 'PASS: caller death detected through pidfd; worker stopped; settings restored\n'
start_watcher
SUDO_UID=65534 "$fixture/helper" --test-sysfs "$fixture/sys" --test-state "$fixture/state" --cpu 0 \
    --from-khz 1000000 --to-khz 2000000 --scope core --watch-pid "$watcher" -- \
    "$fixture/child" "$fixture/results/orphan" "$fixture/sys" hold > "$fixture/orphan.log" 2>&1 & guardian=$!
wait_report orphan
worker=$(awk -F= '$1=="pid"{print $2}' "$fixture/results/orphan")
old_guardian=$guardian
kill -KILL "$guardian";wait "$guardian" 2>/dev/null || :;guardian=''
for ((i=0;i<200;i++)); do
    [[ ! -e /proc/$worker/status ]] && break
    grep -q '^State:.*Z' "/proc/$worker/status" 2>/dev/null && break
    sleep 0.01
done
[[ ! -e /proc/$worker/status ]] || grep -q '^State:.*Z' "/proc/$worker/status" 2>/dev/null
[[ -f $fixture/state/vb-cpufreq-$old_guardian.state ]]
"$fixture/helper" --test-sysfs "$fixture/sys" --test-state "$fixture/state" --recover "$old_guardian" > "$fixture/recovery.log" 2>&1
restored
printf 'PASS: helper SIGKILL kills worker; root-owned recovery restores state\n'
rc=0
SUDO_UID=65534 "$fixture/helper" --test-sysfs "$fixture/sys" --test-state "$fixture/state" --cpu 0 \
    --from-khz 500000 --to-khz 2000000 --scope core --watch-pid "$watcher" -- \
    "$fixture/child" "$fixture/results/outside" "$fixture/sys" success > "$fixture/outside.log" 2>&1 || rc=$?
[[ $rc != 0 ]];restored
printf 'schedutil\n' > "$pb/scaling_available_governors"
rc=0;run_helper unsupported success > "$fixture/unsupported.log" 2>&1 || rc=$?
[[ $rc != 0 ]];restored
printf 'PASS: out-of-bounds frequencies and unsupported governor rejected before writes\n'

# Global Boost tests use exactly the same guardian against fake files only.
printf 'userspace schedutil\n' > "$pb/scaling_available_governors"
printf '0-2\n' > "$fixture/sys/online"
printf '1\n' > "$fixture/sys/cpufreq/boost"
for n in 0 1 2;do
 printf 'acpi-cpufreq\n' > "$fixture/sys/cpufreq/policy$n/scaling_driver"
 printf '1\n' > "$fixture/sys/cpufreq/policy$n/boost"
done
printf '0\n' > "$pb/boost" # Mixed initial local state must survive global 1->0->1.
boost_args=(--boost-off-all)
boost_restored(){
 restored
 [[ $(cat "$fixture/sys/cpufreq/boost") == 1 ]]
 [[ $(cat "$pa/boost") == 1 && $(cat "$pb/boost") == 0 && $(cat "$pc/boost") == 1 ]]
}
for case in success failure kill-self;do
 rc=0;run_helper "boost-$case" "boost-$case" > "$fixture/boost-$case.log" 2>&1 || rc=$?
 case "$case" in success) [[ $rc == 0 ]];; failure) [[ $rc == 42 ]];; kill-self) [[ $rc == 137 ]];; esac
 boost_restored
 grep -qx 'BOOST_RESTORATION errors=0' "$fixture/boost-$case.log"
done
printf 'PASS: global Boost disabled on every policy, mixed local values restored, unchanged unrelated governor; success/failure/worker SIGKILL\n'
start_boost_guard(){
 SUDO_UID=65534 "$fixture/helper" --test-sysfs "$fixture/sys" --test-state "$fixture/state" --cpu 0 \
  --from-khz 1000000 --to-khz 2000000 --scope core --boost-off-all --watch-pid "$watcher" -- \
  "$fixture/child" "$fixture/results/$1" "$fixture/sys" boost-hold > "$fixture/$1.log" 2>&1 & guardian=$!
 wait_report "$1"
}
start_boost_guard boost-term
kill -TERM "$guardian"
rc=0;wait "$guardian" || rc=$?;guardian=''
[[ $rc == 143 ]];boost_restored
start_boost_guard boost-watch
kill -KILL "$watcher";wait "$watcher" 2>/dev/null || :;watcher=''
rc=0;wait "$guardian" || rc=$?;guardian=''
[[ $rc == 143 ]];boost_restored
start_watcher
start_boost_guard boost-recover
old_guardian=$guardian
kill -KILL "$guardian";wait "$guardian" 2>/dev/null || :;guardian=''
"$fixture/helper" --test-sysfs "$fixture/sys" --test-state "$fixture/state" --recover "$old_guardian" > "$fixture/boost-recovery.log" 2>&1
boost_restored
printf 'PASS: global Boost restoration on guardian TERM/caller death; guardian SIGKILL recovery includes mixed Boost state\n'
# Preserve an initially global-off state without a transient enable.
printf '0\n' > "$fixture/sys/cpufreq/boost"
printf '0\n' > "$pa/boost"
printf '0\n' > "$pc/boost"
run_helper boost-already-off boost-success > "$fixture/boost-already-off.log" 2>&1
restored
[[ $(cat "$fixture/sys/cpufreq/boost") == 0 && $(cat "$pa/boost") == 0 && $(cat "$pc/boost") == 0 ]]
! grep -q '^BOOST_GLOBAL_WRITE value=1$' "$fixture/boost-already-off.log"
# Inconsistent global-off/local-on state is rejected before any writes.
printf '1\n' > "$pc/boost"
rc=0;run_helper boost-inconsistent boost-success > "$fixture/boost-inconsistent.log" 2>&1 || rc=$?
[[ $rc != 0 && ! -e $fixture/results/boost-inconsistent ]]
[[ $(cat "$fixture/sys/cpufreq/boost") == 0 && $(cat "$pc/boost") == 1 ]]
printf '1\n' > "$fixture/sys/cpufreq/boost"
printf '1\n' > "$pa/boost"
boost_restored
# Backwards-compatible recovery of a v1 file without Boost state.
old_pid=2147483646
printf 'VBSTATE1 %s %s 65534 1\n0 schedutil 1000000 2000000 0 1000000\n' \
 "$(cat /proc/sys/kernel/random/boot_id)" "$old_pid" > "$fixture/state/vb-cpufreq-$old_pid.state"
chmod 0600 "$fixture/state/vb-cpufreq-$old_pid.state"
"$fixture/helper" --test-sysfs "$fixture/sys" --test-state "$fixture/state" --recover "$old_pid" > "$fixture/v1-recovery.log" 2>&1
boost_restored
printf 'PASS: already-off preserved without enabling; inconsistent state rejected; backwards-compatible v1 recovery\n'

# Explicit background requests are checked on every non-target policy.
for bad in 1500000 500000 3000000;do
 rc=0
 SUDO_UID=65534 "$fixture/helper" --test-sysfs "$fixture/sys" --test-state "$fixture/state" --cpu 0 \
  --from-khz 1000000 --to-khz 2000000 --scope all --background-khz "$bad" --watch-pid "$watcher" -- \
  "$fixture/child" "$fixture/results/background-bad-$bad" "$fixture/sys" success > "$fixture/background-bad-$bad.log" 2>&1 || rc=$?
 [[ $rc != 0 && ! -e $fixture/results/background-bad-$bad ]]
 boost_restored
done
for case in success failure kill-self;do
 rc=0
 SUDO_UID=65534 "$fixture/helper" --test-sysfs "$fixture/sys" --test-state "$fixture/state" --cpu 0 \
  --from-khz 1000000 --to-khz 2000000 --scope all --background-khz 2000000 --boost-off-all --watch-pid "$watcher" -- \
  "$fixture/child" "$fixture/results/background-$case" "$fixture/sys" "background-boost-$case" > "$fixture/background-$case.log" 2>&1 || rc=$?
 case "$case" in success) [[ $rc == 0 ]];; failure) [[ $rc == 42 ]];; kill-self) [[ $rc == 137 ]];; esac
 pc_expected=2000000
 boost_restored
done
printf 'PASS: explicit background request on all other policies; table/bounds rejected before writes; success/failure/worker SIGKILL restores all policies\n'

# User's current configuration: all userspace and Boost already off.
for n in 0 1 2;do
 printf 'userspace\n' > "$fixture/sys/cpufreq/policy$n/scaling_governor"
 printf '1500000\n' > "$fixture/sys/cpufreq/policy$n/scaling_setspeed"
 printf '0\n' > "$fixture/sys/cpufreq/policy$n/boost"
done
printf '0\n' > "$fixture/sys/cpufreq/boost"
SUDO_UID=65534 "$fixture/helper" --test-sysfs "$fixture/sys" --test-state "$fixture/state" --cpu 0 \
 --from-khz 1000000 --to-khz 2000000 --scope all --background-khz 2000000 --boost-off-all --watch-pid "$watcher" -- \
 "$fixture/child" "$fixture/results/current-off" "$fixture/sys" background-boost-success > "$fixture/current-off.log" 2>&1
for n in 0 1 2;do
 [[ $(cat "$fixture/sys/cpufreq/policy$n/scaling_governor") == userspace && $(cat "$fixture/sys/cpufreq/policy$n/scaling_setspeed") == 1500000 ]]
 [[ $(cat "$fixture/sys/cpufreq/policy$n/boost") == 0 ]]
done
[[ $(cat "$fixture/sys/cpufreq/boost") == 0 ]]
! grep -q '^BOOST_GLOBAL_WRITE value=1$' "$fixture/current-off.log"
printf 'PASS: initially all-userspace / global-off returns exact saved per-policy requests and keeps Boost off\n'

# Serialize the all-policy, initially-off case and recover it after guardian SIGKILL.
SUDO_UID=65534 "$fixture/helper" --test-sysfs "$fixture/sys" --test-state "$fixture/state" --cpu 0 \
 --from-khz 1000000 --to-khz 2000000 --scope all --background-khz 2000000 --boost-off-all --watch-pid "$watcher" -- \
 "$fixture/child" "$fixture/results/all-off-recover" "$fixture/sys" background-boost-hold > "$fixture/all-off-recover.log" 2>&1 & guardian=$!
wait_report all-off-recover
old_guardian=$guardian
kill -KILL "$guardian";wait "$guardian" 2>/dev/null || :;guardian=''
"$fixture/helper" --test-sysfs "$fixture/sys" --test-state "$fixture/state" --recover "$old_guardian" > "$fixture/all-off-recovery.log" 2>&1
for n in 0 1 2;do
 [[ $(cat "$fixture/sys/cpufreq/policy$n/scaling_governor") == userspace && $(cat "$fixture/sys/cpufreq/policy$n/scaling_setspeed") == 1500000 ]]
 [[ $(cat "$fixture/sys/cpufreq/policy$n/boost") == 0 ]]
done
[[ $(cat "$fixture/sys/cpufreq/boost") == 0 && -z $(find "$fixture/state" -name '*.state' -print -quit) ]]
! grep -q '^BOOST_GLOBAL_WRITE value=1$' "$fixture/all-off-recovery.log"
printf 'PASS: guardian SIGKILL recovery restores all-policy requests and initially-off Boost together\n'

# Intel uses only the fake intel_pstate controls. Every policy keeps its own minimum.
mkdir "$fixture/sys/intel_pstate"
turbo=$fixture/sys/intel_pstate/no_turbo
pct=$fixture/sys/intel_pstate/min_perf_pct
printf 0 > "$turbo"
printf 80 > "$pct"
for p in "$pa" "$pb" "$pc";do printf intel_cpufreq > "$p/scaling_driver";done
printf 1200000 > "$pc/scaling_min_freq"
printf '1200000 2000000\n' > "$pc/scaling_available_frequencies"
intel=("$fixture/helper" --test-sysfs "$fixture/sys" --test-state "$fixture/state" --cpu 0
       --from-khz 1000000 --to-khz 2000000 --intel-turbo-off-all --watch-pid "$watcher")
intel_restored(){
    [[ $(cat "$turbo") == "$1" && $(cat "$pct") == 80 ]]
    for p in "$pa" "$pb" "$pc";do
        [[ $(cat "$p/scaling_governor") == userspace && $(cat "$p/scaling_setspeed") == 1500000 ]]
    done
    [[ -z $(find "$fixture/state" -name '*.state' -print -quit) ]]
}
rc=0
SUDO_UID=65534 "${intel[@]}" --scope policy -- /bin/true > "$fixture/narrow.log" 2>&1 || rc=$?
[[ $rc != 0 ]]
intel_restored 0
printf acpi-cpufreq > "$pc/scaling_driver"
rc=0
SUDO_UID=65534 "${intel[@]}" --scope all -- /bin/true > "$fixture/wrong-driver.log" 2>&1 || rc=$?
[[ $rc != 0 ]]
intel_restored 0
printf intel_cpufreq > "$pc/scaling_driver"
for initial in 0 1;do
    printf '%s' "$initial" > "$turbo"
    for mode in success failure kill-self;do
        rc=0
        SUDO_UID=65534 "${intel[@]}" --scope all -- "$fixture/child" "$fixture/results/intel-$initial-$mode" \
            "$fixture/sys" "$mode" > "$fixture/intel.log" 2>&1 || rc=$?
        case $mode in success) [[ $rc == 0 ]];; failure) [[ $rc == 42 ]];; kill-self) [[ $rc == 137 ]];; esac
        grep -qx 'TURBO_DURING no_turbo=1' "$fixture/intel.log"
        grep -qx "TURBO_RESTORATION errors=0 no_turbo=$initial" "$fixture/intel.log"
        intel_restored "$initial"
    done
done
printf 0 > "$turbo"
for signal in TERM KILL;do
    SUDO_UID=65534 "${intel[@]}" --scope all -- "$fixture/child" "$fixture/results/intel-$signal" \
        "$fixture/sys" hold > "$fixture/$signal.log" 2>&1 & guardian=$!
    wait_report "intel-$signal"
    [[ $(cat "$turbo") == 1 && $(cat "$pb/scaling_setspeed") == 1000000 && $(cat "$pc/scaling_setspeed") == 1200000 ]]
    old_guardian=$guardian
    grep -q '^VBSTATE5 ' "$fixture/state/vb-cpufreq-$old_guardian.state"
    kill -s "$signal" "$guardian"
    wait "$guardian" 2>/dev/null || :
    guardian=''
    if [[ $signal == KILL ]];then
        # Simulate kernel clamping while Turbo is disabled.
        printf 60 > "$pct"
        "$fixture/helper" --test-sysfs "$fixture/sys" --test-state "$fixture/state" --recover "$old_guardian"
    fi
    intel_restored 0
done
# Losing the global control must never yield a successful restoration log.
SUDO_UID=65534 "${intel[@]}" --scope all -- "$fixture/child" "$fixture/results/intel-incomplete" \
    "$fixture/sys" hold > "$fixture/incomplete.log" 2>&1 & guardian=$!
wait_report intel-incomplete
old_guardian=$guardian
printf invalid > "$turbo"
kill -TERM "$guardian"
rc=0;wait "$guardian" || rc=$?
guardian=''
[[ $rc != 0 && -f "$fixture/state/vb-cpufreq-$old_guardian.state" ]]
grep -q '^TURBO_RESTORATION errors=1' "$fixture/incomplete.log"
grep -q 'Recovery needed:' "$fixture/incomplete.log"
printf 1 > "$turbo"
"$fixture/helper" --test-sysfs "$fixture/sys" --test-state "$fixture/state" --recover "$old_guardian"
intel_restored 0
printf 'PASS: Intel Turbo, distinct per-policy minima, initial on/off, failures, signals and recovery\n'

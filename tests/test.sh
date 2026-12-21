#!/usr/bin/env bash
set -euo pipefail
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."&&pwd -P)
python3 "$ROOT/tests/global_boost_probe_test.py"
python3 "$ROOT/tests/global_boost_msr_test.py"
python3 "$ROOT/tests/global_boost_wrapper_test.py"
tmp=$(mktemp -d)
cleanup(){ rm -f -- "$tmp/test" "$tmp/raw.txt" "$tmp/converted.csv" "$tmp/summary.csv" "$tmp/histogram-25us.csv" "$tmp/histogram-paper-25us.csv" "$tmp/frequency-test";rmdir -- "$tmp"; }
trap cleanup EXIT
for file in loop.h rdtsc.h;do cmp -s -- "$ROOT/upstream/$file" "$ROOT/patched/$file";done
gcc -std=gnu11 -fgnu89-inline -O3 -Wall -Wextra "$ROOT/tests/algorithm_test.c" "$ROOT/patched/ConfInterval.c" -o "$tmp/test" -lm
"$tmp/test"
cat > "$tmp/raw.txt" <<'RAW'
# calibration information
time-long abs. time time-short
2500 0 2500
0 0 0
5000 10000 5000
7500 20000 7500
RAW
bash "$ROOT/analyze_ftalat.sh" "$tmp/raw.txt" 2500 "$tmp"
grep -qx '0,1.000000000,0.000000000,1.000000000,1,0,1' "$tmp/converted.csv"
grep -qx '2,2.000000000,4.000000000,2.000000000,1,1,0' "$tmp/converted.csv"
grep -qx '3,3.000000000,8.000000000,3.000000000,1,0,1' "$tmp/converted.csv"
grep -qx 'author_shift_minus_1,4,1,2.000000000,2.000000000,2.000000000' "$tmp/summary.csv"
bash "$ROOT/analyze_ftalat.sh" "$tmp/raw.txt" 2500.5 "$tmp"
grep -Fxq '0,0.999800040,0.000000000,0.999800040,1,0,1' "$tmp/converted.csv"
grep -Fxq 'author_shift_minus_1,4,1,1.999600080,1.999600080,1.999600080' "$tmp/summary.csv"
printf 'PASS: TSC conversion, author vs paper exclusion interpretation, histogram/summary\n'
printf '0 0 0\n0 0 0\n' > "$tmp/raw.txt"
if bash "$ROOT/analyze_ftalat.sh" "$tmp/raw.txt" 2500 "$tmp" >/dev/null 2>&1;then
 echo 'FAIL: all-invalid data was accepted' >&2;exit 1
fi
printf 'PASS: all-invalid measurements fail analysis\n'
gcc -std=gnu11 -O2 -Wall -Wextra -Werror "$ROOT/tests/frequency_test.c" "$ROOT/patched/FreqGetter.c" -o "$tmp/frequency-test"
"$tmp/frequency-test"
python3 "$ROOT/tests/runner_test.py"
python3 "$ROOT/tests/scheduling_test.py"
python3 "$ROOT/tests/failure_output_test.py"
python3 "$ROOT/tests/rejection_diagnostics_test.py"
python3 "$ROOT/tests/partial_runner_test.py"
python3 "$ROOT/tests/diagnostics_test.py"
python3 "$ROOT/tests/calibration_timeout_test.py"
python3 "$ROOT/tests/settling_probe_test.py"
python3 "$ROOT/tests/settling_wrapper_test.py"
python3 -I -B "$ROOT/tests/grid_latency_test.py"
python3 -I -B "$ROOT/tests/intel_transitions_test.py"
python3 -I -B "$ROOT/tests/voltage_trace_test.py"
python3 "$ROOT/tests/adapted_test.py"
python3 "$ROOT/tests/background_dependency_test.py"
python3 "$ROOT/tests/offline_probe_test.py"
python3 "$ROOT/tests/offline_environment_test.py"
python3 "$ROOT/tests/frequency_response_test.py"
python3 "$ROOT/tests/frequency_response_environment_test.py"
python3 "$ROOT/tests/intel_static_test.py"
python3 "$ROOT/tests/fixed_control_test.py"
python3 -B "$ROOT/tests/intel_periodic_test.py"
python3 -B "$ROOT/tests/intel_periodic_loop_test.py"
uv=$(command -v uv || printf '%s/.local/bin/uv' "$HOME")
"$uv" run --no-project --python "$(command -v python3)" --with 'matplotlib>=3.7,<4' --with 'numpy>=1.24,<3' \
 python -I -B "$ROOT/tests/intel_response_test.py"

"$uv" run --no-project --python "$(command -v python3)" --with 'matplotlib>=3.7,<4' --with 'numpy>=1.24,<3' \
 python -I -B "$ROOT/tests/amd_plots_test.py"
"$uv" run --no-project --python "$(command -v python3)" --with 'matplotlib>=3.7,<4' --with 'numpy>=1.24,<3' \
 python -I -B "$ROOT/tests/intel_tsc_test.py"

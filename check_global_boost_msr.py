#!/usr/bin/env python3
"""Compare independent MSR windows with the actual steady-load intervals only."""
import csv
import sys

SEQUENCE = (2800000, 1500000, 2800000)


def records(lines):
    return list(csv.DictReader(line for line in lines if line.strip() and not line.startswith('#')))


def check(msr_lines, static_lines):
    rows, static = records(msr_lines), records(static_lines)
    if len(static) != 30 or len(rows) < 2:
        raise ValueError('Incomplete steady-state or MSR data')
    times = [int(row['monotonic_ns']) for row in rows]
    if any(b <= a for a, b in zip(times, times[1:])):
        raise ValueError('MSR timestamps must be strictly increasing')
    previous_end = 0
    passed_all = True
    for stage, target in enumerate(SEQUENCE, 1):
        windows = [r for r in static if int(r['stage']) == stage]
        if len(windows) != 10 or sorted(int(r['window']) for r in windows) != list(range(10)):
            raise ValueError('Incomplete or duplicate workload windows')
        starts = [int(r['window_start_ns']) for r in windows]
        ends = [int(r['window_end_ns']) for r in windows]
        if (any(int(r['requested_khz']) != target or r['background_ok'] != '1' for r in windows)
                or any(b <= a for a, b in zip(starts, ends))
                or any(a < b for a, b in zip(starts[1:], ends[:-1]))
                or min(starts) <= previous_end):
            raise ValueError('Invalid workload timing or background configuration')
        previous_end = max(ends)
        if sum(r['accepted'] == '1' for r in windows) < 9:
            raise ValueError('Static workload gate did not pass')
        # Both interval edges must fall inside the measured steady-load window.
        # Restored userspace/2800000 labels must not include idle samples.
        samples = [(a, b) for a, b in zip(rows, rows[1:])
                   if int(a['monotonic_ns']) >= min(starts) and int(b['monotonic_ns']) <= max(ends)]
        good = 0
        expected_state = '1' if target == 2800000 else '2'
        for a, b in samples:
            elapsed = int(b['monotonic_ns']) - int(a['monotonic_ns'])
            busy = int(b['mperf_delta'] or 0) / (4.2 * elapsed)
            if (b['governor'] == 'userspace' and b['requested_khz'] == str(target)
                    and b['policy_boost'] == '0' and b['cpb_dis_bit25'] == '1'
                    and b['pstate_command'] == expected_state and b['pstate_status_code'] == expected_state
                    and 0.9 <= busy <= 1.05 and b['nominal_based_khz']
                    and abs(float(b['nominal_based_khz']) / target - 1) <= .05):
                good += 1
        passed = len(samples) >= 15 and good / len(samples) >= .90
        passed_all &= passed
        print(f'MSR_STAGE stage={stage} target_khz={target} accepted={good}/{len(samples)} pass={int(passed)}')
    if not passed_all:
        raise ValueError('APERF/MPERF steady-load gate failed; latency measurement remains blocked')


if __name__ == '__main__':
    try:
        if len(sys.argv) != 3:
            raise ValueError('Usage: check_global_boost_msr.py MSR_CSV STATIC_CSV')
        with open(sys.argv[1]) as msr, open(sys.argv[2]) as static:
            check(msr, static)
        print('MSR_STATIC_CHECK pass=1 reference_khz=4200000')
    except (OSError, ValueError, KeyError, IndexError, ZeroDivisionError) as error:
        sys.exit(f'MSR_STATIC_CHECK pass=0 error={error}')

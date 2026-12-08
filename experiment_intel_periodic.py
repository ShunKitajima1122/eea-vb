#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded Intel CPUFreq request tracking on one CPUFreq policy."""

import argparse
import bisect
import csv
import hashlib
import json
import os
from pathlib import Path
import stat
import statistics
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
SYS_CPU = Path('/sys/devices/system/cpu')
HELPER = Path('/usr/local/libexec/ftalat-cpufreq-helper')
MODES = ('fixed-low', 'fixed-high', 'repeat-low', 'repeat-high', 'alternate', 'fixed-mid')
LOW, MID, HIGH = 1500000, 2200000, 2800000
FIXED = {'fixed-low': LOW, 'fixed-mid': MID, 'fixed-high': HIGH}
DURATION_NS = 100_000_000


def read_records(path, mode, observer="pmu"):
    with path.open(newline='') as stream:
        reader = csv.reader(stream)
        kind, start, finish, window, period = next(reader)
        if kind != 'META':
            raise ValueError('missing acquisition metadata')
        start, finish, window, period = map(int, (start, finish, window, period))
        widths = (0,) if observer == 'loop' else (5, 10)
        if (finish - start != DURATION_NS or window not in widths
                or not max(10, 2 * window) <= period <= 2000):
            raise ValueError('invalid acquisition metadata')
        requests, windows = [], []
        for kind, *values in reader:
            row = tuple(map(int, values))
            if kind == 'REQUEST':
                index, due, begin, end, khz, status = row
                if index != len(requests) or due != start + index * period * 1000:
                    raise ValueError('inconsistent request schedule')
                if status not in (-1, 0) or khz not in (LOW, HIGH):
                    raise ValueError('invalid request record')
                if status == 0 and not due <= begin <= end:
                    raise ValueError('inconsistent write times')
                requests.append(row)
            elif kind == 'LOOP' and observer == 'loop':
                begin, end, ticks = row
                if not start <= begin < end <= finish or ticks < 0 or (windows and begin < windows[-1][1]):
                    raise ValueError('inconsistent instruction-loop sample')
                windows.append(row)
            elif kind == 'WINDOW' and observer == 'pmu':
                begin, end, cycles, cpu_ns, read_before, read_after, good = row
                if end <= begin or (windows and begin != windows[-1][1]) or good not in (0, 1):
                    raise ValueError('inconsistent observation windows')
                windows.append(row)
            else:
                raise ValueError(f'unrecognized record {kind}')
    expected = 0 if mode.startswith('fixed-') else DURATION_NS // (period * 1000)
    if not windows or expected != len(requests):
        raise ValueError('incomplete acquisition')
    return finish, window, period, requests, windows


def in_band(khz, target):
    return abs(khz - target) <= target * 0.05


def distribution(values):
    if not values:
        return None
    ordered = sorted(values)
    return {'min': ordered[0], 'median': statistics.median(ordered),
            'p95': ordered[(95 * len(ordered) - 1) // 100],
            'p99': ordered[(99 * len(ordered) - 1) // 100], 'max': ordered[-1]}


def analyze(out, mode):
    finish, window, period, requests, windows = read_records(out / 'capture.csv', mode)
    usable = [(a, b, cycles * 1_000_000 / (b - a))
              for a, b, cycles, _, _, _, good in windows if good]
    start_times = [a for a, _, _ in usable]
    expected_windows = DURATION_NS // (window * 1000)
    summary = {'mode': mode, 'window_us': window, 'period_us': period,
               'paper_equivalent': False, 'expected_windows': expected_windows,
               'recorded_windows': len(windows), 'quality_windows': len(usable)}
    if mode in FIXED:
        target = FIXED[mode]
        summary['fixed'] = {'target_khz': target,
                            'in_band_windows': sum(in_band(khz, target) for _, _, khz in usable),
                            'frequency_khz': distribution([khz for _, _, khz in usable])}

    # A full usable window must be after write return and before the next
    # write begins. A missed slot is not counted as an issued request.
    deadline = finish
    boundaries = []
    for _, _, begin, _, _, status in reversed(requests):
        boundaries.append(deadline)
        if status == 0:
            deadline = begin
    boundaries.reverse()

    lateness, write_time = [], []
    counts = {'missed': 0, 'finished_by_next_slot': 0}
    by_target = {khz: {'delivered': 0, 'unobservable': 0, 'observed_in_band': 0,
                       'observed_outside': 0, 'valid_us': 0.0, 'in_band_us': 0.0,
                       'latencies': []} for khz in (LOW, HIGH)}
    with (out / 'tracking.csv').open('w', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(('slot', 'target_khz', 'outcome', 'valid_windows', 'in_band_windows',
                         'first_in_band_after_return_us'))
        for (index, due, begin, end, khz, status), boundary in zip(requests, boundaries):
            if status == -1:
                counts['missed'] += 1
                writer.writerow((index, khz, 'missed', 0, 0, ''))
                continue
            group = by_target[khz]
            group['delivered'] += 1
            counts['finished_by_next_slot'] += end <= due + period * 1000
            lateness.append((begin - due) / 1000)
            write_time.append((end - begin) / 1000)
            observed = matched = 0
            first = None
            j = bisect.bisect_left(start_times, end)
            while j < len(usable) and usable[j][1] <= boundary:
                a, b, measured = usable[j]
                observed += 1
                length = (b - a) / 1000
                group['valid_us'] += length
                if in_band(measured, khz):
                    matched += 1
                    group['in_band_us'] += length
                    if first is None:
                        first = (b - end) / 1000
                j += 1
            if first is not None:
                outcome = 'observed_in_band'
                group['latencies'].append(first)
            else:
                outcome = 'observed_outside' if observed else 'unobservable'
            group[outcome] += 1
            writer.writerow((index, khz, outcome, observed, matched, first))
    if requests:
        summary['delivery'] = {'planned': len(requests), **counts,
                               'start_lateness_us': distribution(lateness),
                               'seek_and_write_us': distribution(write_time)}
        for group in by_target.values():
            group['detection_after_return_us'] = distribution(group.pop('latencies'))
            group['in_band_rate_observable'] = (
                group['observed_in_band'] / (group['delivered'] - group['unobservable'])
                if group['delivered'] > group['unobservable'] else None)
        summary['by_target_khz'] = by_target
    (out / 'summary.json').write_text(json.dumps(summary, indent=2, allow_nan=False) + '\n')
    return summary


def cpu_list(value):
    cpus = set()
    for item in value.replace(',', ' ').split():
        ends = [int(part) for part in item.split('-')]
        cpus.update(range(ends[0], ends[-1] + 1))
    return cpus


def background_policies(target, shared_core, scope, khz):
    if khz is None:
        return []
    policies = []
    for policy in sorted(target.parent.glob('policy*')):
        if policy == target:
            continue
        def read(name):
            return (policy / name).read_text().strip()

        affected = cpu_list(read('affected_cpus'))
        if not affected or (scope == 'sibling' and not affected & shared_core):
            continue
        if scope == 'sibling' and not (affected | cpu_list(read('related_cpus'))) <= shared_core:
            raise ValueError(f'{policy.name}: sibling background policy spans physical cores')
        if 'userspace' not in read('scaling_available_governors').split():
            raise ValueError(f'{policy.name}: userspace governor is unavailable')
        if not int(read('scaling_min_freq')) <= khz <= int(read('scaling_max_freq')):
            raise ValueError(f'{policy.name}: background frequency exceeds the existing limits')
        table = policy / 'scaling_available_frequencies'
        if table.exists():
            frequencies = read(table.name).split()
            if frequencies and str(khz) not in frequencies:
                raise ValueError(f'{policy.name}: background frequency is not in the frequency table')
        policies.append(policy.name)
    if not policies:
        raise ValueError('no online background policy in the requested scope')
    return policies


def preflight(cpu, background_scope, background_khz):
    if sys.platform != 'linux' or os.geteuid() == 0:
        raise ValueError('run on Linux as a regular user')
    cpuinfo = Path('/proc/cpuinfo').read_text()
    supported_models = ('Xeon(R) E-2136', 'Xeon(R) Gold 6326')
    if 'GenuineIntel' not in cpuinfo or not any(model in cpuinfo for model in supported_models):
        raise ValueError('this experiment supports Intel Xeon E-2136 and Xeon Gold 6326')
    if cpu not in os.sched_getaffinity(0) or cpu >= 1024:
        raise ValueError('target CPU outside supported affinity')
    cpu_dir = SYS_CPU / f'cpu{cpu}'
    siblings = (cpu_dir / 'topology/thread_siblings_list').read_text().strip()
    shared_core = cpu_list(siblings)
    controllers = os.sched_getaffinity(0) - shared_core
    if cpu not in shared_core or not controllers or min(controllers) >= 1024:
        raise ValueError('need a controller on a separate physical core')
    policy = (cpu_dir / 'cpufreq').resolve(strict=True)
    read = lambda name: (policy / name).read_text().strip()
    if read('related_cpus').split() != [str(cpu)] or read('affected_cpus').split() != [str(cpu)]:
        raise ValueError('measurement requires an online, single-CPU policy')
    if read('scaling_driver') != 'intel_cpufreq':
        raise ValueError('measurement requires intel_cpufreq')
    if 'userspace' not in read('scaling_available_governors').split():
        raise ValueError('userspace governor is unavailable')
    if int(read('scaling_min_freq')) > LOW or int(read('scaling_max_freq')) < HIGH:
        raise ValueError('requested frequencies exceed the existing policy limits')
    return {'cpu': cpu, 'controller_cpu': min(controllers), 'siblings': siblings,
            'policy': str(policy), 'driver': read('scaling_driver'),
            'original_governor': read('scaling_governor'),
            'background_scope': background_scope,
            'background_requested_khz': background_khz,
            'background_policies': background_policies(policy, shared_core, background_scope,
                                                       background_khz)}


def verify_helper(build):
    for path in [*reversed(HELPER.parents), HELPER]:
        info = path.lstat()
        if info.st_uid or info.st_mode & 0o6022 or stat.S_ISLNK(info.st_mode):
            raise ValueError(f'untrusted helper path: {path}')
    if not HELPER.is_file() or not os.access(HELPER, os.X_OK):
        raise ValueError('installed helper is not executable')
    if HELPER.read_bytes() != (build / 'ftalat_cpufreq_helper').read_bytes():
        raise ValueError('installed helper does not match this checkout build')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--check', action='store_true', help='read-only CPU preflight; compile/test run separately')
    action.add_argument('--run', type=Path, metavar='NEW_DIRECTORY')
    parser.add_argument('--cpu', type=int, default=2)
    parser.add_argument('--mode', choices=MODES, default='fixed-low')
    parser.add_argument('--period-us', type=int, default=200)
    parser.add_argument('--observer', choices=('pmu', 'loop'), default='pmu')
    parser.add_argument('--window-us', type=int, choices=(5, 10),
                        help='PMU window width (default: 5 µs); omit for continuous loop samples')
    parser.add_argument('--rt-priority', type=int, default=0)
    parser.add_argument('--background-khz', type=int, metavar='KHZ',
                        help='background frequency request; default scope is sibling')
    parser.add_argument('--background-scope', choices=('sibling', 'all'),
                        help='all changes every other online CPUFreq policy, including the controller')
    args = parser.parse_args()
    if args.background_scope and args.background_khz is None:
        parser.error('--background-scope requires --background-khz')
    if args.background_khz is not None and not 1 <= args.background_khz <= 1_000_000_000:
        parser.error('--background-khz must be a positive frequency in kHz')
    background_scope = (args.background_scope or 'sibling') if args.background_khz else None
    if args.observer == 'loop' and args.window_us is not None:
        parser.error('--window-us applies to the PMU observer')
    window = (args.window_us or 5) if args.observer == 'pmu' else 0
    if not max(10, 2 * window) <= args.period_us <= 2000 or not 0 <= args.rt_priority <= 99:
        parser.error('require max(10, 2*window) <= period <= 2000 us and priority 0..99')

    try:
        settings = preflight(args.cpu, background_scope, args.background_khz)
        if args.mode == 'fixed-mid':
            table = Path(settings['policy']) / 'scaling_available_frequencies'
            if table.exists() and (frequencies := table.read_text().split()) and str(MID) not in frequencies:
                raise ValueError('2.2 GHz reference is not in the frequency table')
        if args.observer == 'loop':
            flags = next((line.split(':', 1)[1].split() for line in Path('/proc/cpuinfo').read_text().splitlines()
                          if line.startswith('flags')), [])
            if not {'rdtscp', 'constant_tsc'} <= set(flags):
                raise ValueError('the loop observer requires RDTSCP and a constant-rate TSC')
        host = os.uname()
        settings.update(observer=args.observer, hostname=host.nodename, kernel_release=host.release)
        if args.check:
            print(json.dumps(settings, indent=2))
            return 0
        build = ROOT / 'build'
        verify_helper(build)
        binary = build / 'intel_periodic'
        if not os.access(binary, os.X_OK):
            raise ValueError('compile build/intel_periodic before running')
        subprocess.run(['sha256sum', '-c', '--quiet', 'SHA256SUMS'], cwd=ROOT, check=True)
        out = args.run.resolve()
        out.mkdir()
        settings.update(mode=args.mode, period_us=args.period_us, window_us=window or None,
                        duration_ms=100, rt_priority=args.rt_priority,
                        binary_sha256=hashlib.sha256(binary.read_bytes()).hexdigest(),
                        git_commit=subprocess.check_output(
                            ['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True).strip())
        (out / 'settings.json').write_text(json.dumps(settings, indent=2) + '\n')
        helper_scope = {None: 'policy', 'sibling': 'core', 'all': 'all'}[background_scope]
        background_options = (['--background-khz', str(args.background_khz)]
                              if background_scope else [])
        counter_options = ['--cycles-times'] if window else []
        command = [
            'timeout', '--foreground', '--signal=TERM', '12s', 'sudo', '-n', '--', str(HELPER),
            '--cpu', str(args.cpu), '--from-khz', str(LOW), '--to-khz', str(HIGH),
            '--scope', helper_scope, *background_options, *counter_options,
            '--rt-priority', str(args.rt_priority),
            '--watch-pid', str(os.getpid()), '--', str(binary), str(args.cpu),
            str(MODES.index(args.mode)), str(args.period_us), str(window),
        ]
        with (out / 'capture.csv').open('w') as raw, (out / 'helper.log').open('w') as log:
            result = subprocess.run(command, stdout=raw, stderr=log)
        lines = (out / 'helper.log').read_text().splitlines()
        if result.returncode or 'HELPER_RESTORATION errors=0 child_status=0' not in lines:
            raise ValueError(f'run or restoration failed; inspect {out / "helper.log"}')
        if background_scope and (f'BACKGROUND requested_khz={args.background_khz} '
                                 f'policies={len(settings["background_policies"])}') not in lines:
            raise ValueError(f'background policy count changed; inspect {out / "helper.log"}')
        if args.observer == 'loop':
            _, _, _, requests, loops = read_records(out / 'capture.csv', args.mode, 'loop')
            summary = {'mode': args.mode, 'observer': 'loop', 'period_us': args.period_us,
                       'duration_ms': 100, 'recorded_samples': len(loops),
                       'planned_requests': len(requests), 'missed_requests': sum(r[-1] == -1 for r in requests),
                       'calibrated': False}
            (out / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
        else:
            summary = analyze(out, args.mode)
        print(json.dumps(summary, indent=2))
        return 0
    except (OSError, ValueError, StopIteration, subprocess.CalledProcessError) as error:
        print(f'PERIODIC_ERROR: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())

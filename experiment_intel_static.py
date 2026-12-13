#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Fixed-request Intel diagnostic, with guardian restoration and turbostat evidence."""
import argparse
import csv
import math
import os
from pathlib import Path
import runpy
import shutil
import statistics
import subprocess
import time

ROOT = Path(__file__).resolve().parent
HELPER = Path('/usr/local/libexec/ftalat-cpufreq-helper')
SEQUENCE = (3300000, 800000, 1000000, 1200000, 1500000, 3300000)


def build():
    subprocess.run(['bash', str(ROOT/'run_ftalat.sh'), '--build-only'], check=True)
    subprocess.run(['gcc', '-std=gnu11', '-fgnu89-inline', '-O3', '-march=native',
                    '-Wall', '-Wextra', '-Werror', str(ROOT/'intel_static_probe.c'),
                    '-o', str(ROOT/'build/intel_static_probe')], check=True)


def read(path):
    return path.read_text().strip()


def collect_stage(directory, requested, turbostat):
    directory.mkdir()
    policy = Path('/sys/devices/system/cpu/cpu2/cpufreq').resolve()
    command = ['sudo', '-n', str(HELPER), '--cpu', '2', '--from-khz', '3300000',
               '--to-khz', '800000', '--scope', 'all', '--background-khz', '800000',
               '--rt-priority', '99', '--watch-pid', str(os.getpid()), '--',
               str(ROOT/'build/intel_static_probe'), '2', str(requested), str(policy),
               str(directory/'tsc-samples.csv')]
    with (directory/'windows.csv').open('w') as output, (directory/'helper.log').open('w') as log:
        helper = subprocess.Popen(command, stdout=output, stderr=log)
        try:
            deadline = time.monotonic() + 12
            while 'STATIC_READY' not in read(directory/'helper.log'):
                if helper.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError(f'workload did not become ready; inspect {directory}/helper.log')
                time.sleep(0.05)
            with (directory/'turbostat.txt').open('w') as metrics, (directory/'turbostat.log').open('w') as errors:
                monitor_begin = time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW)
                subprocess.run(['sudo', '-n', 'taskset', '-c', '0', turbostat,
                                '--quiet', '--cpu', '2', '--show', 'CPU,Busy%,Bzy_MHz,Avg_MHz',
                                '--interval', '1', '--num_iterations', '6'],
                               stdout=metrics, stderr=errors, check=True, timeout=15)
                monitor_end = time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW)
            (directory/'monitor-interval.txt').write_text(
                f'clock=CLOCK_MONOTONIC_RAW\nbegin_ns={monitor_begin}\nend_ns={monitor_end}\n')
            if helper.poll() is not None:
                raise RuntimeError(f'monitor outlived the fixed workload; inspect {directory}')
            status = helper.wait(timeout=35)
            if status:
                raise RuntimeError(f'helper/workload failed ({status}); inspect {directory}/helper.log')
        finally:
            if helper.poll() is None:
                helper.terminate()  # sudo forwards TERM to the guardian.
                try:
                    helper.wait(timeout=35)
                except subprocess.TimeoutExpired:
                    raise RuntimeError(f'guardian termination unconfirmed; inspect {directory}/helper.log')
    if 'HELPER_RESTORATION errors=0 child_status=0' not in read(directory/'helper.log'):
        raise RuntimeError(f'restoration not confirmed; inspect {directory}/helper.log')
    with (directory/'windows.csv').open() as stream:
        rows = list(csv.DictReader(stream))
    if len(rows) != 20 or any(r['governor'] != 'userspace' or int(r['readback_khz']) != requested for r in rows):
        raise RuntimeError(f'incomplete acquisition or changed request in {directory}')
    with (directory/'tsc-samples.csv').open() as stream:
        if sum(1 for _ in csv.DictReader(stream)) != 20000:
            raise RuntimeError(f'incomplete TSC samples in {directory}')
    observed = []
    header = None
    for line in read(directory/'turbostat.txt').splitlines():
        fields = line.split()
        if 'CPU' in fields and 'Bzy_MHz' in fields and 'Busy%' in fields:
            header = fields
        if fields and fields[0] == '2':
            if header is None or len(fields) != len(header):
                raise RuntimeError(f'unrecognized turbostat format in {directory}')
            sample = dict(zip(header, fields))
            values = (float(sample['Busy%']), float(sample['Bzy_MHz']))
            if not all(math.isfinite(value) for value in values) or values[1] <= 0:
                raise RuntimeError(f'invalid turbostat counters in {directory}')
            observed.append(values)
    if len(observed) != 6:
        raise RuntimeError(f'expected six CPU2 turbostat rows; inspect {directory}/turbostat.txt')
    # Preserve windows affected by preemption/throttling; this is an acquisition check.
    return (directory.name, requested, len(rows),
            statistics.median(float(r['cycles_thread_khz']) for r in rows),
            statistics.median(float(r['thread_cpu_fraction']) for r in rows),
            statistics.median(float(r['tsc_median']) for r in rows),
            statistics.median(r[0] for r in observed),
            statistics.median(r[1] for r in observed))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true', help='build and read CPUFreq settings')
    mode.add_argument('--run', type=Path, help='new result directory')
    parser.add_argument('--turbostat', default=shutil.which('turbostat'), help='absolute turbostat executable path')
    args = parser.parse_args()
    if os.getuid() == 0:
        parser.error('run as the regular experiment user')
    try:
        print(runpy.run_path(str(ROOT/'cpu_identity.py'))['identify'](2, 'e2136'))
    except (ValueError, OSError) as error:
        parser.error(str(error))
    if not {0, 2}.issubset(os.sched_getaffinity(0)):
        parser.error('requires CPU0 and CPU2 allowed')
    build()
    policy = Path('/sys/devices/system/cpu/cpu2/cpufreq')
    if read(policy/'scaling_driver') not in ('intel_cpufreq', 'acpi-cpufreq'):
        parser.error('requires a userspace-capable Intel CPUFreq driver')
    for path in Path('/sys/devices/system/cpu/cpufreq').glob('policy*'):
        if not read(path/'affected_cpus'):
            continue
        if ('userspace' not in read(path/'scaling_available_governors').split()
                or int(read(path/'scaling_min_freq')) > 800000):
            parser.error(f'{path}: userspace or 800 MHz request unavailable')
    if int(read(policy/'scaling_max_freq')) < 3300000:
        parser.error('CPU2 upper limit below 3.3 GHz')
    if not args.turbostat or not Path(args.turbostat).is_absolute() or not os.access(args.turbostat, os.X_OK):
        parser.error('give --turbostat /absolute/path/to/turbostat')
    print(f'turbostat={args.turbostat}; sequence_khz={SEQUENCE}; diagnostic_only=1', flush=True)
    if args.check:
        return
    out = args.run.resolve()
    out.mkdir(parents=True, exist_ok=False)
    status = out/'static-status.txt'
    status.write_text('state=running\ndiagnostic_only=1\n')
    try:
        built = (ROOT/'build/ftalat_cpufreq_helper').read_bytes()
        if HELPER.read_bytes() != built:
            raise RuntimeError('install the current guardian: bash run_ftalat.sh --install-helper')
        subprocess.run(['sudo', '-v'], check=True)
        with (out/'environment.txt').open('w') as stream:
            subprocess.run(['uname', '-srm'], stdout=stream, check=True)
            subprocess.run(['lscpu'], stdout=stream, check=True)
        for name in ('status', 'no_turbo', 'min_perf_pct', 'max_perf_pct'):
            path = Path('/sys/devices/system/cpu/intel_pstate')/name
            if path.exists():
                (out/f'intel-{name}.txt').write_text(read(path)+'\n')
        with (out/'summary.csv').open('w', newline='') as stream:
            writer = csv.writer(stream)
            writer.writerow(('stage', 'requested_khz', 'windows', 'median_cycles_thread_khz',
                             'median_thread_cpu_fraction', 'median_block_tsc_median',
                             'median_turbostat_busy_pct', 'median_turbostat_bzy_mhz'))
            for index, requested in enumerate(SEQUENCE, 1):
                print(f'STAGE {index}/6 requested_khz={requested}', flush=True)
                writer.writerow(collect_stage(out/f'{index:02d}-{requested}', requested, args.turbostat))
                stream.flush()
        status.write_text('state=diagnostic_complete\ndiagnostic_only=1\nlatency_validated=0\n')
    except BaseException:
        status.write_text('state=failed\ndiagnostic_only=1\nlatency_validated=0\n')
        raise


if __name__ == '__main__':
    main()

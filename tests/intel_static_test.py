#!/usr/bin/env python3
"""Exercise the fixed-workload entry point with simulated clocks and cycles."""
import csv
import importlib.util
from pathlib import Path
import subprocess
import tempfile
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
MOCK = r'''
#include <sched.h>
#include <stdint.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
static uint64_t fake_time;
static int fake_clock(clockid_t id, struct timespec *out) {
    (void)id; fake_time += 100000000;
    out->tv_sec = fake_time / 1000000000;
    out->tv_nsec = fake_time % 1000000000;
    return 0;
}
static ssize_t fake_read(int fd, void *buffer, size_t bytes) {
    (void)fd; static uint64_t count; count += 100000000;
    if (bytes != sizeof(count)) return -1;
    memcpy(buffer, &count, bytes); return bytes;
}
static int fake_affinity(pid_t pid, size_t bytes, const cpu_set_t *mask) {
    (void)pid; (void)bytes; (void)mask; return 0;
}
static uid_t fake_uid(void) { return 1000; }
#define clock_gettime fake_clock
#define read fake_read
#define sched_setaffinity fake_affinity
#define getuid fake_uid
#define geteuid fake_uid
'''

with tempfile.TemporaryDirectory(prefix='intel-static-test-') as temp:
    directory = Path(temp)
    (directory/'mocks.h').write_text(MOCK)
    binary = directory/'probe'
    subprocess.run(['gcc', '-D_GNU_SOURCE', '-std=gnu11', '-fgnu89-inline', '-O3',
                    '-Wall', '-Wextra', '-Werror', '-include', str(directory/'mocks.h'),
                    str(ROOT/'intel_static_probe.c'), '-o', str(binary)], check=True)
    (directory/'scaling_governor').write_text('userspace\n')
    (directory/'scaling_setspeed').write_text('800000\n')
    result = subprocess.run(['bash', '-c', 'exec "$1" 2 800000 "$2" "$3" 3>"$4"',
                             'bash', str(binary), str(directory), str(directory/'samples.csv'),
                             str(directory/'request')], text=True, capture_output=True, check=True, timeout=10)
    rows = list(csv.DictReader(result.stdout.splitlines()))
    assert len(rows) == 20
    assert all(int(row['cycles']) > 0 and float(row['cycles_thread_khz']) > 0 for row in rows)
    assert all(row['requested_khz'] == row['readback_khz'] == '800000' for row in rows)
    samples = list(csv.DictReader((directory/'samples.csv').open()))
    assert len(samples) == 20000 and all(int(row['tsc_ticks']) > 0 for row in samples)
    assert 'STATIC_READY' in result.stderr
    assert (directory/'request').read_text() == '800000'
print('PASS: fixed workload, 20 windows, 20000 TSC samples and delegated frequency write (simulated counters)')

spec = importlib.util.spec_from_file_location('intel_static', ROOT/'experiment_intel_static.py')
experiment = importlib.util.module_from_spec(spec)
spec.loader.exec_module(experiment)
instances = []


class FakeHelper:
    def __init__(self, command, stdout, stderr):
        self.status = None
        self.terminated = False
        instances.append(self)
        stderr.write('STATIC_READY cpu=2\nHELPER_RESTORATION errors=0 child_status=0\n')
        stderr.flush()
        stdout.write('governor,readback_khz,cycles_thread_khz,thread_cpu_fraction,tsc_median\n')
        stdout.write('userspace,800000,1200000,0.99,2925\n' * 20)
        stdout.flush()
        Path(command[-1]).write_text('window,sample,tsc_ticks\n' + '0,0,2925\n' * 20000)

    def poll(self):
        return self.status

    def wait(self, timeout):
        self.status = 0
        return self.status

    def terminate(self):
        self.terminated = True


def fake_monitor(command, stdout, stderr, **kwargs):
    stdout.write('CPU Avg_MHz Busy% Bzy_MHz\n' + '2 1190 99 1200\n' * 6)
    stdout.flush()


with tempfile.TemporaryDirectory(prefix='intel-static-wrapper-') as temp:
    directory = Path(temp)
    with mock.patch.object(experiment.subprocess, 'Popen', FakeHelper), \
         mock.patch.object(experiment.subprocess, 'run', fake_monitor):
        row = experiment.collect_stage(directory/'normal', 800000, '/usr/sbin/turbostat')
        assert row[1] == 800000 and row[3] == 1200000 and row[-1] == 1200
        assert not instances[-1].terminated
    with mock.patch.object(experiment.subprocess, 'Popen', FakeHelper), \
         mock.patch.object(experiment.subprocess, 'run', side_effect=RuntimeError('monitor failure')):
        try:
            experiment.collect_stage(directory/'monitor-failed', 800000, '/usr/sbin/turbostat')
            raise AssertionError('monitor failure must fail the stage')
        except RuntimeError as error:
            assert str(error) == 'monitor failure'
        assert instances[-1].terminated and instances[-1].status == 0
print('PASS: wrapper retains 1.2 GHz observation at 800 MHz request; monitor failure terminates and waits for guardian')

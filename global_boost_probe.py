#!/usr/bin/env python3
"""Diagnostic workload under the existing privilege-separated helper, not a latency benchmark."""
import os
import signal
import struct
import sys
import time


def main():
    if os.getuid() == 0 or os.geteuid() == 0:
        raise RuntimeError('The diagnostic workload must run without root privileges')
    if (len(sys.argv) != 5 or sys.argv[1:4] != ['--cpu', '2', '--background-khz']
            or sys.argv[4] not in ('1500000', '2800000')):
        raise RuntimeError('This pilot is fixed to CPU2 / 1500 and 2800 MHz')
    background = sys.argv[4]
    os.sched_setaffinity(0, {2})
    for fd, suffix in ((3, '/cpufreq/policy2/scaling_setspeed'), (4, 'anon_inode:[perf_event]')):
        if not os.readlink(f'/proc/self/fd/{fd}').endswith(suffix):
            raise RuntimeError(f'Unexpected delegated FD {fd}')
    policy = '/sys/devices/system/cpu/cpufreq/policy2/'
    base = '/sys/devices/system/cpu/cpufreq/'

    def read(name):
        with open(policy + name) as f:
            return f.read().strip()

    def attribute(path):
        with open(path) as f:
            return f.read().strip()

    backgrounds = sorted(name for name in os.listdir(base)
                         if name.startswith('policy') and name[6:].isdigit() and name != 'policy2'
                         and attribute(base + name + '/affected_cpus'))
    if not backgrounds:
        raise RuntimeError('No online background policy found')

    def background_check():
        if attribute(base + 'boost') != '0':
            raise RuntimeError('Global Boost is no longer disabled')
        active = sorted(name for name in os.listdir(base)
                        if name.startswith('policy') and name[6:].isdigit() and name != 'policy2'
                        and attribute(base + name + '/affected_cpus'))
        if active != backgrounds:
            raise RuntimeError('Background policy topology changed')
        for name in backgrounds:
            for attr, expected in (('scaling_governor', 'userspace'), ('scaling_setspeed', background), ('boost', '0')):
                if attribute(base + name + '/' + attr) != expected:
                    raise RuntimeError(f'Background configuration changed: {name}/{attr}')

    background_check()
    print(f'BACKGROUND_CHECK policies={len(backgrounds)} requested_khz={background}', file=sys.stderr, flush=True)

    def cycles():
        data = os.read(4, 8)
        if len(data) != 8:
            raise RuntimeError('Short perf cycles read')
        return struct.unpack('Q', data)[0]

    def busy_until(deadline):
        value = 1
        while time.monotonic() < deadline:
            # Bounded batches keep this thread active; this is not the author workload.
            for _ in range(500):
                value = (value * 1664525 + 1013904223) & 0xffffffff
        return value

    print('# diagnostic_only=1; task cycles / actual thread CPU time; unscaled perf counter', flush=True)
    print('stage,requested_khz,window,wall_ns,thread_cpu_ns,cycles,thread_cpu_fraction,thread_cpu_khz,governor,readback_khz,policy_boost,accepted,window_start_ns,window_end_ns,background_ok', flush=True)
    passed = True
    for stage, requested in enumerate((2800000, 1500000, 2800000), 1):
        background_check()
        os.lseek(3, 0, os.SEEK_SET)
        payload = str(requested).encode()
        if os.write(3, payload) != len(payload):
            raise RuntimeError('Short frequency request write')
        busy_until(time.monotonic() + 1.0)  # Exclude the first second from the steady-state gate.
        good = 0
        for window in range(10):
            w0, t0, c0 = time.monotonic_ns(), time.thread_time_ns(), cycles()
            busy_until(time.monotonic() + 0.3)
            c1, t1, w1 = cycles(), time.thread_time_ns(), time.monotonic_ns()
            wall, thread, count = w1 - w0, t1 - t0, c1 - c0
            if count <= 0:
                raise RuntimeError('Delegated cycles counter did not advance; no valid frequency estimate')
            fraction = thread / wall
            khz = count * 1e6 / thread
            governor, readback, boost = read('scaling_governor'), read('scaling_setspeed'), read('boost')
            background_check()
            accepted = (0.90 <= fraction <= 1.01 and abs(khz / requested - 1) <= 0.05
                        and governor == 'userspace' and readback == str(requested) and boost == '0')
            good += accepted
            print(f'{stage},{requested},{window},{wall},{thread},{count},{fraction:.6f},{khz:.0f},'
                  f'{governor},{readback},{boost},{int(accepted)},{w0},{w1},1', flush=True)
        stage_pass = good >= 9
        passed &= stage_pass
        print(f'STATIC_STAGE stage={stage} requested_khz={requested} accepted={good}/10 pass={int(stage_pass)}', file=sys.stderr, flush=True)
    print(f'STATIC_CHECK pass={int(passed)}; diagnostic gate, not latency validation', file=sys.stderr, flush=True)
    return 0 if passed else 1


if __name__ == '__main__':
    def timed_out(signum, frame):
        print('STATIC_CHECK ERROR: diagnostic timed out after 25 seconds', file=sys.stderr, flush=True)
        raise SystemExit(124)

    # Keep the timeout in this process: an external timeout forks a workload that
    # is not the task to which the inherited perf FD4 is attached (inherit=0).
    signal.signal(signal.SIGALRM, timed_out)
    signal.alarm(25)
    try:
        sys.exit(main())
    except (OSError, RuntimeError) as error:
        sys.exit(f'STATIC_CHECK ERROR: {error}')
    finally:
        signal.alarm(0)

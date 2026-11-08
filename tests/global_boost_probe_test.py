#!/usr/bin/env python3
"""Run the actual diagnostic with simulated counters, time and delegated FDs."""
import contextlib
import importlib.util
import io
import struct
import types
from pathlib import Path

source = Path(__file__).resolve().parents[1] / 'global_boost_probe.py'


def exercise(wrong_frequency=False, cpu_fraction=1.0, boost='0', frozen_counter=False, background_changed=False, background=1500000):
    spec = importlib.util.spec_from_file_location('probe_test', source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    state = {'now': 0.0, 'cycles': 0.0, 'request': 1500000, 'writes': []}

    def monotonic():
        state['now'] += .01
        khz = 5030000 if wrong_frequency else state['request']
        state['cycles'] += .01 * cpu_fraction * khz * 1000
        return state['now']

    def write(fd, data):
        assert fd == 3
        state['request'] = int(data)
        state['writes'].append(int(data))
        return len(data)

    def read(fd, size):
        assert (fd, size) == (4, 8)
        return struct.pack('Q', 0 if frozen_counter else int(state['cycles']))

    def attribute(path):
        name = Path(path).name
        target = '/policy2/' in path
        request = str(state['request']) if target else (str(2800000 if background == 1500000 else 1500000) if background_changed and state['writes'] else str(background))
        return io.StringIO({'scaling_governor': 'userspace', 'scaling_setspeed': request,
                           'boost': boost if target else '0', 'affected_cpus': '2' if target else '0'}[name])

    def affinity(pid, cpus):
        assert pid == 0 and cpus == {2}

    module.os = types.SimpleNamespace(getuid=lambda: 1000, geteuid=lambda: 1000,
        sched_setaffinity=affinity, readlink=lambda path: '/sys/devices/system/cpu/cpufreq/policy2/scaling_setspeed'
        if path.endswith('/3') else 'anon_inode:[perf_event]', read=read, write=write,
        lseek=lambda fd, offset, whence: 0, SEEK_SET=0, listdir=lambda path: ['boost', 'policy0', 'policy2'])
    module.time = types.SimpleNamespace(monotonic=monotonic, monotonic_ns=lambda: int(state['now'] * 1e9),
        thread_time_ns=lambda: int(state['now'] * cpu_fraction * 1e9))
    module.open = attribute
    module.sys = types.SimpleNamespace(argv=['probe', '--cpu', '2', '--background-khz', str(background)], stderr=io.StringIO())
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        try:
            status = module.main()
        except RuntimeError as error:
            assert (frozen_counter and 'counter did not advance' in str(error)) or (background_changed and 'Background configuration changed' in str(error))
            assert state['writes'] == [2800000]
            return
    assert not frozen_counter, 'A frozen counter was accepted as a frequency measurement'
    assert state['writes'] == [2800000, 1500000, 2800000]
    rows = [line for line in out.getvalue().splitlines() if line and line[0].isdigit()]
    assert len(rows) == 30
    expected_pass = not wrong_frequency and cpu_fraction >= .9 and boost == '0'
    assert status == (0 if expected_pass else 1), module.sys.stderr.getvalue()
    assert f'STATIC_CHECK pass={int(expected_pass)};' in module.sys.stderr.getvalue()


exercise()
exercise(background=2800000)
exercise(background=2800000, background_changed=True)
exercise(wrong_frequency=True)
exercise(cpu_fraction=.5)
exercise(boost='1')
exercise(frozen_counter=True)
exercise(background_changed=True)
print('PASS: actual background-low probe: 2800/1500/2800, active-window timing, frozen counter and changed background rejection')

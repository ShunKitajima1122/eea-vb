#!/usr/bin/env python3
"""Real response orchestrator with fake guardian/metadata and real raw fixtures."""
import importlib.util
import os
from pathlib import Path
import shutil
import types


def check(root, fixtures, base):
    base.mkdir();source = base/'source';source.mkdir();(source/'build').mkdir()
    for name in ('analyze_frequency_response.py',):
        shutil.copy2(root/name, source/name)
    (source/'SHA256SUMS').write_text('test-source\n')
    (source/'build/frequency_response').write_text('fake-binary\n')
    helper = base/'helper';helper.write_text('helper bytes\n')
    (source/'build/ftalat_hotplug_helper').write_bytes(helper.read_bytes())
    nominal = base/'nominal';nominal.write_text('4200\n')
    boot = base/'boot';boot.write_text('boot\n')
    online = base/'online';online.write_text('0-15\n')
    spec = importlib.util.spec_from_file_location('response_wrapper', root/'frequency_response.py')
    m = importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
    m.ROOT = source;m.os = types.SimpleNamespace(geteuid=lambda: 1000, getpid=os.getpid)
    m.Path = lambda name: {'/sys/devices/system/cpu/cpu2/acpi_cppc/nominal_freq': nominal,
                           '/proc/sys/kernel/random/boot_id': boot,
                           '/sys/devices/system/cpu/online': online}.get(str(name), Path(name))
    def topology():
        assert online.read_text().strip() == '0-15'
    support = dict(initial_topology=topology, trusted_helper=lambda: None,
                   HELPER=helper, topology_snapshot=lambda: {})
    actual_run_path = m.runpy.run_path
    def load(path):
        name = Path(path).name
        if name == 'offline_contrast.py':
            return support
        if name == 'background_dependency.py':
            return {'context': lambda *args: None}
        return actual_run_path(path)
    m.runpy = types.SimpleNamespace(run_path=load)
    calls = [];control = {'failure': None}
    def run(command, **kwargs):
        if command[0] in ('bash', 'sha256sum') or command[:2] == ['sudo', '-v']:
            return types.SimpleNamespace(returncode=0)
        if command[0] in ('git', 'gcc'):
            return types.SimpleNamespace(returncode=0, stdout='identity\n')
        if command[-1] == '--check':
            return types.SimpleNamespace(returncode=-4 if control['failure'] == 'rdpru' else 0,
                                         stdout='', stderr='RDPRU_CHECK pass=1 fake=1\n')
        assert command[:3] == ['sudo', '-n', '--'] and command[3] == str(helper)
        assert command[command.index('--watch-pid')+1] == str(os.getpid())
        args = command[command.index('--', 4)+1:]
        binary, a, b, window, count, post, top, marker, *background = args
        assert marker == 'frequency-response-v1' and (window, count, post) == ('100', '2', '50')
        assert ('--offline-background' in command) == (top == 'offline')
        calls.append((int(a), int(b), top))
        kwargs['stdout'].write((fixtures[(int(a), int(b))]/'windows.csv').read_text())
        log = ('BOOST_RESTORATION errors=0\nHELPER_RESTORATION errors=0 child_status=0\n'
               f'FREQUENCY_RESPONSE_COMPLETE trials=2 rows=1160 topology={top} start_khz={a} target_khz={b}\n')
        if top == 'offline':
            log += 'HOTPLUG_DURING online=0,2\nHOTPLUG_RESTORATION errors=0\n'
        idle = next((flag for flag in ('--idle-c2', '--idle-shallow') if flag in command), None)
        if idle:
            assert top == 'online' and background == ['2800000']
            assert command[command.index('--background-khz')+1] == '2800000'
            log += 'IDLE_RESTORATION errors=0\nIDLE_INTERVAL elapsed_us=10000\n'
            for cpu in set(range(1, 16)) - {2}:
                disabled = int(idle == '--idle-shallow')
                log += f'IDLE_CPU_INTERVAL cpu={cpu} elapsed_us=10000\n'
                log += f'IDLE_DELTA cpu={cpu} state=2 name=C2 disable={disabled} usage={1-disabled} time_us={1000*(1-disabled)}\n'
        rc = 0
        if control['failure'] == 'restore' and top == 'offline':
            log = log.replace('HOTPLUG_RESTORATION errors=0', 'HOTPLUG_RESTORATION errors=1');rc = 1
        if control['failure'] == 'child':
            log = log.replace('child_status=0', 'child_status=1');rc = 1
        kwargs['stderr'].write(log)
        return types.SimpleNamespace(returncode=rc)
    m.subprocess = types.SimpleNamespace(run=run, DEVNULL=-3, CalledProcessError=RuntimeError, TimeoutExpired=TimeoutError)
    args = types.SimpleNamespace(topology='both', window_us=100, trials=2, post_ms=50, tolerance_pct=2, hold_us=1000)
    settings = m.plan(args)
    assert m.run(base/'complete', settings) == 0 and len(calls) == 8
    assert len((base/'complete/response-summary.csv').read_text().splitlines()) == 17
    assert 'acquisition_complete=1' in (base/'complete/response-status.txt').read_text()
    idle_args = types.SimpleNamespace(**dict(vars(args), topology='online', background_idle='compare-reverse', background_khz=2800000))
    idle_settings = m.plan(idle_args)
    calls.clear()
    assert m.run(base/'idle', idle_settings) == 0 and len(calls) == 8
    assert idle_settings['conditions'][0]['idle_mode'] == 'c2'
    evidence = (base/'idle/01-online-c2-1500000-to-1500000/idle-evidence.json').read_text()
    assert '"c2_cpus_with_time": 14' in evidence
    assert '"idle_evidence_ok": 1' in evidence
    shallow = base/'idle/05-online-shallow-1500000-to-1500000'
    lines = (shallow/'helper.log').read_text().splitlines()
    contaminated = [line.replace('cpu=1 state=2 name=C2 disable=1 usage=0 time_us=0',
                                 'cpu=1 state=2 name=C2 disable=1 usage=1 time_us=20000') for line in lines]
    result = m.idle_evidence(contaminated, 'shallow', shallow)
    assert result['idle_evidence_ok'] == 0
    assert result['shallow_cpus_with_c2_delta'] == result['c2_cpus_over_interval'] == 1
    for failure, number in (('child', 1), ('restore', 5), ('rdpru', 0)):
        calls.clear();control['failure'] = failure
        try:
            m.run(base/failure, settings)
            raise AssertionError('unsafe continuation')
        except ValueError:
            assert len(calls) == number
            if failure == 'rdpru':
                assert not (base/failure).exists()
            else:
                assert 'state=failed' in (base/failure/'response-status.txt').read_text()
    calls.clear();control['failure'] = None
    nominal.write_text('4000\n')
    try:
        m.run(base/'wrong-nominal', settings)
        raise AssertionError('wrong reference accepted')
    except ValueError:
        assert not calls
    print('PASS: actual response orchestrator controls/directions/topologies, PID-bound helper, RDPRU-before-settings and failure/restoration stop')

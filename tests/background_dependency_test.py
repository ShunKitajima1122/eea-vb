#!/usr/bin/env python3
"""Exercise actual orchestration/report with fake child processes; no sudo/settings."""
import csv
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path
import tempfile
import types

root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('dependency', root / 'background_dependency.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


with tempfile.TemporaryDirectory(prefix='background-dependency-') as td:
    base = Path(td)
    calls = []
    mode = {'failure': None}
    actual_os = m.os
    m.os = types.SimpleNamespace(geteuid=lambda: 1000, getpid=os.getpid)
    m.context = lambda out, phase: write(out / (phase + '.context'), 'boundary-only\n')

    def child(command, **kwargs):
        if command[0] == 'git':
            return types.SimpleNamespace(returncode=0, stdout='test-commit\n')
        assert command[:1] == ['bash']
        assert command[2] == '--background-khz'
        background, action = command[3:5]
        calls.append((background, action))
        out = Path(command[-1])
        out.mkdir()
        condition = f'background_khz={background}\n'
        write(out / 'conditions.txt', condition)
        write(out / 'identity.txt', 'same-source-boot-helper\n')
        if action == '--check':
            write(out / 'exit-status.txt', '0\n')
            write(out / 'helper.log', 'STATIC_CHECK pass=1; fake\nBOOST_RESTORATION errors=0\nHELPER_RESTORATION errors=0 child_status=0\n')
            write(out / 'msr-check.txt', 'MSR_STATIC_CHECK pass=1 reference_khz=4200000\n')
            return types.SimpleNamespace(returncode=1 if mode['failure'] == 'check' else 0)
        assert action == '--compare'
        any_empty = False
        rows = []
        for strategy in ('iqr-stable', 'wait-5ms'):
            for direction in ('forward', 'reverse'):
                folder = out / strategy / direction
                empty = background == '2800000' and direction == 'reverse'
                state = 'no_samples' if empty else 'complete'
                any_empty |= empty
                rows.append(f'{strategy},{direction},{state}\n')
                log = f'ADAPTED_BACKGROUND khz={background}\nBOOST_RESTORATION errors=0\nHELPER_RESTORATION errors=0 child_status=0\n'
                if mode['failure'] == 'restore':
                    log = log.replace('BOOST_RESTORATION errors=0', 'BOOST_RESTORATION errors=1')
                write(folder / 'helper.log', log)
                write(folder / 'measurement-status.txt', f'state={state}\n')
                write(folder / 'trials.csv', 'trial,accepted,reason_mask\n' +
                      ''.join(f'{i},{0 if empty else 1},{2 if empty else 0}\n' for i in range(100)))
                summary = 'filter,completed_rows,accepted,min_us,mean_us,max_us\n'
                for name, count in [('raw_valid', 100), ('author_shift_minus_1', 99), ('paper_invalid_and_next', 100)]:
                    summary += f'{name},100,0,,,\n' if empty else f'{name},100,{count},1,2,3\n'
                write(folder / 'summary.csv', summary)
        write(out / 'comparison.csv', 'strategy,direction,state\n' + ''.join(rows))
        write(out / 'comparison-status.txt', f'state={"no_samples" if any_empty else "complete"}\nmethod=adapted_v9\npaper_equivalent=0\nexit_status={2 if any_empty else 0}\n')
        return types.SimpleNamespace(returncode=2 if any_empty else 0)

    m.subprocess = types.SimpleNamespace(run=child, STDOUT=-2)
    out = base / 'abba'
    assert m.run(out, 'abba') == 2
    assert [b for b, action in calls if action == '--check'] == ['1500000', '2800000', '2800000', '1500000']
    assert len(calls) == 8
    with (out / 'dependency-summary.csv').open() as stream:
        summaries = list(csv.DictReader(stream))
    assert len(summaries) == 48
    assert all(r['accepted'] == '0' and r['mean_us'] == '' for r in summaries if r['background_khz'] == '2800000' and r['direction'] == 'reverse')
    assert 'state=no_samples' in (out / 'dependency-status.txt').read_text()
    original = (out / 'plan.json').read_bytes()
    try:
        m.run(out, 'abba')
        raise AssertionError('overwrote old results')
    except FileExistsError:
        assert (out / 'plan.json').read_bytes() == original
    calls.clear()
    assert m.run(base / 'baab', 'baab') == 2
    assert [b for b, a in calls if a == '--check'] == ['2800000', '1500000', '1500000', '2800000']
    # Reject corrupted conditions, missing trials, missing restoration and mixed identities.
    block = out / 'block-01-bg-1500000'
    for path, bad in [(block / 'comparison/conditions.txt', 'background_khz=2800000\n'),
                      (block / 'comparison/iqr-stable/forward/trials.csv', 'trial,accepted,reason_mask\n'),
                      (block / 'check/helper.log', 'STATIC_CHECK pass=1; fake\n'),
                      (block / 'check/identity.txt', 'another-boot\n')]:
        old = path.read_text()
        path.write_text(bad)
        try:
            m.report(out)
            raise AssertionError('corrupt result accepted')
        except ValueError:
            pass
        path.write_text(old)
    for failure, expected_calls in [('check', 1), ('restore', 2)]:
        calls.clear()
        mode['failure'] = failure
        failed = base / failure
        try:
            m.run(failed, 'abba')
            raise AssertionError('continued after failed check/restoration')
        except ValueError:
            assert len(calls) == expected_calls
            assert 'state=failed' in (failed / 'dependency-status.txt').read_text()

    # Actual kernel parent-death behavior, with an unprivileged sleeping child.
    m.os = actual_os
    launcher = base / 'launcher.py'
    launcher.write_text('''import importlib.util, pathlib, subprocess, os, sys, time
spec=importlib.util.spec_from_file_location('dependency',sys.argv[1]);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
child="import pathlib,sys,time;pathlib.Path(sys.argv[1]).write_text('ready');time.sleep(2);pathlib.Path(sys.argv[2]).write_text('unexpected')"
subprocess.Popen([sys.executable,'-c',child,sys.argv[2],sys.argv[3]],preexec_fn=m.parent_guard(os.getpid()))
while not pathlib.Path(sys.argv[2]).exists(): time.sleep(.01)
print('ready',flush=True)
time.sleep(30)
''')
    ready, survived = base / 'ready', base / 'survived'
    parent = subprocess.Popen([sys.executable, str(launcher), str(root / 'background_dependency.py'),
                               str(ready), str(survived)], stdout=subprocess.PIPE, text=True)
    try:
        import select
        assert select.select([parent.stdout], [], [], 5)[0], 'parent guard child did not start'
        assert parent.stdout.readline().strip() == 'ready'
        parent.kill()
        parent.wait(timeout=5)
        time.sleep(2.2)
        assert not survived.exists(), 'child continued after orchestrator died'
    finally:
        if parent.poll() is None:
            parent.kill()
            parent.wait(timeout=5)

print('PASS: background dependency ABBA/BAAB, no-sample continuation, identities, complete reports, failure stop and no overwrite')

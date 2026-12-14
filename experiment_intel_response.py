#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Intel single-write response with concurrent PMU and timed ADD observations."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
common = runpy.run_path(str(ROOT / 'experiment_intel_periodic.py'))
HELPER = common['HELPER']
BUILD = ROOT / 'build'
BINARY = BUILD / 'intel_response'
LOW = 1500000
BACKGROUND = 800000
TSC_BINARY = BUILD / 'intel_tsc'
TSC_ANALYSIS = ROOT / 'analyze_intel_tsc.py'
TSC_PROTOCOL = 'intel-tsc-v1'
ANALYSIS = ROOT / 'analyze_intel_response.py'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path, obj):
    path.write_text(json.dumps(obj, indent=2, sort_keys=True, allow_nan=False) + '\n')


def snapshot(args):
    cpu = args.cpu
    if not 0 <= cpu < 1024:
        raise ValueError('invalid target CPU')
    identify = runpy.run_path(str(ROOT / 'cpu_identity.py'))['identify']
    high = 2300000 if identify(cpu, 'intel-response')['model'] == 78 else 2800000
    info = common['preflight'](cpu, 'all', BACKGROUND,
                               profile='intel-response', high=high)
    controls = [LOW, 2000000, 2100000, high] + ([2050000] if args.midpoint else [])
    if args.tsc:
        controls = list(range(LOW, high+1, 100000))
    flags = set(Path('/proc/cpuinfo').read_text().split())
    if not {'constant_tsc', 'nonstop_tsc', 'rdtscp'} <= flags:
        raise ValueError('require constant_tsc, nonstop_tsc and rdtscp')
    target = Path(info['policy'])
    table = target/'scaling_available_frequencies'
    if table.exists() and table.read_text().strip():
        if not set(map(str, controls)) <= set(table.read_text().split()):
            raise ValueError('control or endpoint absent from the frequency table')
    policies = {}
    for p in [target, *(target.parent/name for name in info['background_policies'])]:
        cfg = {k: (p/k).read_text().strip() for k in (
            'scaling_min_freq', 'scaling_max_freq', 'scaling_driver', 'scaling_governor',
            'related_cpus', 'affected_cpus')}
        if cfg['scaling_governor'] == 'userspace':
            cfg['scaling_setspeed'] = int((p/'scaling_setspeed').read_text())
        policies[p.name] = cfg
    online = (common['SYS_CPU']/'online').read_text().strip()
    covered = set()
    for name, cfg in policies.items():
        affected = common['cpu_list'](cfg['affected_cpus'])
        if covered & affected:
            raise ValueError(f'{name}: overlapping CPU policies')
        covered.update(affected)
    if covered != common['cpu_list'](online):
        raise ValueError('require policy coverage for every online CPU')
    info.update(protocol=TSC_PROTOCOL if args.tsc else 'intel-response-v1', high=high, controls=controls,
                window_us=0 if args.tsc else args.window_us, policies=policies,
                online=online,
                source_sha256=digest(ROOT/'SHA256SUMS'))
    return info


def plotter(tsc=False):
    uv = shutil.which('uv') or str(Path.home()/'.local/bin/uv')
    return [uv, 'run', '--offline', '--no-project', '--python', sys.executable,
            '--with', 'matplotlib>=3.7,<4', '--with', 'numpy>=1.24,<3',
            'python', '-I', '-B', str(TSC_ANALYSIS if tsc else ANALYSIS)]


def analyze(out, trial=0):
    tsc = json.loads((out/'settings.json').read_text())['environment']['protocol'] == TSC_PROTOCOL
    subprocess.run([*plotter(tsc), str(out), str(trial)], check=True,
                   env=dict(os.environ,OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1'))


def verify_pilot(path, info):
    meta = json.loads((path/'settings.json').read_text())
    status = json.loads((path/'status.json').read_text())
    summary = json.loads((path/'summary.json').read_text())
    if (meta != dict(environment=info, trials=10) or not status.get('restored')
            or not status.get('complete') or not summary['ready']
            or status['capture_sha256'] != digest(path/'capture.csv')
            or status['summary_sha256'] != digest(path/'summary.json')
            or json.loads((path/'after.json').read_text()) != info
            or 'HELPER_RESTORATION errors=0 child_status=0' not in (path/'helper.log').read_text().splitlines()):
        raise ValueError('need a passing pilot with matching boot, settings, code and restoration')


def verify_pmu(path, info):
    pmu = dict(info, protocol='intel-response-v1', window_us=10,
               controls=[LOW, 2000000, 2100000, info['high']], binary_sha256=digest(BINARY))
    verify_pilot(path, pmu)
    if not json.loads((path/'summary.json').read_text())['controls_100mhz_resolved']:
        raise ValueError('PMU controls not separated')


def command(info, n):
    tsc = info['protocol'] == TSC_PROTOCOL
    child = ([str(TSC_BINARY), str(info['cpu']), str(info['high']), str(n)] if tsc else
             [str(BINARY), str(info['cpu']), str(info['high']), str(info['window_us']),
              str(n), str(int(2050000 in info['controls']))])
    return ['timeout', '--foreground', '--signal=TERM', '50s', 'sudo', '-n', '--', str(HELPER),
            '--cpu', str(info['cpu']), '--from-khz', str(LOW), '--to-khz', str(info['high']),
            '--scope', 'all', '--background-khz', str(BACKGROUND),
            '--no-cycles' if tsc else '--cycles-times', '--rt-priority', '0',
            '--watch-pid', str(os.getpid()), '--', *child]


def background_matches(info, lines):
    expected = set(info['background_policies'])
    applied = {f"policy{line.split()[1][3:]}" for line in lines
               if line.startswith('POLICY id=') and line.endswith(f' baseline={BACKGROUND}')}
    return (bool(expected) and expected <= applied
            and f'BACKGROUND requested_khz={BACKGROUND} policies={len(expected)}' in lines
            and any(f' scope=all policies={len(expected)+1} recovery=' in line for line in lines))


def capture(args, out, info, n):
    out.mkdir(mode=0o700)
    save(out/'settings.json', dict(environment=info, trials=n))
    state = dict(complete=False, restored=False)
    save(out/'status.json', state)
    with (out/'capture.csv').open('xb') as raw, (out/'helper.log').open('xb') as log:
        proc = subprocess.run(command(info, n), stdout=raw, stderr=log)
    lines = (out/'helper.log').read_text(errors='replace').splitlines()
    try:
        after = snapshot(args)
        after.update(binary_sha256=digest(TSC_BINARY if info['protocol'] == TSC_PROTOCOL else BINARY), helper_sha256=digest(HELPER))
        save(out/'after.json', after)
    except (ValueError, OSError) as e:
        raise ValueError(f'restoration unconfirmed: see {out}/helper.log and settings.json') from e
    state['restored'] = after == info and 'HELPER_RESTORATION errors=0 child_status=0' in lines
    save(out/'status.json', state)
    expected = 3*len(info['controls']) + 2*n
    if (proc.returncode or not state['restored']
            or f"CONTROLLER cpu={info['controller_cpu']}" not in lines
            or f"RESPONSE_COMPLETE trials={expected} cpu={info['cpu']} window_us={info['window_us']}" not in lines
            or not background_matches(info, lines)):
        raise ValueError(f'STOP: run or restoration unconfirmed. Inspect {out}/helper.log and settings.json')
    state['capture_sha256'] = digest(out/'capture.csv')
    save(out/'status.json', state)
    analyze(out)
    state.update(complete=True, summary_sha256=digest(out/'summary.json'))
    save(out/'status.json', state)
    summary = json.loads((out/'summary.json').read_text())
    if info['protocol'] != TSC_PROTOCOL and not summary['controls_100mhz_resolved']:
        print('WARNING: 2.0 and 2.1 GHz control distributions overlap. Avoid step-size claims.', file=sys.stderr)
    if not summary['ready']:
        raise ValueError('quality/control check failed; retain data, inspect summary.json, do not proceed')


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    action = ap.add_mutually_exclusive_group(required=True)
    action.add_argument('--check', action='store_true')
    action.add_argument('--pilot', type=Path, metavar='NEW_DIRECTORY')
    action.add_argument('--run', type=Path, nargs=2, metavar=('PILOT','NEW_DIRECTORY'))
    action.add_argument('--plot', type=Path, metavar='RESULT')
    ap.add_argument('--trial', type=int, default=0)
    ap.add_argument('--cpu', type=int, default=2)
    ap.add_argument('--window-us', type=int, choices=[5,10])
    ap.add_argument('--tsc', action='store_true', help='continuous 1024 ADD with TSC only')
    ap.add_argument('--pmu-pilot', type=Path, help='passing 10 us PMU verification for --tsc')
    ap.add_argument('--allow-all-policies', action='store_true',
                    help='authorize 800 MHz requests on all non-target policies including the controller')
    ap.add_argument('--midpoint', action='store_true')
    args = ap.parse_args()
    if args.tsc and (args.window_us or args.midpoint):
        ap.error('--tsc uses continuous samples and a 100 MHz grid')
    if args.pmu_pilot and not args.tsc:
        ap.error('--pmu-pilot requires --tsc')
    args.window_us = args.window_us or 5
    if os.geteuid() == 0:
        ap.error('run as a regular user')
    if args.plot:
        return analyze(args.plot.resolve(), args.trial)
    if args.trial:
        ap.error('--trial requires --plot')
    subprocess.run(['sha256sum','--quiet','-c','SHA256SUMS'],cwd=ROOT,check=True)
    info = snapshot(args)
    if args.check:
        print(json.dumps(info, indent=2))
        return
    if not args.allow_all_policies:
        ap.error('measurement requires --allow-all-policies (800 MHz on all non-target CPUs)')
    common['verify_helper'](BUILD)
    info.update(binary_sha256=digest(TSC_BINARY if args.tsc else BINARY), helper_sha256=digest(HELPER))
    if args.tsc:
        if not args.pmu_pilot:
            ap.error('--tsc measurement requires --pmu-pilot')
        verify_pmu(args.pmu_pilot, info)
    if args.run:
        verify_pilot(args.run[0], info)
    subprocess.run([*plotter(args.tsc), '--check'], check=True)
    out = (args.run[1] if args.run else args.pilot).resolve()
    if shutil.disk_usage(out.parent).free < 512*1024**2:
        raise ValueError('need 512 MiB of free space')
    capture(args, out, info, 100 if args.run else 10)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        sys.exit(f'RESPONSE_ERROR: {error}')

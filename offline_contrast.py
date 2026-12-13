#!/usr/bin/env python3
"""Fixed 2.8GHz path and 1.5->2.8->1.5GHz contrast, online vs CPU0/CPU2 only."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import stat
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
HELPER = Path('/usr/local/libexec/ftalat-hotplug-helper')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def trusted_helper():
    for directory in (Path('/'), Path('/usr'), Path('/usr/local'), HELPER.parent):
        st = directory.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o022:
            raise ValueError('Untrusted helper directory')
    st = HELPER.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o6022 or not os.access(HELPER, os.X_OK):
        raise ValueError('Untrusted helper')
    if subprocess.check_output([str(HELPER), '--version'], text=True).splitlines()[0] != 'ftalat-hotplug-1':
        raise ValueError('Dedicated hotplug helper required')


def initial_topology():
    base = Path('/sys/devices/system/cpu')
    if (base/'online').read_text().strip() != '0-15':
        raise ValueError('This contrast requires all 16 CPUs initially online; do not manually offline first')
    if not {0, 2}.issubset(os.sched_getaffinity(0)):
        raise ValueError('Caller must be allowed to run on CPU0 and CPU2')
    if 'AMD EPYC 9175F' not in Path('/proc/cpuinfo').read_text():
        raise ValueError('EPYC 9175F required')
    for cpu in range(16):
        if (base/f'cpu{cpu}/topology/thread_siblings_list').read_text().strip() != str(cpu):
            raise ValueError('SMT must already be disabled')


def matrix(offline_first):
    topologies = ('offline', 'online') if offline_first else ('online', 'offline')
    return [(mode, topology) for mode in ('fixed-path', 'transition') for topology in topologies]


def topology_snapshot():
    result = {}
    for cpu in range(16):
        base = Path(f'/sys/devices/system/cpu/cpu{cpu}')
        item = {}
        for name in ('physical_package_id', 'die_id', 'core_id', 'thread_siblings_list'):
            try:
                item[name] = (base/'topology'/name).read_text().strip()
            except OSError:
                item[name] = None
        item['l3_shared_cpu_lists'] = []
        for cache in sorted((base/'cache').glob('index*')):
            try:
                if (cache/'level').read_text().strip() == '3':
                    item['l3_shared_cpu_lists'].append((cache/'shared_cpu_list').read_text().strip())
            except OSError:
                pass
        result[str(cpu)] = item
    return result


def run(out, strategy, offline_first):
    if os.geteuid() == 0:
        raise ValueError('Run without sudo; only the dedicated helper is privileged')
    initial_topology()
    trusted_helper()
    subprocess.run(['bash', str(ROOT/'build_offline_probe.sh')], check=True)
    if digest(ROOT/'build/ftalat_hotplug_helper') != digest(HELPER):
        raise ValueError('Helper bytes differ; run bash build_offline_probe.sh --install-helper')
    subprocess.run(['sha256sum', '-c', 'SHA256SUMS'], cwd=ROOT, stdout=subprocess.DEVNULL, check=True)
    support = runpy.run_path(str(ROOT/'background_dependency.py'))
    analyzer = runpy.run_path(str(ROOT/'analyze_adapted.py'))['analyze']
    subprocess.run(['bash', str(ROOT/'plot_results.sh'), '--check'], check=True)
    out.mkdir(mode=0o700)
    plan = {'method': 'offline_contrast_v1', 'paper_equivalent': 0, 'strategy': strategy,
            'conditions': matrix(offline_first), 'offline_keep': [0, 2], 'original_online': '0-15',
            'fixed_trial_frequency_writes': 0, 'thermal_control': False}
    (out/'plan.json').write_text(json.dumps(plan, indent=2)+'\n')
    boot = Path('/proc/sys/kernel/random/boot_id').read_text()
    identity = (boot, digest(ROOT/'SHA256SUMS'), digest(HELPER))
    (out/'identity.json').write_text(json.dumps(identity)+'\n')
    (out/'topology.json').write_text(json.dumps(topology_snapshot(), indent=2)+'\n')
    for name, command in [('git-commit.txt', ['git', '-C', str(ROOT), 'rev-parse', 'HEAD']),
                          ('git-status.txt', ['git', '-C', str(ROOT), 'status', '--porcelain=v1'])]:
        result = subprocess.run(command, capture_output=True, text=True)
        (out/name).write_text(result.stdout if result.returncode == 0 else 'unavailable\n')
    (out/'source-checksums.txt').write_bytes((ROOT/'SHA256SUMS').read_bytes())
    for name in ('offline_probe', 'tsc_calibrate'):
        shutil.copy2(ROOT/'build'/name, out/name)
    (out/'binaries.sha256').write_text(''.join(digest(path)+'  '+str(path)+'\n' for path in (out/'offline_probe', out/'tsc_calibrate', HELPER)))
    (out/'compiler.txt').write_text(subprocess.check_output(['gcc', '--version'], text=True))
    subprocess.run(['sudo', '-v'], check=True)
    rows = []
    finished = False
    try:
        overall = 0
        for index, (mode, topology) in enumerate(matrix(offline_first), 1):
            initial_topology()
            subprocess.run(['sha256sum', '-c', 'SHA256SUMS'], cwd=ROOT, stdout=subprocess.DEVNULL, check=True)
            if (Path('/proc/sys/kernel/random/boot_id').read_text(), digest(ROOT/'SHA256SUMS'), digest(HELPER)) != identity:
                raise ValueError('Boot/source/helper changed between conditions')
            folder = out/f'{index:02d}-{mode}-{topology}';folder.mkdir()
            print(f'CONDITION {index}/4 mode={mode} topology={topology}', flush=True)
            support['context'](folder, 'before')
            with (folder/'tsc.csv').open('w') as data, (folder/'tsc.txt').open('w') as log:
                subprocess.run([str(out/'tsc_calibrate'), '2'], stdout=data, stderr=log, check=True)
            conversion = dict(line.split('=', 1) for line in (folder/'tsc.txt').read_text().splitlines() if '=' in line)
            command = ['sudo', '-n', '--', str(HELPER), '--cpu', '2', '--from-khz', '1500000',
                       '--to-khz', '2800000', '--scope', 'all', '--background-khz', '1500000',
                       '--rt-priority', '0', '--boost-off-all', '--watch-pid', str(os.getpid())]
            if topology == 'offline':
                command += ['--offline-background']
            command += ['--', str(out/'offline_probe'), mode, topology, strategy,
                        str(folder/'calibration-samples.csv'), str(folder/'raw.txt'), str(folder/'trials.csv'), 'offline-probe-v1']
            # The helper watches THIS user process via pidfd. No root shell, no
            # generic hotplug commands, and no hotplug during the measurement.
            with (folder/'probe.csv').open('w') as data, (folder/'helper.log').open('w') as log:
                result = subprocess.run(command, stdout=data, stderr=log)
            (folder/'child-exit-status.txt').write_text(str(result.returncode)+'\n')
            support['context'](folder, 'after')
            lines = (folder/'helper.log').read_text().splitlines()
            required = ['BOOST_RESTORATION errors=0', 'HELPER_RESTORATION errors=0 child_status=0',
                        f'OFFLINE_PROBE_COMPLETE mode={mode} topology={topology} trials=100 probe_rows=566']
            if topology == 'offline':
                required += ['HOTPLUG_DURING online=0,2', 'HOTPLUG_RESTORATION errors=0']
            if result.returncode or any(marker not in lines for marker in required):
                raise ValueError(f'Child/restoration failed: {folder}/helper.log. Stop and verify restoration')
            if Path('/sys/devices/system/cpu/online').read_text().strip() != '0-15':
                raise ValueError('Original CPU topology was not restored')
            import contextlib
            with (folder/'analysis.txt').open('w') as log, contextlib.redirect_stdout(log):
                code = analyzer(str(folder), conversion['tsc_ticks_per_us'], strategy,
                                '2800000' if mode == 'fixed-path' else '1500000', '2800000', fixed_path=mode == 'fixed-path')
            if code not in (0, 2):
                raise ValueError('Unexpected analysis status')
            overall = 2 if code == 2 else overall
            with (folder/'summary.csv').open() as stream:
                for row in csv.DictReader(stream):
                    rows.append(dict(mode=mode, topology=topology, strategy=strategy,
                                     diagnostic_only=int(mode == 'fixed-path'),
                                     metric='fixed_detection_candidate' if mode == 'fixed-path' else 'adapted_performance_latency', **row))
            (folder/'condition-status.txt').write_text(
                f'state={"no_samples" if code == 2 else "complete"}\ndiagnostic_only={int(mode == "fixed-path")}\npaper_equivalent=0\n')
        with (out/'contrast-summary.csv').open('w', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
        (out/'contrast-status.txt').write_text(f'state={"no_samples" if overall else "complete"}\nmethod=offline_contrast_v1\npaper_equivalent=0\nexit_status={overall}\n')
        finished = True
        subprocess.run(['bash', str(ROOT/'plot_results.sh'), '--offline', str(out.resolve())], check=True)
        return overall
    finally:
        if not finished:
            (out/'contrast-status.txt').write_text('state=failed\nmethod=offline_contrast_v1\npaper_equivalent=0\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--run', type=Path, metavar='NEW_DIRECTORY')
    group.add_argument('--plan', action='store_true')
    parser.add_argument('--strategy', choices=('iqr-stable', 'wait-5ms'), default='wait-5ms')
    parser.add_argument('--offline-first', action='store_true')
    args = parser.parse_args()
    if args.plan:
        print(json.dumps(matrix(args.offline_first)));return 0
    try:
        return run(args.run.resolve(), args.strategy, args.offline_first)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        print(f'OFFLINE_CONTRAST_ERROR: {error}', file=sys.stderr);return 1


if __name__ == '__main__':
    sys.exit(main())

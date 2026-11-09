#!/usr/bin/env python3
"""APERF/MPERF frequency response experiment, separate from author V-B and v9."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import resource
import runpy
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
PAIRS = [(1500000, 1500000), (2800000, 2800000), (2800000, 1500000), (1500000, 2800000)]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def no_core():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def check_rdpru(binary):
    # No sudo or CPUFreq writes. A SIGILL (e.g. CR4.TSD restriction) is caught as
    # a child-process failure here, before the privileged guardian is launched.
    result = subprocess.run([str(binary), '--check'], capture_output=True, text=True,
                            timeout=10, preexec_fn=no_core)
    text = result.stdout+result.stderr
    if result.returncode or 'RDPRU_CHECK pass=1 ' not in text:
        raise ValueError(f'RDPRU unavailable/not executable (status {result.returncode}); no CPU settings changed. {text.strip()}')
    return text


def plan(args):
    topologies = ('online', 'offline') if args.topology == 'both' else (args.topology,)
    return dict(method='frequency_response_v1', paper_equivalent=0, cpu=2, background_khz=1500000,
                boost='off-all', nominal_khz=4200000, window_us=args.window_us, trials=args.trials,
                post_ms=args.post_ms, tolerance_pct=args.tolerance_pct, hold_us=args.hold_us,
                thermal_control=False, conditions=[dict(topology=t, start=a, target=b) for t in topologies for a, b in PAIRS])


def run(out, settings):
    if os.geteuid() == 0:
        raise ValueError('Run without sudo; only the existing guardian is privileged')
    support = runpy.run_path(str(ROOT/'offline_contrast.py'))
    support['initial_topology']()
    nominal = Path('/sys/devices/system/cpu/cpu2/acpi_cppc/nominal_freq').read_text().strip()
    if nominal != '4200':
        raise ValueError('This EPYC 9175F experiment requires verified nominal_freq=4200 MHz')
    support['trusted_helper']()
    helper = support['HELPER']
    subprocess.run(['bash', str(ROOT/'build_frequency_response.sh')], check=True)
    if digest(ROOT/'build/ftalat_hotplug_helper') != digest(helper):
        raise ValueError('Helper bytes differ; follow OPERATIONS dedicated-helper installation first')
    subprocess.run(['sha256sum', '-c', 'SHA256SUMS'], cwd=ROOT, stdout=subprocess.DEVNULL, check=True)
    check = check_rdpru(ROOT/'build/frequency_response')
    out.mkdir(mode=0o700)
    finished = False
    try:
        (out/'plan.json').write_text(json.dumps(settings, indent=2)+'\n')
        (out/'rdpru-check.log').write_text(check)
        (out/'topology.json').write_text(json.dumps(support['topology_snapshot'](), indent=2)+'\n')
        (out/'source-checksums.txt').write_bytes((ROOT/'SHA256SUMS').read_bytes())
        identity = (Path('/proc/sys/kernel/random/boot_id').read_text(), digest(ROOT/'SHA256SUMS'), digest(helper))
        (out/'identity.json').write_text(json.dumps(identity)+'\n')
        for name, command in [('git-commit.txt', ['git', '-C', str(ROOT), 'rev-parse', 'HEAD']),
                              ('git-status.txt', ['git', '-C', str(ROOT), 'status', '--porcelain=v1']),
                              ('compiler.txt', ['gcc', '--version'])]:
            result = subprocess.run(command, capture_output=True, text=True)
            (out/name).write_text(result.stdout if result.returncode == 0 else 'unavailable\n')
        binary = out/'frequency_response'
        shutil.copy2(ROOT/'build/frequency_response', binary)
        binary_hash = digest(binary)
        (out/'binaries.sha256').write_text(f'{binary_hash}  {binary}\n{digest(helper)}  {helper}\n')
        context = runpy.run_path(str(ROOT/'background_dependency.py'))['context']
        analyze = runpy.run_path(str(ROOT/'analyze_frequency_response.py'))['analyze']
        subprocess.run(['sudo', '-v'], check=True)
        summaries = []
        for index, condition in enumerate(settings['conditions'], 1):
            support['initial_topology']()
            subprocess.run(['sha256sum', '-c', 'SHA256SUMS'], cwd=ROOT, stdout=subprocess.DEVNULL, check=True)
            if identity != (Path('/proc/sys/kernel/random/boot_id').read_text(), digest(ROOT/'SHA256SUMS'), digest(helper)) or digest(binary) != binary_hash:
                raise ValueError('Boot/source/helper/measurement binary changed between conditions')
            top, start, target = (condition[k] for k in ('topology', 'start', 'target'))
            folder = out/f'{index:02d}-{top}-{start}-to-{target}'
            folder.mkdir()
            print(f'RESPONSE {index}/{len(settings["conditions"])} topology={top} {start}->{target} window_us={settings["window_us"]}', flush=True)
            context(folder, 'before')
            command = ['sudo', '-n', '--', str(helper), '--cpu', '2', '--from-khz', '1500000', '--to-khz', '2800000',
                       '--scope', 'all', '--background-khz', '1500000', '--rt-priority', '0', '--boost-off-all', '--watch-pid', str(os.getpid())]
            if top == 'offline':
                command += ['--offline-background']
            command += ['--', str(binary), str(start), str(target), str(settings['window_us']),
                        str(settings['trials']), str(settings['post_ms']), top, 'frequency-response-v1']
            with (folder/'windows.csv').open('w') as raw, (folder/'helper.log').open('w') as log:
                result = subprocess.run(command, stdout=raw, stderr=log)
            (folder/'child-exit-status.txt').write_text(str(result.returncode)+'\n')
            context(folder, 'after')
            lines = (folder/'helper.log').read_text().splitlines()
            pre_n = (5000+settings['window_us']-1)//settings['window_us']
            post_n = (settings['post_ms']*1000+settings['window_us']-1)//settings['window_us']
            rows = 60+settings['trials']*(pre_n+post_n)
            required = ['BOOST_RESTORATION errors=0', 'HELPER_RESTORATION errors=0 child_status=0',
                        f'FREQUENCY_RESPONSE_COMPLETE trials={settings["trials"]} rows={rows} topology={top} start_khz={start} target_khz={target}']
            if top == 'offline':
                required += ['HOTPLUG_DURING online=0,2', 'HOTPLUG_RESTORATION errors=0']
            if result.returncode or any(line not in lines for line in required):
                raise ValueError(f'Child/restoration failed: {folder}/helper.log; stop and verify restoration')
            if Path('/sys/devices/system/cpu/online').read_text().strip() != '0-15':
                raise ValueError('Original online topology not restored')
            rows = analyze(folder, start, target, settings['window_us'], settings['trials'], settings['post_ms'], settings['tolerance_pct'], settings['hold_us'])
            for row in rows:
                summaries.append(dict(condition=index, topology=top, start_khz=start, target_khz=target,
                                      same_frequency_control=int(start == target), **row))
        with (out/'response-summary.csv').open('w', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=list(summaries[0]))
            writer.writeheader();writer.writerows(summaries)
        (out/'response-status.txt').write_text('state=complete\nmethod=frequency_response_v1\nacquisition_complete=1\npaper_equivalent=0\nphysical_pll_latency_validated=0\n')
        finished = True
        return 0
    finally:
        if not finished:
            (out/'response-status.txt').write_text('state=failed\nmethod=frequency_response_v1\npaper_equivalent=0\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--run', type=Path, metavar='NEW_DIRECTORY')
    action.add_argument('--check', action='store_true', help='build and test RDPRU without sudo or frequency writes')
    action.add_argument('--plan', action='store_true')
    parser.add_argument('--topology', choices=('online', 'offline', 'both'), default='online')
    parser.add_argument('--window-us', type=int, choices=(25, 50, 100, 250, 500, 1000), default=100)
    parser.add_argument('--trials', type=int, default=20)
    parser.add_argument('--post-ms', type=int, default=50)
    parser.add_argument('--tolerance-pct', type=float, default=2)
    parser.add_argument('--hold-us', type=int, default=1000)
    args = parser.parse_args()
    if not 1 <= args.trials <= 50 or not 10 <= args.post_ms <= 200 or not .5 <= args.tolerance_pct <= 5 or not 1000 <= args.hold_us <= 10000:
        parser.error('trials=1..50, post-ms=10..200, tolerance-pct=0.5..5, hold-us=1000..10000 required')
    if 60+args.trials*((5000+args.window_us-1)//args.window_us+(args.post_ms*1000+args.window_us-1)//args.window_us) > 100000:
        parser.error('at most 100000 windows per condition; reduce trials/post duration or increase window size')
    if args.plan:
        print(json.dumps(plan(args), indent=2));return 0
    try:
        if args.check:
            subprocess.run(['bash', str(ROOT/'build_frequency_response.sh')], check=True)
            print(check_rdpru(ROOT/'build/frequency_response'), end='');return 0
        return run(args.run.resolve(), plan(args))
    except (OSError, ValueError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
        print(f'FREQUENCY_RESPONSE_ERROR: {error}', file=sys.stderr);return 1


if __name__ == '__main__':
    sys.exit(main())

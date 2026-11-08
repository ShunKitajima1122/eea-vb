#!/usr/bin/env python3
"""Background-request comparison using the existing v9 measurement and guardian.
No direct settings writes, extra load, C-state changes or concurrent monitoring.
"""
import argparse
import csv
import ctypes
import json
import math
import os
import signal
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent
ORDERS = {'abba': (1500000, 2800000, 2800000, 1500000),
          'baab': (2800000, 1500000, 1500000, 2800000)}


def parent_guard(parent):
    """Terminate the child wrapper if this orchestrator disappears (Linux)."""
    libc = ctypes.CDLL(None, use_errno=True)

    def prepare():
        if libc.prctl(1, signal.SIGTERM, 0, 0, 0) != 0 or os.getppid() != parent:
            os._exit(125)
    return prepare


def values(path):
    return dict(line.split('=', 1) for line in path.read_text().splitlines() if '=' in line)


def context(out, phase):
    """Boundary observations only; missing sensors are recorded, not invented."""
    record = {'phase': phase, 'wall_time_ns': time.time_ns(), 'monotonic_ns': time.monotonic_ns(),
              'temperatures': [], 'cpu_stat': None}
    try:
        record['cpu_stat'] = Path('/proc/stat').read_text()
    except OSError as error:
        record['cpu_stat_error'] = str(error)
    for sensor in sorted(Path('/sys/class/hwmon').glob('hwmon*/temp*_input')):
        item = {'path': str(sensor)}
        for key, path in [('millidegrees_c', sensor), ('label', sensor.with_name(sensor.name.replace('_input', '_label'))),
                          ('chip', sensor.parent / 'name')]:
            try:
                item[key] = path.read_text().strip()
            except OSError:
                item[key] = None
        record['temperatures'].append(item)
    with (out / 'context.jsonl').open('a', encoding='utf-8') as stream:
        stream.write(json.dumps(record, ensure_ascii=False) + '\n')


def report(out):
    plan = json.loads((out / 'plan.json').read_text())
    if plan['background_order'] != list(ORDERS[plan['order']]):
        raise ValueError('Invalid comparison plan')
    records = []
    identity = None
    overall = 0
    for number, background in enumerate(plan['background_order'], 1):
        block = out / f'block-{number:02d}-bg-{background}'
        check, comparison = block / 'check', block / 'comparison'
        expected = str(background)
        observed_identity = (check / 'identity.txt').read_bytes()
        if identity is not None and identity != observed_identity:
            raise ValueError('Boot/source/helper changed across comparison blocks')
        identity = observed_identity
        check_log = (check / 'helper.log').read_text().splitlines()
        if (not any(line.startswith('STATIC_CHECK pass=1;') for line in check_log)
                or 'BOOST_RESTORATION errors=0' not in check_log
                or 'HELPER_RESTORATION errors=0 child_status=0' not in check_log
                or (check / 'msr-check.txt').read_text().strip() != 'MSR_STATIC_CHECK pass=1 reference_khz=4200000'):
            raise ValueError('Steady-state check/restoration incomplete')
        for path in (check / 'conditions.txt', comparison / 'conditions.txt'):
            if values(path).get('background_khz') != expected:
                raise ValueError('Background identity mismatch')
        if (check / 'exit-status.txt').read_text().strip() != '0':
            raise ValueError('Unsuccessful steady-state check')
        if (check / 'identity.txt').read_bytes() != (comparison / 'identity.txt').read_bytes():
            raise ValueError('Source/boot/helper changed within block')
        if (check / 'conditions.txt').read_bytes() != (comparison / 'conditions.txt').read_bytes():
            raise ValueError('Condition identity changed within block')
        status = values(comparison / 'comparison-status.txt')
        if status.get('method') != 'adapted_v9' or status.get('paper_equivalent') != '0':
            raise ValueError('Unexpected method')
        if status.get('state') not in ('complete', 'no_samples'):
            raise ValueError('Incomplete/failed comparison')
        with (comparison / 'comparison.csv').open() as stream:
            conditions = list(csv.DictReader(stream))
        pairs = {(r['strategy'], r['direction']) for r in conditions}
        if len(conditions) != 4 or pairs != {(s, d) for s in ('iqr-stable', 'wait-5ms') for d in ('forward', 'reverse')}:
            raise ValueError('Missing or duplicate condition')
        any_empty = False
        for condition in conditions:
            folder = comparison / condition['strategy'] / condition['direction']
            log = (folder / 'helper.log').read_text().splitlines()
            if ('BOOST_RESTORATION errors=0' not in log or
                    'HELPER_RESTORATION errors=0 child_status=0' not in log):
                raise ValueError('Restoration was not successful')
            if f'ADAPTED_BACKGROUND khz={background}' not in log:
                raise ValueError('Measurement did not confirm selected background')
            with (folder / 'trials.csv').open() as stream:
                trials = list(csv.DictReader(stream))
            if len(trials) != 100 or [int(t['trial']) for t in trials] != list(range(100)):
                raise ValueError('Incomplete trials')
            masks = [int(t['reason_mask']) for t in trials]
            if any(mask not in (0, 2, 4, 6) for mask in masks):
                raise ValueError('Fatal or unknown trial reason')
            valid = [mask == 0 for mask in masks]
            if any(int(t['accepted']) != int(ok) for t, ok in zip(trials, valid)):
                raise ValueError('Trial acceptance mismatch')
            counts = {'raw_valid': sum(valid),
                      'author_shift_minus_1': sum(valid[i] and valid[i+1] for i in range(99)),
                      'paper_invalid_and_next': sum(valid[i] and (i == 0 or valid[i-1]) for i in range(100))}
            state = 'complete' if counts['author_shift_minus_1'] else 'no_samples'
            if condition['state'] != state or values(folder / 'measurement-status.txt').get('state') != state:
                raise ValueError('Condition status mismatch')
            any_empty |= state == 'no_samples'
            with (folder / 'summary.csv').open() as stream:
                summaries = list(csv.DictReader(stream))
            if len(summaries) != 3 or {r['filter'] for r in summaries} != set(counts):
                raise ValueError('Incomplete summary')
            for row in summaries:
                if int(row['completed_rows']) != 100 or int(row['accepted']) != counts[row['filter']]:
                    raise ValueError('Summary counts disagree with trials')
                if counts[row['filter']]:
                    lo, mean, hi = (float(row[k]) for k in ('min_us', 'mean_us', 'max_us'))
                    if not all(math.isfinite(x) for x in (lo, mean, hi)) or not 0 < lo <= mean <= hi:
                        raise ValueError('Invalid latency summary')
                elif any(row[k] for k in ('min_us', 'mean_us', 'max_us')):
                    raise ValueError('Empty samples must not have latency statistics')
                records.append(dict(block=number, background_khz=background, **condition, **row,
                                    target_ci_failed=sum(bool(m & 2) for m in masks),
                                    return_ci_failed=sum(bool(m & 4) for m in masks)))
        expected_state, expected_code = ('no_samples', '2') if any_empty else ('complete', '0')
        if status.get('state') != expected_state or status.get('exit_status') != expected_code:
            raise ValueError('Comparison status mismatch')
        if any_empty:
            overall = 2
    with (out / 'dependency-summary.csv').open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)
    return overall


def run(out, order):
    if os.geteuid() == 0:
        raise ValueError('Run without sudo; existing guardian handles privileged settings')
    out.mkdir(mode=0o700)  # Existing results are never overwritten.
    plan = {'method': 'background_request_dependency_v1', 'paper_equivalent': 0,
            'order': order, 'background_order': list(ORDERS[order]), 'cpu': 2,
            'non_target_activity': 'uncontrolled; no load added', 'thermal_warmup_added': False,
            'simultaneous_all_core_transition': False}
    (out / 'plan.json').write_text(json.dumps(plan, indent=2) + '\n')
    for name, command in [('git-commit.txt', ['git', '-C', str(ROOT), 'rev-parse', 'HEAD']),
                          ('git-status.txt', ['git', '-C', str(ROOT), 'status', '--porcelain=v1'])]:
        result = subprocess.run(command, capture_output=True, text=True)
        (out / name).write_text(result.stdout if result.returncode == 0 else 'unavailable\n')
    finished = False
    try:
        for number, background in enumerate(ORDERS[order], 1):
            block = out / f'block-{number:02d}-bg-{background}'
            block.mkdir()
            for stage, script, args in [
                ('check', 'experiment_background_low.sh', ['--check', str(block / 'check')]),
                ('comparison', 'experiment_adapted.sh', ['--compare', str(block / 'check'), str(block / 'comparison')])]:
                print(f'BLOCK {number}/4 background_khz={background} stage={stage}', flush=True)
                context(block, 'before-' + stage)
                with (block / (stage + '-console.log')).open('w') as log:
                    result = subprocess.run(['bash', str(ROOT / script), '--background-khz', str(background), *args],
                                            stdout=log, stderr=subprocess.STDOUT,
                                            preexec_fn=parent_guard(os.getpid()))
                context(block, 'after-' + stage)
                (block / (stage + '-exit-status.txt')).write_text(str(result.returncode) + '\n')
                if result.returncode != 0 and not (stage == 'comparison' and result.returncode == 2):
                    raise ValueError(f'Block {number} {stage} failed; inspect {block}')
                # A no_samples run may continue only after all four children restored.
                if stage == 'comparison':
                    status = values(block / 'comparison/comparison-status.txt')
                    if status.get('state') not in ('complete', 'no_samples'):
                        raise ValueError('Comparison did not complete')
                    for strategy in ('iqr-stable', 'wait-5ms'):
                        for direction in ('forward', 'reverse'):
                            lines = (block / 'comparison' / strategy / direction / 'helper.log').read_text().splitlines()
                            if ('BOOST_RESTORATION errors=0' not in lines or
                                    'HELPER_RESTORATION errors=0 child_status=0' not in lines):
                                raise ValueError('Restoration failure; stop dependency experiment')
        code = report(out)
        (out / 'dependency-status.txt').write_text(
            f'state={"no_samples" if code else "complete"}\nmethod=background_request_dependency_v1\npaper_equivalent=0\nexit_status={code}\n')
        finished = True
        return code
    finally:
        if not finished:
            (out / 'dependency-status.txt').write_text('state=failed\nmethod=background_request_dependency_v1\npaper_equivalent=0\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--run', type=Path, metavar='NEW_DIRECTORY')
    mode.add_argument('--report', type=Path, metavar='RESULT_DIRECTORY')
    parser.add_argument('--order', choices=ORDERS, default='abba')
    args = parser.parse_args()
    try:
        return run(args.run.resolve(), args.order) if args.run else report(args.report.resolve())
    except (OSError, ValueError, KeyError, TypeError, csv.Error) as error:
        print(f'DEPENDENCY_ERROR: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())

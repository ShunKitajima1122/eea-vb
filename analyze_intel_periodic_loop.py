#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Calibrate and analyze the Intel periodic instruction-loop observer offline."""

import argparse
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
import csv
import json
import math
from pathlib import Path
from statistics import median
import sys
from xml.sax.saxutils import escape

from experiment_intel_periodic import (
    DURATION_NS, FIXED, HIGH, LOW, MID, distribution, in_band, read_records,
)

SETTINGS = ('cpu_identity', 'boot_id', 'kernel_release', 'cpu', 'controller_cpu', 'siblings', 'policy', 'driver',
            'background_scope', 'background_requested_khz', 'background_policies',
            'rt_priority', 'git_commit', 'binary_sha256')
HIGH_BAND_LIMIT_KHZ = HIGH * 1.05
CATEGORIES = (
    ('switch_observed', 'Reached from opposite band', '#22735e'),
    ('already_in_band', 'Already in band before request', '#74ae9b'),
    ('reached_start_uncertain', 'Reached, initial band uncertain', '#3674a4'),
    ('observed_outside', 'Observed, target band not seen', '#d38038'),
    ('unobservable', 'No usable sample', '#a8aeb7'),
    ('missed', 'Request not sent', '#705d9a'),
)


def load_run(path, observer, mode=None, expected_settings=None):
    root = Path(path)
    recorded = json.loads((root / 'settings.json').read_text())
    if recorded.get('observer') != observer or (mode is not None and recorded['mode'] != mode):
        raise ValueError(f'{root}: expected {observer} {mode or "capture"}')
    if 'HELPER_RESTORATION errors=0 child_status=0' not in (root / 'helper.log').read_text().splitlines():
        raise ValueError(f'{root}: completed acquisition and restoration required')
    if not recorded.get('cpu_identity') or not recorded.get('boot_id'):
        raise ValueError(f'{root}: CPU signature and boot ID required; repeat controls and capture')
    settings = {key: recorded[key] for key in SETTINGS}
    if expected_settings is not None and settings != expected_settings:
        raise ValueError(f'{root}: settings or measurement binary differ from calibration')
    finish, _, period, requests, samples = read_records(root / 'capture.csv', recorded['mode'], observer)
    if period != recorded['period_us']:
        raise ValueError(f'{root}: capture period differs from settings')
    return settings, finish, period, requests, samples


def block_medians(samples, start):
    blocks = defaultdict(list)
    for begin, _, ticks in samples:
        if ticks > 0:
            blocks[(begin - start) // 1_000_000].append(ticks)
    return [median(values) for values in blocks.values() if len(values) >= 10]


def fit(low_khz, high_khz, low_ticks, high_ticks):
    if not 0 < low_khz < high_khz or not low_ticks > high_ticks > 0:
        raise ValueError('calibration requires ordered frequencies and decreasing loop durations')
    coefficient = (low_ticks - high_ticks) / (1 / low_khz - 1 / high_khz)
    return low_ticks - coefficient / low_khz, coefficient


def estimate(ticks, offset, coefficient):
    return coefficient / (ticks - offset) if ticks > offset else None


def calibrate(args):
    settings = None
    references = {}
    for label, mode in zip(('low', 'mid', 'high'), ('fixed-low', 'fixed-mid', 'fixed-high')):
        loop_dir = getattr(args, label)
        pmu_dir = getattr(args, f'pmu_{label}')
        settings, finish, _, _, loops = load_run(loop_dir, 'loop', mode, settings)
        _, _, _, _, windows = load_run(pmu_dir, 'pmu', mode, settings)
        good_khz = [cycles * 1_000_000 / (end - begin)
                    for begin, end, cycles, _, _, _, good in windows if good]
        ref = FIXED[mode]
        planned = DURATION_NS // (int(json.loads((pmu_dir / 'settings.json').read_text())['window_us']) * 1000)
        if len(good_khz) < .95 * planned or sum(in_band(khz, ref) for khz in good_khz) < .95 * len(good_khz):
            raise ValueError(f'{pmu_dir}: fixed PMU control did not pass both 95% checks')
        medians = block_medians(loops, finish - DURATION_NS)
        if len(medians) < 95:
            raise ValueError(f'{loop_dir}: fewer than 95 populated 1 ms calibration blocks')
        references[label] = {'nominal_khz': ref, 'pmu_khz': median(good_khz),
                             'loop_ticks': median(medians), 'loop_blocks': len(medians),
                             'pmu_valid_windows': len(good_khz),
                             'median_span_ns': median(end - begin for begin, end, ticks in loops if ticks > 0),
                             'loop_capture': str(loop_dir.resolve()), 'pmu_capture': str(pmu_dir.resolve())}
    lo, mid, hi = (references[name] for name in ('low', 'mid', 'high'))
    offset, coefficient = fit(lo['pmu_khz'], hi['pmu_khz'], lo['loop_ticks'], hi['loop_ticks'])
    middle = estimate(mid['loop_ticks'], offset, coefficient)
    if middle is None or not in_band(middle, mid['pmu_khz']):
        raise ValueError('held-out 2.2 GHz control is outside ±5% of its PMU reference')
    result = {'version': 1, 'settings': settings, 'references': references,
              'offset_ticks': offset, 'coefficient_ticks_khz': coefficient,
              'middle_estimated_khz': middle,
              'middle_relative_error': (middle - mid['pmu_khz']) / mid['pmu_khz'],
              'max_span_ns': math.ceil(3 * max(ref['median_span_ns'] for ref in references.values()))}
    with args.out.open('x') as target:
        json.dump(result, target, indent=2, allow_nan=False)
        target.write('\n')
    print(f'Calibration written to {args.out}; held-out error {result["middle_relative_error"]:+.2%}')


def estimates(samples, model):
    values = []
    for begin, end, ticks in samples:
        k = estimate(ticks, model['offset_ticks'], model['coefficient_ticks_khz'])
        if ticks == 0 or end - begin > model['max_span_ns']:
            reason = 'invalid_sample'
        elif k is None:
            reason = 'unmappable'
        elif k < LOW * .95:
            reason = 'outside_calibration'
        else:
            reason = 'usable'
        values.append((begin, end, ticks, k, reason))
    return values


def track(finish, period, requests, observations):
    valid = [(a, b, k) for a, b, _, k, reason in observations if reason == 'usable']
    starts = [row[0] for row in valid]
    ends = [row[1] for row in valid]
    sent = [r for r in requests if r[-1] == 0]
    boundaries = dict(zip((r[0] for r in sent), [r[2] for r in sent[1:]] + [finish]))
    lateness, write_time, records = [], [], []
    completed_in_slot = 0
    previous_end = None
    for slot, due, begin, end, khz, status in requests:
        if status == -1:
            records.append((slot, khz, 'missed', None, 0, 0, None))
            continue
        completed_in_slot += end <= due + period * 1000
        lateness.append((begin - due) / 1000)
        write_time.append((end - begin) / 1000)
        before = bisect_right(ends, begin) - 1
        baseline = None
        if before >= 0:
            a, b, k = valid[before]
            if begin - b <= 5000 and (previous_end is None or a >= previous_end):
                baseline = k
        previous_end = end
        start_index = bisect_left(starts, end)
        stop_index = bisect_right(ends, boundaries[slot], lo=start_index)
        matches = [b for _, b, k in valid[start_index:stop_index] if in_band(k, khz)]
        first = (matches[0] - end) / 1000 if matches else None
        if not matches:
            outcome = 'observed_outside' if stop_index > start_index else 'unobservable'
        elif baseline is None:
            outcome = 'reached_start_uncertain'
        elif in_band(baseline, khz):
            outcome = 'already_in_band'
        elif in_band(baseline, HIGH if khz == LOW else LOW):
            outcome = 'switch_observed'
        else:
            outcome = 'reached_start_uncertain'
        records.append((slot, khz, outcome, baseline, stop_index - start_index, len(matches), first))
    return records, {'planned': len(requests), 'missed': len(requests) - len(sent),
                     'finished_by_next_slot': completed_in_slot,
                     'start_lateness_us': distribution(lateness),
                     'seek_and_write_us': distribution(write_time)}


def save_svg(path, width, height, body):
    with path.open('x') as target:
        target.write(f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
                     f'viewBox="0 0 {width} {height}">\n'
                     f'<rect width="{width}" height="{height}" fill="white"/>\n'
                     '<g font-family="sans-serif" font-size="13" fill="#263545">\n'
                     + '\n'.join(body) + '\n</g>\n</svg>\n')


def text(x, y, value, anchor='start'):
    return f'<text x="{x:.2f}" y="{y:.2f}" text-anchor="{anchor}">{escape(str(value))}</text>'


def rect(x, y, width, height, color):
    return f'<rect x="{x:.2f}" y="{y:.2f}" width="{width:.2f}" height="{height:.2f}" fill="{color}"/>'


def line(x1, y1, x2, y2, color, width=1):
    return (f'<line x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" '
            f'stroke="{color}" stroke-width="{width}"/>')


def plot_comparison(path, groups):
    left, width = 135, 655
    body = [text(18, 24, 'CPU frequency tracking by scheduled request and target')]
    for i, ((period, freq), group) in enumerate(sorted(groups.items(), key=lambda item: (-item[0][0], item[0][1]))):
        y = 50 + i * 28
        total = sum(group.values())
        body.append(text(left - 9, y + 14, f'{period} µs / {freq / 1e6:g} GHz', 'end'))
        used = 0
        for key, _, color in CATEGORIES:
            amount = width * group[key] / total
            if amount:
                body.append(rect(left + used, y, amount, 19, color))
            used += amount
        body.append(text(left + width + 9, y + 14, f'n={total}'))
    ticks_y = 72 + len(groups) * 28
    for n in range(0, 101, 10):
        body.append(text(left + width * n / 100, ticks_y - 10, f'{n}%', 'middle'))
    for i, (_, label, color) in enumerate(CATEGORIES):
        x = 26 + i % 3 * 286
        y = ticks_y + (i // 3) * 25
        body.extend((rect(x, y, 14, 11, color), text(x + 20, y + 10, label)))
    save_svg(path, 880, ticks_y + 58, body)


def plot_trace(path, requests, observations, slot, period):
    if not 0 <= slot < len(requests) or requests[slot][-1] != 0:
        raise ValueError(f'cannot plot unavailable slot {slot}')
    _, _, begin, returned, khz, _ = requests[slot]
    next_request = next((row for row in requests[slot + 1:] if row[-1] == 0), None)
    start = begin - 10_000
    finish = (next_request[3] + 10_000) if next_request else returned + period * 1000
    def x(t):
        return 78 + 720 * (t - start) / (finish - start)

    def y(f):
        return 265 - 110 * (f / 1e6 - 1.35)

    body = [text(18, 26, f'{period} µs, slot {slot}: request {khz / 1e6:g} GHz'),
            text(8, 72, 'GHz')]
    for f in range(1400000, 3000001, 100000):
        body.append(line(78, y(f), 798, y(f), '#edf1f5'))
    for f in (LOW, MID, HIGH):
        body.extend((line(78, y(f), 798, y(f), '#c8d1d8'), text(67, y(f) + 4, f'{f / 1e6:g}', 'end')))
    events = [requests[slot]] + ([next_request] if next_request else [])
    for _, _, a, b, f, _ in events:
        body.extend((rect(x(a), 76, x(b) - x(a), 207, '#e7ecf1'),
                     text(min(x(a), 692), 62, f'{f / 1e6:g} GHz write'),
                     line(x(a), 76, x(a), 283, '#8b9baa'),
                     line(x(b), 76, x(b), 283, '#8b9baa')))
    if next_request:
        next_begin = next_request[2]
    else:
        next_begin = finish
    for a, b, _, f, reason in observations:
        if b <= start or a >= finish:
            continue
        left, right = x(max(a, start)), x(min(b, finish))
        if reason != 'usable':
            body.append(line(left, 277, right, 277, '#acb4bb', 2))
        elif f > HIGH_BAND_LIMIT_KHZ:
            limit_y = y(HIGH_BAND_LIMIT_KHZ)
            body.append(line(left, limit_y, right, limit_y, '#705d9a', 3))
        else:
            color = '#d38038' if a < returned or b > next_begin else '#3674a4'
            body.append(line(left, y(f), right, y(f), color, 2))
    body.append(line(78, 283, 798, 283, '#899aa4'))
    for i in range(11):
        tick = start + (finish - start) * i / 10
        body.append(text(x(tick), 301, f'{(tick - returned) / 1000:.1f}', 'middle'))
    body.extend((text(438, 326, 'µs from current write return', 'middle'),
                 text(78, 349, 'Blue: inside request interval. Orange: other intervals. Gray: unusable sample.'),
                 text(78, 369, 'Purple: above 2.94 GHz; extrapolated value is in samples.csv.')))
    save_svg(path, 850, 390, body)


def analyze(args):
    model = json.loads(args.calibration.read_text())
    if model['version'] != 1:
        raise ValueError('unsupported calibration format')
    if len({path.name for path in args.runs}) != len(args.runs):
        raise ValueError('run directory names must be unique')
    args.out.mkdir()
    groups = defaultdict(Counter)
    for path in args.runs:
        _, finish, period, requests, loops = load_run(path, 'loop', 'alternate', model['settings'])
        if not requests:
            raise ValueError(f'{path}: scheduled request capture required')
        observations = estimates(loops, model)
        records, delivery = track(finish, period, requests, observations)
        out = args.out / path.name
        out.mkdir()
        with (out / 'samples.csv').open('x', newline='') as stream:
            writer = csv.writer(stream)
            writer.writerow(('begin_ns', 'end_ns', 'delta_tsc', 'estimated_khz', 'quality'))
            writer.writerows(observations)
        with (out / 'tracking.csv').open('x', newline='') as stream:
            writer = csv.writer(stream)
            writer.writerow(('slot', 'target_khz', 'outcome', 'baseline_khz', 'usable_samples',
                             'in_band_samples', 'first_in_band_end_after_return_us'))
            writer.writerows(records)
        by_target = {}
        for f in (LOW, HIGH):
            subset = [r for r in records if r[1] == f]
            by_target[f] = {'outcomes': dict(Counter(r[2] for r in subset)),
                            'detection_after_return_us': distribution([r[-1] for r in subset if r[-1] is not None])}
            groups[period, f].update(by_target[f]['outcomes'])
        summary = {'observer': 'loop', 'period_us': period, 'delivery': delivery, 'by_target_khz': by_target,
                   'sample_quality': dict(Counter(row[-1] for row in observations)),
                   'above_high_band_samples': sum(reason == 'usable' and f > HIGH_BAND_LIMIT_KHZ
                                                  for _, _, _, f, reason in observations),
                   'sample_span_us': distribution([(b - a) / 1000 for a, b, _ in loops])}
        with (out / 'summary.json').open('x') as stream:
            json.dump(summary, stream, indent=2)
            stream.write('\n')
        if args.trace_slot is not None:
            if 0 <= args.trace_slot < len(requests) and requests[args.trace_slot][-1] == 0:
                plot_trace(out / 'trace.svg', requests, observations, args.trace_slot, period)
            else:
                print(f'{path}: trace skipped for unavailable slot {args.trace_slot}', file=sys.stderr)
    with (args.out / 'comparison.csv').open('x', newline='') as stream:
        writer = csv.writer(stream)
        names = [key for key, _, _ in CATEGORIES]
        writer.writerow(('period_us', 'target_khz', 'scheduled', *names))
        for (period, f), group in sorted(groups.items(), key=lambda item: (-item[0][0], item[0][1])):
            writer.writerow((period, f, sum(group.values()), *(group[name] for name in names)))
    plot_comparison(args.out / 'comparison.svg',
                    {key: group for key, group in groups.items() if group})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    calibration = commands.add_parser('calibrate')
    for label in ('low', 'mid', 'high'):
        calibration.add_argument(f'--{label}', type=Path, required=True)
        calibration.add_argument(f'--pmu-{label}', type=Path, required=True)
    calibration.add_argument('--out', type=Path, required=True)
    analysis = commands.add_parser('analyze')
    analysis.add_argument('--calibration', type=Path, required=True)
    analysis.add_argument('--out', type=Path, required=True)
    analysis.add_argument('--trace-slot', type=int)
    analysis.add_argument('runs', nargs='+', type=Path)
    args = parser.parse_args()
    try:
        (calibrate if args.action == 'calibrate' else analyze)(args)
    except (OSError, KeyError, ValueError, StopIteration) as error:
        print(f'PERIODIC_LOOP_ERROR: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())

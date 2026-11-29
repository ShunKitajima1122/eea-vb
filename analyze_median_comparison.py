#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Compare author CI and block-median validation on one complete transition run."""
import csv
import math
from pathlib import Path
import statistics
import sys


PHASES = ('target', 'start')
CAL_COUNT = 10000
BLOCK_SIZE = 100
MAX_TRIALS = 100000


def add_sample(values, index, ticks):
    if int(index) != len(values) or int(ticks) <= 0:
        raise ValueError('unexpected sample index or nonpositive delta TSC')
    values.append(int(ticks))


def load_samples(path, count, frequencies):
    calibration = {phase: [] for phase in PHASES}
    validation = None
    compact = []
    timings = []
    with path.open() as stream:
        for line in stream:
            if line.startswith('# CALIBRATION_SAMPLE,'):
                _, phase, khz, index, ticks = line.strip().split(',')
                if int(khz) != frequencies[phase]:
                    raise ValueError('unexpected calibration frequency')
                add_sample(calibration[phase], index, ticks)
            elif line.startswith('# VALIDATION_TRIAL,'):
                _, *fields = line.strip().split(',')
                trial, mask, long_ticks, short_ticks, tlo, thi, slo, shi = map(int, fields)
                if (trial != len(compact) or trial >= count or not 0 <= mask <= 15
                        or not 0 < tlo <= thi or not 0 < slo <= shi):
                    raise ValueError('invalid compact validation record')
                compact.append((mask, long_ticks, short_ticks, (tlo, thi), (slo, shi)))
            elif line.startswith('# VALIDATION_SAMPLE,'):
                if validation is None:
                    validation = {phase: [[] for _ in range(count)] for phase in PHASES}
                _, trial, phase, index, ticks = line.strip().split(',')
                trial = int(trial)
                if not 0 <= trial < count:
                    raise ValueError('unexpected trial index')
                add_sample(validation[phase][trial], index, ticks)
            else:
                fields = line.split()
                if len(fields) == 3 and all(field.isdecimal() for field in fields):
                    timings.append((int(fields[0]), int(fields[2])))
    if len(timings) != count or any(len(x) != CAL_COUNT for x in calibration.values()):
        raise ValueError('incomplete calibration, validation or trial records')
    if validation is not None:
        if compact or any(len(b) != BLOCK_SIZE for blocks in validation.values() for b in blocks):
            raise ValueError('mixed or incomplete legacy validation records')
    elif len(compact) != count:
        raise ValueError('incomplete compact validation records')
    return calibration, validation, compact, timings


def legacy_trials(directory, validation, count):
    with (directory / 'trial-diagnostics.csv').open() as stream:
        traces = list(csv.DictReader(stream))
    if len(traces) != count:
        raise ValueError('incomplete trial diagnostics')
    for trial, trace in enumerate(traces):
        mask = int(trace['reason_mask'])
        if (int(trace['trial']) != trial or not 0 <= mask <= 15
                or trace['target_checked'] != '1' or trace['start_checked'] != '1'
                or int(trace['accepted']) != int(mask == 0)):
            raise ValueError(f'inconsistent trial diagnostics on trial {trial}')
        yield (mask, int(trace['long_ticks']), int(trace['short_ticks']),
               *(validation[phase][trial] for phase in PHASES))


def calibration_range(samples):
    medians = sorted(statistics.median(samples[i:i + BLOCK_SIZE])
                     for i in range(0, CAL_COUNT, BLOCK_SIZE))
    return medians[1], medians[-2]


def write_csv(path, header, rows):
    with path.open('w', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(header)
        writer.writerows(rows)


def compare(directory, ticks_per_us, count, start, target):
    if not math.isfinite(ticks_per_us) or ticks_per_us <= 0 or not 2 <= count <= MAX_TRIALS:
        raise ValueError('invalid TSC rate or trial count')
    frequencies = {'target': target, 'start': start}
    calibration, validation, compact, raw_timings = load_samples(directory / 'raw.txt', count, frequencies)
    ranges = {phase: calibration_range(calibration[phase]) for phase in PHASES}
    a, b = ranges.values()
    if not (a[1] < b[0] or b[1] < a[0]):
        raise ValueError('median calibration ranges overlap')
    trials = compact if validation is None else legacy_trials(directory, validation, count)
    rows = []
    for trial, (mask, long_ticks, short_ticks, target_block, start_block) in enumerate(trials):
        if (raw_timings[trial] != ((0, 0) if mask else (long_ticks, short_ticks))
                or not long_ticks >= short_ticks > 0):
            raise ValueError(f'inconsistent trial diagnostics on trial {trial}')
        medians = [statistics.median(block) for block in (target_block, start_block)]
        target_ok, start_ok = (lo <= m <= hi for m, (lo, hi) in zip(medians, ranges.values()))
        # Reuse the original target detection and return limits (bits 1 and 8).
        original = mask == 0
        median_ok = not (mask & 9) and target_ok and start_ok
        rows.append([trial, long_ticks / ticks_per_us, short_ticks / ticks_per_us, mask,
                     *medians, int(target_ok), int(start_ok), int(original), int(median_ok)])

    for index, row in enumerate(rows):
        following = rows[index + 1] if index + 1 < count else None
        row.extend(int(bool(following and row[col] and following[col])) for col in (8, 9))

    write_csv(directory / 'median-reference.csv', ('phase', 'requested_khz', 'median_low', 'median_high'),
              [(phase, frequencies[phase], *ranges[phase]) for phase in PHASES])
    write_csv(directory / 'median-comparison.csv',
              ('trial', 'long_us', 'short_us', 'author_reason_mask', 'target_median_ticks',
               'start_median_ticks', 'median_target_ok', 'median_start_ok', 'author_raw',
               'median_raw', 'author_shift_minus_1', 'median_shift_minus_1'), rows)

    groups = {
        'author_raw': [r[2] for r in rows if r[8]],
        'median_raw': [r[2] for r in rows if r[9]],
        'author_shift_minus_1': [r[2] for r in rows if r[10]],
        'median_shift_minus_1': [r[2] for r in rows if r[11]],
        'both': [r[2] for r in rows if r[8] and r[9]],
        'median_only': [r[2] for r in rows if r[9] and not r[8]],
        'author_only': [r[2] for r in rows if r[8] and not r[9]],
        'neither': [r[2] for r in rows if not r[8] and not r[9]],
    }
    summary = []
    for name, values in groups.items():
        values.sort()
        n = len(values)
        stats = (values[0], statistics.median(values), values[math.ceil(.95 * n) - 1],
                 values[-1]) if n else ('',) * 4
        summary.append((name, count, n, *stats))
    write_csv(directory / 'median-summary.csv',
              ('group', 'attempted', 'count', 'min_us', 'median_us', 'p95_us', 'max_us'), summary)


if __name__ == '__main__':
    if len(sys.argv) != 6:
        raise SystemExit('usage: analyze_median_comparison.py DIR TSC_TICKS_PER_US COUNT START TARGET')
    try:
        compare(Path(sys.argv[1]), float(sys.argv[2]), *map(int, sys.argv[3:]))
    except (ValueError, OSError, KeyError, csv.Error) as error:
        raise SystemExit(f'median comparison: {error}') from error

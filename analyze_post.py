#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Analyze post-detection data, including candidates rejected by the original CI."""
import csv
import math
import statistics
import sys
from pathlib import Path

LIMIT = 5_000_000
SAMPLES = [f'tick_{i}' for i in range(100)]


def read(folder, name):
    with (folder / name).open() as f:
        return list(csv.DictReader(f))


def write(folder, name, rows):
    with (folder / name).open('w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def analyze(folder):
    ref, = [r for r in read(folder, 'median-reference.csv') if r['phase'] == 'target']
    low, high = float(ref['median_low']), float(ref['median_high'])
    candidates = read(folder, 'median-comparison.csv')
    trials = read(folder, 'trials.csv')
    if not 0 < low <= high or len(candidates) != 100 or len(trials) != 100:
        raise ValueError('bad reference or missing trials')
    blocks, results = [], []
    with (folder / 'post.csv').open() as f:
        source = csv.DictReader(f)
        for i, (candidate, trial) in enumerate(zip(candidates, trials)):
            if int(candidate['trial']) != i or int(trial['trial']) != i:
                raise ValueError('trial order mismatch')
            previous = count = streak = invalid = 0
            first = third = onset = None
            last = None
            while previous < LIMIT:
                r = next(source, None)
                if not r or None in r or int(r['trial']) != i or int(r['block']) != count or count >= 192:
                    raise ValueError(f'incomplete or unordered trace at trial {i}')
                begin, end = int(r['begin_ns']), int(r['end_ns'])
                cpu, cycles = int(r['thread_ns']), int(r['cycles'])
                ticks = [int(r[k]) for k in SAMPLES]
                if not previous <= begin < end or min(ticks) <= 0:
                    raise ValueError(f'invalid timing at trial {i}')
                median = statistics.median(ticks)
                if not count and (ticks[0] != int(trial['target_first_ticks']) or
                                  median != float(candidate['target_median_ticks'])):
                    raise ValueError(f'first block differs from validation at trial {i}')
                gap = begin - previous
                width = end - begin
                # Conservative continuity guard, not a second frequency threshold.
                valid = gap <= 10_000 and 0.90 <= cpu / width <= 1.10 and cycles > 0
                within = end <= LIMIT
                hit = valid and within and low <= median <= high
                if within:
                    invalid += int(not valid)
                    last = int(hit) if valid else None
                if hit:
                    if first is None:
                        first = end
                    if not streak:
                        run_start = begin
                    streak += 1
                    if streak == 3 and third is None:
                        onset, third = run_start, end
                else:
                    streak = 0
                blocks.append(dict(trial=i, block=count, begin_us=begin/1000, end_us=end/1000,
                                   thread_fraction=cpu/width,
                                   cycles_per_thread_us=cycles*1000/cpu if cpu > 0 else None,
                                   gap_us=gap/1000, median_ticks=median, mean_ticks=statistics.mean(ticks),
                                   ticks_1638=ticks.count(1638), ticks_1680=ticks.count(1680),
                                   valid=int(valid), within_5ms=int(within), hit=int(hit)))
                previous, count = end, count + 1
            initial = float(candidate['short_us'])
            results.append(dict(trial=i, first_detection_us=initial, first_block_ticks=candidate['target_median_ticks'],
                                first_hit_after_us=None if first is None else first/1000,
                                run_begin_after_us=None if onset is None else onset/1000,
                                confirmed_after_us=None if third is None else third/1000,
                                confirmed_from_write_us=None if third is None else initial+third/1000,
                                last_full_hit=last, invalid_full_blocks=invalid, blocks=count,
                                ci_raw=candidate['author_raw'], median_raw=candidate['median_raw']))
        if next(source, None) is not None:
            raise ValueError('unexpected rows after final block')
    summary = []
    for key in ('first_detection_us', 'first_hit_after_us', 'confirmed_after_us', 'confirmed_from_write_us'):
        values = sorted(r[key] for r in results if r[key] is not None)
        n = len(values)
        summary.append(dict(metric=key, observed=n, missing=100-n,
                            median_us=statistics.median(values) if n else None,
                            p95_us=values[math.ceil(.95*n)-1] if n else None))
    write(folder, 'post-blocks.csv', blocks)
    write(folder, 'post-trials.csv', results)
    write(folder, 'post-summary.csv', summary)
    print('POST target_khz={} range=[{},{}] confirmed={}/100 last_full_hits={} invalid_full_blocks={}'.format(
        ref['requested_khz'], low, high, summary[2]['observed'],
        sum(r['last_full_hit'] == 1 for r in results), sum(r['invalid_full_blocks'] for r in results)))


if __name__ == '__main__':
    analyze(Path(sys.argv[1]))

#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline SVG plots. No package download, GUI or hardware access."""
import argparse
import csv
import math
from collections import Counter, defaultdict
from html import escape
from pathlib import Path
from statistics import median

BLUE = '#006d87'
ORANGE = '#bb501b'
INK = '#193246'
GREY = '#627488'
LIGHT = '#d7e2ea'


def write_csv(path, rows):
    with path.open('w', newline='') as stream:
        w = csv.DictWriter(stream, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def settings(folder):
    p = folder / 'settings.txt'
    return dict(line.split('=', 1) for line in p.read_text().splitlines() if '=' in line) if p.exists() else {}


class Figure:
    def __init__(self, title, height):
        self.items = [f'<svg xmlns="http://www.w3.org/2000/svg" width="1120" height="{height}" '
                      f'viewBox="0 0 1120 {height}" font-family="DejaVu Sans, sans-serif">',
                      '<rect width="100%" height="100%" fill="white"/>']
        self.text(38, 44, title, 25, INK)

    def text(self, x, y, value, size=15, color=GREY, anchor='start'):
        self.items.append(f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" '
                          f'text-anchor="{anchor}">{escape(str(value))}</text>')

    def line(self, x1, y1, x2, y2, color=LIGHT):
        self.items.append(f'<path stroke="{color}" d="M{x1},{y1} L{x2},{y2}"/>')

    def dot(self, x, y, color, radius=2.2):
        self.items.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="{radius}" fill="{color}"/>')

    def save(self, path):
        path.write_text('\n'.join(self.items + ['</svg>']), encoding='utf-8')
        print('Graph', path)


def latency(folder):
    comparison = folder / 'median-comparison.csv'
    dual = comparison.is_file()
    with (comparison if dual else folder / 'converted.csv').open() as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise ValueError(f'{folder}: no trial records')
    series = [('Author', 'author_shift_minus_1' if dual else 'author_filter', BLUE)]
    if dual:
        series.append(('Median', 'median_shift_minus_1', ORANGE))
    info = settings(folder)
    title = f'{folder.parent.name} / {folder.name}' if folder.name in ('forward', 'reverse') else folder.name
    if 'start_khz' in info:
        title += f"    {int(info['start_khz'])/1000:g} → {int(info['target_khz'])/1000:g} MHz"
    fig = Figure('Transition latency    |    ' + title, 660)
    fig.text(38, 78, 'short_us   ·   shift(−1) filter   ·   grouped counts per bin   ·   intervals include the left endpoint')
    candidates = []
    groups = [[] for _ in series]
    for i, row in enumerate(rows):
        value = float(row['short_us'])
        if int(row['trial']) != i or not math.isfinite(value) or value < 0:
            raise ValueError(f'{folder}: invalid trial {i}')
        if value > 0:
            candidates.append((i, value))
        for group, (_, key, _) in zip(groups, series):
            if row[key] not in ('0', '1') or (row[key] == '1' and not value):
                raise ValueError(f'{folder}: inconsistent {key}')
            if row[key] == '1':
                group.append(value)
    for i, ((name, _, color), group) in enumerate(zip(series, groups)):
        desc = f'{name}   {len(group):,} / {len(rows):,} accepted'
        if group:
            desc += f'    median {median(group):,.2f} µs    range {min(group):,.2f} – {max(group):,.2f} µs'
        fig.text(38, 112 + i * 26, desc, 17, color)

    values = [v for group in groups for v in group]
    if values:
        width = 25 * max(1, math.ceil((max(values) - min(values)) / (25 * 80)))
        left = int(min(values) // width)
        n = max(5, int(max(values) // width) - left + 1)
        counts = [Counter(int(v // width) - left for v in group) for group in groups]
        unit = max(1, math.ceil(max(max(c.values(), default=0) for c in counts) / 4))
        fig.text(38, 176, f'Accepted trials   /   {width:,} µs bin', 16, INK)
        for j in range(5):
            y = 376 - 45 * j
            fig.line(100, y, 1050, y)
            fig.text(89, y+5, f'{unit*j:,}', anchor='end')
        for j in range(0, n+1, math.ceil(n/7)):
            fig.text(100 + j*950/n, 398, f'{(left+j)*width:,}', anchor='middle')
        for k, (count, (_, _, color)) in enumerate(zip(counts, series)):
            bar = 950 / n / (len(series)+0.5)
            for b, num in count.items():
                x, h = 100 + b*950/n + (k+.25)*bar, 45*num/unit
                fig.items.append(f'<rect x="{x}" y="{376-h}" width="{bar}" height="{h}" fill="{color}"/>')
        fig.text(575, 423, 'Detection delay (µs)', anchor='middle')
    else:
        fig.text(560, 285, 'No accepted trials   ·   no latency distribution', 23, ORANGE, 'middle')
    fig.text(38, 462, 'Recorded positive delays (µs)   ·   includes excluded trials where available', 16, INK)
    if candidates:
        low, high = min(v for _, v in candidates), max(v for _, v in candidates)
        if low == high:
            low, high = max(0, low-1), high+1
        for j in range(3):
            fig.line(106, 588-50*j, 1050, 588-50*j)
            fig.text(99, 593-50*j, f'{low+(high-low)*j/2:,.2f}', 13, anchor='end')
        for i, value in candidates:
            fig.dot(106 + i*944/max(1,len(rows)-1), 588-100*(value-low)/(high-low), GREY, 1.8)
        fig.text(106, 614, '0')
        fig.text(1050, 614, len(rows)-1, anchor='end')
        fig.text(578, 635, 'Trial index', anchor='middle')
    else:
        fig.text(560, 553, 'No positive times retained', anchor='middle')
    fig.save(folder / 'latency.svg')


def read_trace(folder):
    """Validate ordering, true elapsed coverage and all raw sample positions."""
    header = 'trial block write_begin_ns write_done_ns begin_ns end_ns thread_ns cycles'.split()
    header += [f'ticks_{i}' for i in range(100)]
    blocks = []
    trial, block, last_end = 0, -5, 0
    with (folder / 'probe.csv').open() as f:
        reader = csv.reader(f)
        if next(reader, None) != header:
            raise ValueError('unexpected 20 ms trace header')
        for row in reader:
            t, b, before, done, start, end, cpu, cycles, *ticks = map(int, row)
            if (trial >= 10 or (t,b) != (trial,block) or b >= 763 or len(ticks) != 100 or
                    min(ticks) <= 0 or not 0 < before <= done or not last_end <= start < end or
                    min(cpu, cycles) < 0 or (end > before if b < 0 else start < done)):
                raise ValueError(f'invalid 20 ms trace at row {reader.line_num}')
            if b == -5:
                request = before, done
            if request != (before, done):
                raise ValueError('request timestamp changed during trial')
            begin_us, end_us = (start-done)/1000, (end-done)/1000
            gap = (start-done if b == 0 else start-last_end) / 1000 if b != -5 else 0
            fraction = cpu/(end-start)
            valid = .90 <= fraction <= 1.05 and cycles > 0 and end-start <= 200000 and end_us <= 20000
            blocks.append(dict(trial=t, block=b, write_us=(done-before)/1000,
                               begin_us=begin_us, end_us=end_us, gap_us=gap,
                               thread_fraction=fraction, valid=int(valid),
                               gadd_s=102400/(end-start), cycles_per_thread_us=cycles*1000/cpu if cpu else 0,
                               mean_ticks=sum(ticks)/100, median_ticks=median(ticks),
                               ticks_1638=ticks.count(1638), ticks_1680=ticks.count(1680)))
            last_end = end
            block += 1
            if end_us >= 20000:
                trial += 1
                block = -5
    if trial != 10 or block != -5:
        raise ValueError('expected 10 complete trials reaching 20 ms')
    return blocks


def trace(folder):
    s = settings(folder)
    start, target = (int(s[key])/1000 for key in ('start_khz','target_khz'))
    blocks = read_trace(folder)
    write_csv(folder / 'trace-blocks.csv', blocks)
    metrics = [('gadd_s','ADD throughput (GADD/s, including loop overhead)'),
               ('cycles_per_thread_us','Core cycles / thread µs (approx. MHz)'),
               ('median_ticks','Median ΔTSC per 1024 ADD (ticks)')]
    bins = defaultdict(lambda: defaultdict(list))
    summaries = []
    for t in range(10):
        run = [r for r in blocks if r['trial'] == t]
        post = run[5:]
        good = [r for r in run if r['valid']]
        for r in good:
            mid = (r['begin_us']+r['end_us'])/2
            if mid >= 0:
                bins[int(mid//100)][t].append(r)
        baseline = [r['cycles_per_thread_us'] for r in good if r['block'] < 0]
        tail = [r['cycles_per_thread_us'] for r in good if r['begin_us'] >= 18000]
        coverage = sum(r['end_us']-r['begin_us'] for r in good if r['block'] >= 0)
        summaries.append(dict(trial=t, write_us=post[0]['write_us'], first_us=post[0]['begin_us'],
                              last_us=post[-1]['end_us'], max_gap_us=max(r['gap_us'] for r in post),
                              valid_coverage=coverage/20000, baseline_n=len(baseline), tail_n=len(tail),
                              baseline_mhz=median(baseline) if baseline else '',
                              tail_mhz=median(tail) if tail else '',
                              start_ok=int(len(baseline)>=3 and abs(median(baseline)/start-1)<=.05),
                              tail_ok=int(len(tail)>=10 and abs(median(tail)/target-1)<=.05)))
    write_csv(folder / 'trace-trials.csv', summaries)
    aggregate = []
    for b in range(200):
        groups = bins[b]
        point = dict(begin_us=b*100, end_us=(b+1)*100, trials=len(groups))
        for key, _ in metrics:
            point[key] = median(median(r[key] for r in g) for g in groups.values()) if groups else ''
        aggregate.append(point)
    write_csv(folder / 'trace-100us.csv', aggregate)
    fig = Figure(f'Request response    |    {start:g} → {target:g} MHz    ·    CPU 2', 1000)
    fig.text(38, 77, 'Grey   valid blocks, all trials         Orange   trial 0         Blue   100 µs window median across trials (n ≥ 5)')
    fig.text(38, 104, 'Start within 5%   {}/10       Final 2 ms within 5%   {}/10       Minimum valid coverage   {:.1%}'.format(
        sum(r['start_ok'] for r in summaries), sum(r['tail_ok'] for r in summaries),
        min(r['valid_coverage'] for r in summaries)), 16, INK)
    if not any(r['valid'] and r['block'] >= 0 for r in blocks):
        fig.text(560, 133, 'No valid post-request blocks', 16, ORANGE, 'middle')
    for i, (key,label) in enumerate(metrics):
        top = 168 + 272*i
        fig.text(38, top-22, label, 17, INK)
        points = [((r['begin_us']+r['end_us'])/2000, r[key], r['trial']) for r in blocks if r['valid']]
        values = [v for x,v,t in points if x >= -0.5]
        if key == 'cycles_per_thread_us':
            values.extend([start,target])
        if not values:
            fig.text(560, top+95, 'No valid blocks', anchor='middle')
            continue
        pad = max((max(values)-min(values))*.07, max(values)*.01, 1e-6)
        low, high = min(values)-pad, max(values)+pad
        def X(x):
            return 108+(x+.5)*46
        def Y(y):
            return top+190*(high-y)/(high-low)
        for j in range(5):
            y = low+(high-low)*j/4
            fig.line(X(-.5), Y(y), X(20), Y(y))
            fig.text(100, Y(y)+5, f'{y:,.3f}' if i == 0 else f'{y:,.0f}', 14, anchor='end')
        for x in range(0,21,2):
            fig.line(X(x), top, X(x), top+190, GREY if not x else LIGHT)
            fig.text(X(x), top+213, x, anchor='middle')
        for x,y,t in sorted(points, key=lambda p: p[2], reverse=True):
            if x >= -.5:
                fig.dot(X(x), Y(y), LIGHT if t else ORANGE, 1.9 if t else 2.7)
        for p in aggregate:
            if p['trials'] >= 5:
                fig.dot(X((p['begin_us']+50)/1000), Y(p[key]), BLUE, 2.3)
    fig.text(575, 957, 'Time from request write completion (ms)   ·   negative times show the baseline', 17, INK, 'middle')
    fig.text(575, 982, 'Block midpoint   ·   100 measurements per block   ·   missing windows are not interpolated', 14, GREY, 'middle')
    fig.save(folder / 'trace-20ms.svg')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--validate', action='store_true')
    parser.add_argument('directory', type=Path, nargs='?')
    args = parser.parse_args()
    if args.check:
        return
    root = args.directory
    if not root or not root.is_dir():
        parser.error('expected an existing result directory')
    if args.validate:
        read_trace(root)
        return
    count = 0
    children = [p for p in sorted(root.iterdir()) if p.is_dir() and not p.is_symlink()]
    for folder in [root, *children, *(p for d in children for p in sorted(d.iterdir()))]:
        if not folder.is_dir() or folder.is_symlink() or folder.name == 'partial-analysis':
            continue
        if (folder / 'converted.csv').exists() or (folder / 'median-comparison.csv').exists():
            if 'fixed-path' not in folder.name:
                latency(folder)
                count += 1
        elif settings(folder).get('method') == 'request_trace_v1' and (folder / 'probe.csv').exists():
            trace(folder)
            count += 1
    if not count:
        parser.error(f'no latency or 20 ms data under {root}')


if __name__ == '__main__':
    main()

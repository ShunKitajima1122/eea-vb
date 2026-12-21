#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Render V-B latency and request traces with Matplotlib and NumPy under uv."""
import argparse
import csv
import math
import runpy
from collections import defaultdict
from pathlib import Path
from statistics import median

TSC_TICKS_PER_NS = 4.2  # EPYC 9175F request traces only, independent of requested MHz.
BLUE = '#006d87'
ORANGE = '#bb501b'
INK = '#193246'
GREY = '#627488'
LIGHT = '#d7e2ea'


OUTLIER_FACTOR = 2  # A sample above twice the block median is treated as an interruption.


def trimmed_mean(ticks):
    """Mean without interruption samples, and the number of excluded samples.

    Adjacent 100 MHz steps change ΔTSC by under 10%, so a factor of two never
    removes samples of a frequency step within the block."""
    limit = OUTLIER_FACTOR*median(ticks)
    kept = [t for t in ticks if t <= limit]
    return sum(kept)/len(kept), len(ticks)-len(kept)


def write_csv(path, rows):
    with path.open('w', newline='') as stream:
        w = csv.DictWriter(stream, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def settings(folder):
    p = folder / 'settings.txt'
    return dict(line.split('=', 1) for line in p.read_text().splitlines() if '=' in line) if p.exists() else {}


def plot_modules():
    # The raw trace validator also runs independently of the drawing code.
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    import numpy as np

    plt.rcParams.update({
        'svg.fonttype': 'none', 'font.family': 'DejaVu Sans', 'font.size': 10,
        'text.color': INK, 'axes.labelcolor': INK, 'axes.titleweight': 'bold',
        'axes.titlelocation': 'left', 'axes.titlepad': 12, 'axes.edgecolor': LIGHT,
        'axes.spines.top': False, 'axes.spines.right': False, 'axes.spines.left': False,
        'axes.axisbelow': True, 'axes.grid': True, 'axes.grid.axis': 'y',
        'grid.color': LIGHT, 'grid.linewidth': .7, 'xtick.color': GREY,
        'ytick.color': GREY, 'xtick.major.size': 0, 'ytick.major.size': 0,
        'axes.formatter.useoffset': False, 'legend.frameon': False,
        'text.parse_math': False,
    })
    return plt, np


def save_figure(fig, folder, stem, plt):
    from matplotlib.ticker import AutoMinorLocator
    for ax in fig.axes:
        if not ax.axison:
            continue
        if not ax.get_xlabel() or not ax.get_ylabel():
            raise ValueError(f'{stem}: both axis titles are required')
        ax.set_ylabel(ax.get_ylabel(), rotation=90, rotation_mode='anchor',
                      ha='center', va='bottom', labelpad=10)
        if ax.yaxis.isDefault_minloc:
            ax.yaxis.set_minor_locator(AutoMinorLocator(2))
        ax.xaxis.set_minor_locator(AutoMinorLocator(4))
        ax.tick_params(which='minor', length=2, color=GREY)
        ax.grid(which='minor', axis='both', color='#edf1f5', linewidth=.45)
    try:
        for ext in ('svg', 'png'):
            path = folder / f'{stem}.{ext}'
            fig.savefig(path, dpi=160, facecolor='white')
            print('Graph', path.parent.name, path.name)
    finally:
        plt.close(fig)


def message(ax, text):
    ax.text(.5, .5, text, ha='center', va='center', color=GREY,
            transform=ax.transAxes, fontsize=13)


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
    title = folder.name
    if 'strategy' in info:
        title = f"{info['strategy']} / {folder.name}"
    if len(title) > 30:
        title = title[:27] + '…'
    if 'start_khz' in info:
        title += f"    {int(info['start_khz'])/1000:g} → {int(info['target_khz'])/1000:g} MHz"
    plt, np = plot_modules()
    from matplotlib.ticker import MaxNLocator, StrMethodFormatter

    delays = np.array([float(row['short_us']) for row in rows])
    for i, row in enumerate(rows):
        if int(row['trial']) != i or not np.isfinite(delays[i]) or delays[i] < 0:
            raise ValueError(f'{folder}: invalid trial {i}')
        for _, key, _ in series:
            if row[key] not in ('0', '1') or (row[key] == '1' and not delays[i]):
                raise ValueError(f'{folder}: inconsistent {key}')
    groups = [delays[[r[key] == '1' for r in rows]] for _, key, _ in series]
    fig, hist = plt.subplots(figsize=(11, 5.5))
    fig.subplots_adjust(left=.12, right=.965, top=.75, bottom=.095, hspace=.76)
    fig.text(.055, .933, 'Transition latency    |    ' + title, size=17, weight='bold')
    for i, ((name, _, color), group) in enumerate(zip(series, groups)):
        desc = f'{name}   {group.size:,} / {len(rows):,} accepted'
        if group.size:
            desc += (f'     median {np.median(group):,.2f} µs'
                     f'     range {group.min():,.2f} – {group.max():,.2f} µs')
        fig.text(.055, .879 - i*.036, desc, size=11, color=color)

    values = np.concatenate(groups)
    hist.set(xlabel='Detection delay (µs)', ylabel='Trials (count)')
    if values.size:
        width = 25 * max(1, math.ceil(np.ptp(values) / (25 * 80)))
        left = int(values.min() // width)
        n = max(5, int(values.max() // width) - left + 1)
        # Always end strictly above max, including a maximum on a bin edge.
        edges = (left + np.arange(n + 1, dtype=float)) * width
        bar = width * .84 / len(groups)
        for k, (group, (_, _, color)) in enumerate(zip(groups, series)):
            counts, _ = np.histogram(group, bins=edges)
            hist.bar(edges[:-1] + .08*width + k*bar, counts, width=bar, align='edge', color=color)
        hist.set_title(f'Accepted trials   ·   shift(−1) filter   ·   {width:,} µs bins')
        hist.set(xlim=(edges[0], edges[-1]))
        hist.set_xticks(edges[::math.ceil(n/9)])
        hist.xaxis.set_major_formatter(StrMethodFormatter('{x:,.0f}'))
        hist.yaxis.set_major_locator(MaxNLocator(nbins=8, integer=True))
    else:
        message(hist, 'No accepted trials   ·   no latency distribution')

    save_figure(fig, folder, 'latency', plt)
    fig, scatter = plt.subplots(figsize=(11, 5), layout='constrained')
    fig.suptitle(title, weight='bold')
    positive = np.flatnonzero(delays > 0)
    scatter.set_title('Recorded positive delays   ·   includes excluded trials where available')
    scatter.set(xlabel='Trial index', ylabel='Delay (µs)', xlim=(-.5, len(rows)-.5))
    if positive.size:
        scatter.scatter(positive, delays[positive], s=13, color=GREY, linewidths=0)
        scatter.xaxis.set_major_locator(MaxNLocator(nbins=10, integer=True))
        scatter.yaxis.set_major_locator(MaxNLocator(nbins=6))
    else:
        message(scatter, 'No positive times retained')
    save_figure(fig, folder, 'latency-trials', plt)


TRACE_V2 = 'epyc_trace_v2'
TRACE_V3 = 'amd_trace_v3'
INTEL_TRACE = 'intel_trace_v1'
CALIBRATED_TRACES = (TRACE_V3, INTEL_TRACE)
MATCHED_TRACES = (*CALIBRATED_TRACES, TRACE_V2, 'epyc7373x_matched_trace_v1')
# These are file format identifiers for archived traces.
PROFILE_TRACES = (*MATCHED_TRACES, 'epyc7373x_trace_v1', 'epyc7443p_trace_v1')


def trace_parameters(s):
    if s.get('method') in CALIBRATED_TRACES:
        if s.get('trace_us') != '30000':
            raise ValueError('expected a 30 ms observation window')
        return 30000, 'estimated_mhz'
    return 20000, 'cycles_per_thread_us'


def intel_block_limit(folder, low, high, *, trace):
    """Replay endpoint limits and rejection decisions from the block report."""
    with (folder/'calibration-blocks.csv').open() as stream:
        rows = list(csv.DictReader(stream))
    phases = ['fit','check'] if trace else ['fit']
    if len(rows)!=200*len(phases):
        raise ValueError('incomplete calibration block report')
    limits = {}
    offset = 0
    for phase in phases:
        for khz in (low,high):
            group = rows[offset:offset+100]
            offset += 100
            times = [int(r['elapsed_ns']) for r in group]
            if phase=='fit':
                limits[khz] = min(1000000,math.ceil(1.5*median(times)))
            limit = limits[khz]
            usable = 0
            for i,(r,ns) in enumerate(zip(group,times)):
                removed = int(r['outliers'])
                reason = ('clock' if not ns else 'timeout' if ns>limit else
                          'outliers' if removed>10 else 'ok')
                if (r['phase']!=phase or int(r['khz'])!=khz or int(r['block'])!=i or
                        ns<0 or not 0<=removed<=100 or int(r['limit_ns'])!=limit or r['reason']!=reason):
                    raise ValueError('inconsistent calibration block report')
                usable += reason=='ok'
            if usable<90:
                raise ValueError('insufficient usable calibration blocks')
    return max(limits.values())


def block_ns(s):
    if s.get('method') == INTEL_TRACE:
        if 'calibration_rule' in s or 'block_limit_ns' in s:
            limit = int(s.get('block_limit_ns',0))
            if s.get('calibration_rule')!='median_1.5_cap_1ms' or not 0<limit<=1000000:
                raise ValueError('invalid Intel trace block limit')
            return limit
        # Archived Intel runs predate measured limits.
        low = min(int(s[k]) for k in ('start_khz','target_khz'))
        return max(200000, (160000000000+low-1)//low)
    return 200000


def tail_minimum(s):
    # Intel blocks can last almost B, so only floor(2 ms / B) - 1 always fit in the last 2 ms.
    n = 2000000//block_ns(s)
    return max(1, n-1 if s.get('method') == INTEL_TRACE else n)


def trace_model(folder, low, high):
    """Recompute the model and verify the separate PMU comparison on replay."""
    with (folder/'trace-calibration.csv').open() as stream:
        rows = list(csv.DictReader(stream))
    if [int(r['khz']) for r in rows] != [low, high]:
        raise ValueError('unexpected trace calibration endpoints')
    dl, dh = (float(r['center_ticks']) for r in rows)
    if not 0 < dh < dl or not math.isfinite(dl) or abs(dl*low/(dh*high)-1) > .05:
        raise ValueError('inconsistent trace controls')
    grid = runpy.run_path(str(Path(__file__).with_name('grid_latency.py')))
    fit = grid['fit_ticks']({low: dict(mean_center_ticks=dl), high: dict(mean_center_ticks=dh)})
    for r in rows:
        mhz = int(r['khz'])/1000
        check, pmu, estimate, error = (float(r[k]) for k in
                                       ('check_ticks','pmu_mhz','estimated_mhz','error_mhz'))
        expected = grid['estimate_mhz'](check, fit)
        if (not 90 <= int(r['usable']) <= 100 or not expected or
                not all(math.isfinite(x) and x > 0 for x in (check, pmu, estimate)) or
                not math.isclose(estimate, expected, abs_tol=1e-8) or
                not math.isclose(error, abs(expected-pmu), abs_tol=1e-8) or
                max(abs(pmu-mhz), abs(expected-pmu)) > min(75, mhz*.05)):
            raise ValueError('trace frequency cross-check failed')
    return fit


def read_trace(folder, *, model_out=None):
    s = settings(folder)
    if s.get('method') not in PROFILE_TRACES:
        return list(iter_trace(folder, grid_stats=True))
    rate = float(s['tsc_ticks_per_ns'])
    trials = int(s['trials'])
    duration, _ = trace_parameters(s)
    mode = f'trace-{duration//1000}ms'
    expected = {mode: 10, mode+'-pilot': 2}
    low, high = sorted(int(s[key]) for key in ('start_khz','target_khz'))
    if s['method'] in MATCHED_TRACES:
        sweep = runpy.run_path(str(Path(__file__).with_name('grid_sweep.py')))
        levels = sweep['intel_levels' if s['method']==INTEL_TRACE else 'acpi_levels'](s['levels_khz'])
        if low == high or low not in levels or high not in levels:
            raise ValueError('unexpected matched trace pair')
    if (trials != expected.get(s['strategy']) or not .1 <= rate <= 10
            or (s['method'] != INTEL_TRACE and (not 800000 <= low < high < 10000000 or low%1000 or high%1000))):
        raise ValueError('invalid request trace settings')
    if s['method']==INTEL_TRACE and ('calibration_rule' in s or 'block_limit_ns' in s or
                                      (folder/'calibration-blocks.csv').exists()):
        if 'block_limit_ns' not in s or block_ns(s)!=intel_block_limit(folder,low,high,trace=True):
            raise ValueError('trace block limit does not match calibration')
    fit = trace_model(folder, low, high) if s['method'] in CALIBRATED_TRACES else None
    capacity = {TRACE_V2: 1024, TRACE_V3: 4096, INTEL_TRACE: 4096}.get(s['method'], 768)
    blocks = list(iter_trace(folder, trials, duration, capacity, rate, fit=fit, max_ns=block_ns(s)))
    if fit and model_out:
        write_csv(model_out / 'tick-model.csv', [fit])
    if not any(r['valid'] and r['block'] >= 0 for r in blocks):
        raise ValueError('no valid post-request frequency measurements')
    return blocks


# Allow one block plus 50 us for the gaps beside it (250 us for a 200 us limit).
# At 1.5 GHz a block lasts about 94 us, so 100 us rejected any single loss.
MAX_UNOBSERVED_US = 250


def matched_quality(run, start, target, duration_us=20000, frequency='cycles_per_thread_us', max_ns=200000, minimum=None):
    """Include invalid blocks and both edges when measuring unobserved time."""
    good = [r for r in run if r['valid']]
    post = [r for r in good if r['block'] >= 0]
    # Use the clock's native ns for exact 250 us and 90% boundary checks.
    ends = [0] + [round(r['end_us']*1000) for r in post]
    begins = [round(r['begin_us']*1000) for r in post] + [duration_us*1000]
    left,right = max(zip(ends,begins),key=lambda p:p[1]-p[0])
    gap = (right-left)/1000
    coverage = sum(e-b for b,e in zip(begins,ends[1:]))/(duration_us*1000)
    hits = sum(r['block'] < 0 and abs(r[frequency]-start)<=start*.05 for r in good)
    tail = [r[frequency] for r in post if r['begin_us'] >= duration_us-2000]
    failures = []
    if hits < 4:
        failures.append('start_hits<4')
    minimum = minimum or max(1, 2000000//max_ns)
    if len(tail) < minimum:
        failures.append(f'tail_blocks<{minimum}')
    elif abs(median(tail)-target)>target*.05:
        failures.append('tail_error>5%')
    if coverage < .90:
        failures.append('coverage<90%')
    max_gap = MAX_UNOBSERVED_US + (max_ns-200000+999)//1000
    if gap > max_gap:
        failures.append(f'gap>{max_gap}us')
    return dict(start_hits=hits, max_unobserved_us=gap, coverage_fraction=coverage,
                unobserved_begin_us=left/1000, unobserved_end_us=right/1000,
                tail_blocks=len(tail), tail_median_mhz=median(tail) if tail else '',
                quality_ok=int(not failures), quality_failures=';'.join(failures))


def validate_trace(folder):
    blocks = read_trace(folder)
    s = settings(folder)
    if s.get('method') in MATCHED_TRACES and s['strategy'].endswith('-pilot'):
        for t in range(int(s['trials'])):
            report = matched_quality([r for r in blocks if r['trial']==t],
                                     int(s['start_khz'])/1000, int(s['target_khz'])/1000, *trace_parameters(s), block_ns(s),
                                     tail_minimum(s))
            if not report['quality_ok']:
                raise ValueError(f'{folder.name}: trial {t} failed matched pilot: {report}')


def iter_trace(folder, trials=10, duration_us=20000, capacity=768, ticks_per_ns=TSC_TICKS_PER_NS, *, grid_stats=False, fit=None, max_ns=200000):
    """Validate ordering, true elapsed coverage and all raw sample positions."""
    header = 'trial block write_begin_ns write_done_ns begin_ns end_ns'.split()
    if fit is None:
        header += ['thread_ns', 'cycles']
    header += [f'ticks_{i}' for i in range(100)]
    trial, block, last_end = 0, -5, 0
    with (folder / 'probe.csv').open() as f:
        reader = csv.reader(f)
        if next(reader, None) != header:
            raise ValueError('unexpected request trace header')
        for row in reader:
            t, b, before, done, start, end, *ticks = map(int, row)
            if fit is None:
                cpu, cycles, *ticks = ticks
            if (trial >= trials or (t,b) != (trial,block) or b >= capacity-5 or len(ticks) != 100 or
                    min(ticks) <= 0 or not 0 < before <= done or not last_end <= start < end or
                    (fit is None and min(cpu, cycles) < 0) or (end > before if b < 0 else start < done)):
                raise ValueError(f'invalid request trace at row {reader.line_num}')
            if b == -5:
                request = before, done
            if request != (before, done):
                raise ValueError('request timestamp changed during trial')
            begin_us, end_us = (start-done)/1000, (end-done)/1000
            gap = (start-done if b == 0 else start-last_end) / 1000 if b != -5 else 0
            valid = end-start <= max_ns and end_us <= duration_us
            center = median(ticks)
            mean = sum(ticks)/100
            trimmed, outliers = trimmed_mean(ticks)
            result = dict(trial=t, block=b, write_us=(done-before)/1000,
                          begin_us=begin_us, end_us=end_us, gap_us=gap)
            if fit is None:
                fraction = cpu/(end-start)
                valid = valid and .90 <= fraction <= 1.05 and cycles > 0
                result['thread_fraction'] = fraction
            else:
                delta = trimmed-fit['a_ticks']
                valid = valid and outliers <= 10 and delta > 0
            result.update(valid=int(valid), execution_ns=mean/ticks_per_ns,
                          median_execution_ns=center/ticks_per_ns)
            if fit is None:
                result['cycles_per_thread_us'] = cycles*1000/cpu if cpu else 0
            else:
                result['estimated_mhz'] = fit['b_tick_mhz']/delta if valid else ''
            # Preserve the CSV column order used by the grid experiments and legacy replay.
            if grid_stats:
                result['ticks_gcd'] = math.gcd(*ticks)
            result.update(mean_ticks=mean, median_ticks=center,
                          trimmed_mean_ticks=trimmed, outlier_samples=outliers)
            if grid_stats:
                result.update(ticks_1638=ticks.count(1638), ticks_1680=ticks.count(1680))
            yield result
            last_end = end
            block += 1
            if end_us >= duration_us:
                trial += 1
                block = -5
    if trial != trials or block != -5:
        raise ValueError(f'expected {trials} complete trials reaching {duration_us} us')


def trace(folder, dest=None):
    dest = dest or folder
    s = settings(folder)
    start, target = (int(s[key])/1000 for key in ('start_khz','target_khz'))
    plt, np = plot_modules()
    duration_us, frequency = trace_parameters(s)
    blocks = read_trace(folder, model_out=dest)
    max_ns = block_ns(s)
    profile_trace = s.get('method') in PROFILE_TRACES
    trials = int(s['trials']) if profile_trace else 10
    rate = float(s['tsc_ticks_per_ns']) if profile_trace else TSC_TICKS_PER_NS
    if s.get('method') in MATCHED_TRACES:
        for row in blocks:
            row['latency_ticks'] = (row['trimmed_mean_ticks'] if row['outlier_samples'] <= 10
                                    and round(row['end_us']*1000)-round(row['begin_us']*1000) <= max_ns else '')
    calibrated = s.get('method') == 'grid_latency_v1'
    if calibrated:
        grid = runpy.run_path(str(Path(__file__).with_name('grid_latency.py')))
        refs = grid['calibrate'](folder/'grid-control.csv')
        fit = grid['fit_ticks'](refs)
        write_csv(dest / 'tick-model.csv', [fit])
        for row in blocks:
            row['estimated_mhz'] = grid['estimate_mhz'](row['mean_ticks'], fit)
    write_csv(dest / 'trace-blocks.csv', blocks)
    metrics = [('execution_ns',f'Mean execution time per 1024 ADD (ns)   ·   ΔTSC / {rate:g}'),
               ('cycles_per_thread_us','Core cycles / thread µs (approx. MHz)'),
               ('median_ticks','Median ΔTSC per 1024 ADD (ticks)')]
    if s.get('method') in CALIBRATED_TRACES:
        metrics[1] = ('estimated_mhz', 'Estimated frequency (MHz)   ·   trimmed ΔTSC = a + b/f')
    if calibrated:
        metrics.append(('estimated_mhz', 'Estimated frequency (MHz)   ·   ΔTSC = a + b/f'))
    if s.get('method') in MATCHED_TRACES:
        metrics.append(('latency_ticks', 'Trimmed mean ΔTSC (ticks)   ·   ≥ 90 samples'))
    bins = defaultdict(lambda: defaultdict(list))
    summaries = []
    for t in range(trials):
        run = [r for r in blocks if r['trial'] == t]
        post = run[5:]
        good = [r for r in run if r['valid']]
        for r in good:
            mid = (r['begin_us']+r['end_us'])/2
            if mid >= 0:
                bins[int(mid//100)][t].append(r)
        baseline = [r[frequency] for r in good if r['block'] < 0]
        tail = [r[frequency] for r in good if r['begin_us'] >= duration_us-2000]
        coverage = sum(r['end_us']-r['begin_us'] for r in good if r['block'] >= 0)
        summaries.append(dict(trial=t, write_us=post[0]['write_us'], first_us=post[0]['begin_us'],
                              last_us=post[-1]['end_us'], max_gap_us=max(r['gap_us'] for r in post),
                              valid_coverage=coverage/duration_us, baseline_n=len(baseline), tail_n=len(tail),
                              baseline_mhz=median(baseline) if baseline else '',
                              tail_mhz=median(tail) if tail else '',
                              start_ok=int(len(baseline)>=3 and abs(median(baseline)-start)<=start*.05),
                              tail_ok=int(len(tail)>=tail_minimum(s) and abs(median(tail)-target)<=target*.05)))
        if s.get('method') in MATCHED_TRACES:
            summaries[-1].update(matched_quality(run,start,target,duration_us,frequency,max_ns,tail_minimum(s)))
    write_csv(dest / 'trace-trials.csv', summaries)
    aggregate = []
    for b in range(duration_us//100):
        groups = bins[b]
        point = dict(begin_us=b*100, end_us=(b+1)*100, trials=len(groups))
        for key, _ in metrics:
            per_trial = [median(v) for g in groups.values() if (v := [r[key] for r in g if r[key] != ''])]
            if key in ('estimated_mhz','latency_ticks'):
                point[key+'_n'] = len(per_trial)
            point[key] = float(np.median(per_trial)) if per_trial else ''
        aggregate.append(point)
    write_csv(dest / 'trace-100us.csv', aggregate)
    stems = [f'trace-{duration_us//1000}ms', 'trace-cycles', 'trace-ticks', 'trace-frequency']
    if profile_trace:
        stems[1] = 'trace-frequency'
    if s.get('method') in MATCHED_TRACES:
        stems[3] = 'trace-latency-ticks'
    mid_ms = np.array([(r['begin_us']+r['end_us'])/2000 for r in blocks])
    valid = np.array([bool(r['valid']) for r in blocks]) & (mid_ms >= -.5)
    first = valid & np.array([r['trial'] == 0 for r in blocks])
    minimum = min(5, trials)
    supported = [p for p in aggregate if p['trials'] >= minimum]
    centers = [(p['begin_us']+50)/1000 for p in supported]
    from matplotlib.ticker import AutoMinorLocator, MaxNLocator, MultipleLocator
    for stem, (key, label) in zip(stems, metrics):
        fig, ax = plt.subplots(figsize=(11, 5), layout='constrained')
        model = 'Intel' if s.get('method') == INTEL_TRACE else 'AMD' if profile_trace else 'Request response'
        fig.suptitle(f'{model}    |    {start:.7g} → {target:.7g} MHz    ·    CPU 2    ·    n = {trials}', weight='bold')
        values = np.array([r[key] if r[key] != '' else np.nan for r in blocks])
        # Fall back to automatic intervals for a very wide range or test fixtures.
        span = np.ptp(values[valid]) if valid.any() else 0
        unit = {'cycles_per_thread_us': 200, 'estimated_mhz': 200, 'median_ticks': 210}.get(key)
        if profile_trace and key == 'median_ticks':
            unit = None
        if unit and 3*unit < span < 10*unit:
            ax.yaxis.set_major_locator(MultipleLocator(unit))
            ax.yaxis.set_minor_locator(AutoMinorLocator(5 if key == 'median_ticks' else 2))
        else:
            ax.yaxis.set_major_locator(MaxNLocator(nbins=8))
        ax.set_title(label)
        ax.set_ylabel({'execution_ns': 'Execution time (ns)',
                       'cycles_per_thread_us': 'Effective frequency (MHz)',
                       'estimated_mhz': 'Estimated frequency (MHz)',
                       'median_ticks': 'Median ΔTSC (ticks)',
                       'latency_ticks': 'Trimmed mean ΔTSC (ticks)'}[key])
        ax.axvspan(-.5, 0, color='#f1f4f8')
        ax.axvline(0, color=GREY, lw=1)
        if key in ('cycles_per_thread_us', 'estimated_mhz'):
            for level in (start, target):
                ax.axhline(level, color=GREY, linestyle='--', lw=.8)
        ax.scatter(mid_ms[valid], values[valid], s=10, color='#bdcbd6', linewidths=0,
                   label='Valid blocks')
        ax.scatter(mid_ms[first], values[first], s=14, color=ORANGE, linewidths=0,
                   label='Trial 0')
        aggregate_y = [p[key] if p[key] != '' and p.get(key+'_n', p['trials']) >= minimum else np.nan
                       for p in supported]
        ax.scatter(centers, aggregate_y, s=13, color=BLUE, linewidths=0,
                   label=f'100 µs median across trials (n ≥ {minimum})')
        if not np.any(valid & (mid_ms >= 0)):
            ax.text(.5, .5, 'No valid post-request blocks', ha='center', va='center',
                    transform=ax.transAxes, color=ORANGE)
        ax.grid(axis='x', color='#ecf0f4', linewidth=.6)
        ax.margins(y=.12)
        ax.set_xticks(np.arange(0, duration_us//1000+1, 1))
        ax.set(xlim=(-.5, duration_us/1000), xlabel='Time from request write completion (ms)')
        ax.legend(loc='upper center', bbox_to_anchor=(.5, -.15), ncols=3, markerscale=1.6)
        save_figure(fig, dest, stem, plt)
    if (folder/'voltage-source.json').is_file():
        voltage = runpy.run_path(str(Path(__file__).with_name('voltage_trace.py')))
        voltage['plot_voltage'](folder, dest, plt, save_figure, s)


def grid_plot(folder, dest=None, trials=None):
    replay = trials is not None
    if not replay:
        trials = runpy.run_path(str(Path(__file__).with_name('grid_latency.py')))['analyze'](folder)
    label = 'Baseline replay (exploratory)' if replay else 'Grid latency'
    plt, np = plot_modules()
    s = settings(folder)
    fig, ax = plt.subplots(figsize=(11, 5), layout='constrained')
    fig.suptitle(f"{label}    |    {int(s['start_khz'])/1000:g} → {int(s['target_khz'])/1000:g} MHz",
                 fontsize=16, weight='bold')
    kept = [r['arrival_us'] for r in trials if r['accepted']]
    title = f'{len(kept)} / {len(trials)} accepted'
    title += f'   ·   median arrival {np.median(kept):,.1f} µs' if kept else '   ·   no latency distribution'
    ax.set_title(title)
    for key, color, symbol, label in [
            ('tick_only_end_us', GREY, 'x', 'First median in tick band'),
            ('arrival_us', BLUE, 'o', 'Accepted arrival'),
            ('confirmed_us', ORANGE, '^', 'Confirmed (3rd block)')]:
        group = [r for r in trials if r[key] != '' and (key == 'tick_only_end_us' or r['accepted'])]
        ax.scatter([r['trial'] for r in group], [r[key]/1000 for r in group],
                   color=color, marker=symbol, label=label, s=36)
    ax.set(xlabel='Trial index', ylabel='Time after request (ms)', xticks=range(10), xlim=(-.5,9.5))
    ax.legend(loc='upper center', bbox_to_anchor=(.5, -.15), ncols=3)
    stem = 'replay-latency' if replay else 'grid-latency'
    save_figure(fig, dest or folder, stem, plt)
    fig, lag = plt.subplots(figsize=(11, 5), layout='constrained')
    lag.set_title('Delay from first in-band median to accepted arrival')
    if kept and all(t['arrival_us']==t['tick_only_end_us'] for t in trials if t['accepted']):
        message(lag, 'No additional delay for any accepted trial')
    elif kept:
        lag.bar([r['trial'] for r in trials if r['accepted']],
                [r['arrival_us']-r['tick_only_end_us'] for r in trials if r['accepted']], color=BLUE)
    else:
        message(lag, 'No accepted trials')
    lag.set(xlabel='Trial index', ylabel='Delay (µs)', xticks=range(10), xlim=(-.5,9.5))
    save_figure(fig, dest or folder, stem+'-lag', plt)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--replay', type=Path, metavar='NEW_DIRECTORY',
                        help='analyze paired legacy traces with held-out pre-request controls')
    parser.add_argument('--validate', action='store_true')
    parser.add_argument('directory', type=Path, nargs='?')
    args = parser.parse_args()
    if args.check:
        from io import BytesIO
        import matplotlib
        plt, np = plot_modules()
        fig, ax = plt.subplots(figsize=(2, 1))
        ax.plot(np.arange(2))
        for fmt in ('svg', 'png'):
            fig.savefig(BytesIO(), format=fmt)
        plt.close(fig)
        print(f'Plot check OK (Matplotlib {matplotlib.__version__}, NumPy {np.__version__})')
        return
    root = args.directory
    if not root or not root.is_dir():
        parser.error('expected an existing result directory')
    if args.replay:
        runpy.run_path(str(Path(__file__).with_name('grid_latency.py')))['replay'](root, args.replay)
        return
    if settings(root).get('method') in ('grid_sweep_v1', 'latency_only_v1', 'latency_only_v2', 'intel_latency_v1'):
        sweep = runpy.run_path(str(Path(__file__).with_name('grid_sweep.py')))
        sweep['report'](root)
        return
    if args.validate:
        validate_trace(root)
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
        elif (folder / 'probe.csv').exists() and settings(folder).get('method') in ('request_trace_v1', 'grid_latency_v1', *PROFILE_TRACES):
            trace(folder)
            if settings(folder)['method'] == 'grid_latency_v1':
                grid_plot(folder)
            count += 1
    if not count:
        parser.error(f'no latency or request trace data under {root}')


if __name__ == '__main__':
    main()

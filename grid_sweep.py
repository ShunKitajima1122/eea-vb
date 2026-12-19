#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded EPYC sweep. Analysis only, no privileged operations."""
import csv
from itertools import groupby, permutations
import math
from pathlib import Path
import random
import runpy
from statistics import median
import sys

grid = runpy.run_path(str(Path(__file__).with_name('grid_latency.py')))
plot = grid['plot']
write_csv = plot['write_csv']
settings = plot['settings']
DEFAULTS = (1500000, 2800000, 4200000)
PAIRS = tuple(permutations(DEFAULTS, 2))
DURATION = 40000
BIN = 100
METRICS = {'estimated_mhz': ('frequency', 'Estimated frequency (MHz)   ·   ΔTSC = a + b/f'),
           'execution_ns': ('execution', 'Time per 1024 ADD (ns)   ·   ΔTSC / 4.2'),
           'cycles_per_thread_us': ('cycles', 'Core cycles / thread µs'),
           'median_ticks': ('ticks', 'Median ΔTSC (ticks)')}


MILAN = {'epyc7373x': (16, 3050000), 'epyc7443p': (24, 2850000)}
# Profiles whose latency-only runs also accept SMT on (two threads per core,
# sibling of CPU i is i+cores, one acpi-cpufreq policy per logical CPU).
SMT_PROFILES = ('epyc7443p',)


def milan_threads(root, profile, policy_only=False):
    """Return 1 (SMT off or nosmt) or 2 (SMT on) from the online CPU list."""
    count = MILAN[profile][0]
    online = (root/'online').read_text().strip()
    if online == f'0-{count-1}':
        return 1
    if online == f'0-{2*count-1}' and profile in SMT_PROFILES:
        if policy_only:
            raise ValueError(f'{profile} 20 ms traces change policy2 only and cannot control the online SMT sibling '
                             f'CPU{2+count}; run them with SMT off')
        return 2
    raise ValueError(f'{profile} requires CPUs 0-{count-1} online'
                     + (f' (or 0-{2*count-1} with SMT on)' if profile in SMT_PROFILES else ''))


def milan_levels(text, profile='epyc7373x'):
    levels = tuple(map(int, text.split(',')))
    if (len(levels) != 3 or any(v%1000 for v in levels)
            or not 1000000 <= levels[0] <= 2000000
            or not 2800000 <= levels[2] <= MILAN[profile][1]
            or min(levels[1]-levels[0], levels[2]-levels[1]) < 200000):
        raise ValueError(f'unsupported {profile} frequency plan: {text}')
    return levels


def pairs_for(cfg):
    model = cfg.get('cpu_profile', 'epyc9175f')
    if model == 'epyc9175f':
        if 'levels_khz' in cfg and cfg['levels_khz'] != ','.join(map(str, DEFAULTS)):
            raise ValueError('unexpected EPYC 9175F frequencies')
        return PAIRS
    if model not in MILAN or cfg['method'] != 'latency_only_v1':
        raise ValueError('unexpected CPU profile')
    return tuple(permutations(milan_levels(cfg['levels_khz'], model), 2))


def milan_profile(root, policy_only=False, profile='epyc7373x'):
    count, ceiling = MILAN[profile]
    threads = milan_threads(root, profile, policy_only)
    packages = set()
    cores = set()
    common = None
    for i in range(count*threads):
        topo = root/f'cpu{i}/topology'
        packages.add(int((topo/'physical_package_id').read_text()))
        cores.add(int((topo/'core_id').read_text()))
        if policy_only and i != 2:
            continue
        p = root/f'cpufreq/policy{i}'
        if (p/'scaling_driver').read_text().strip() != 'acpi-cpufreq':
            raise ValueError(f'{p}: acpi-cpufreq required')
        if not policy_only and (p/'boost').read_text().strip() not in ('0','1'):
            raise ValueError(f'{p}: cannot verify per-policy Boost')
        table = {int(v) for v in (p/'scaling_available_frequencies').read_text().split()}
        common = table if common is None else common & table
    if len(packages)!=1 or min(packages)<0 or len(cores)!=count or min(cores)<0:
        raise ValueError(f'{profile} requires one socket and {count} distinct cores')
    if not policy_only and (root/'cpufreq/boost').read_text().strip() not in ('0','1'):
        raise ValueError('cannot verify global Boost')
    # Exclude boost pseudo-states. Never raise a policy limit to make a run pass.
    candidates = sorted(v for v in common if 1000000 <= v <= ceiling and v%1000==0)
    if policy_only:
        if len(candidates)<2 or candidates[0]>2000000 or candidates[-1]<2800000:
            raise ValueError(f'need low and high ACPI levels for CPU2: {sorted(common)}')
        endpoints = candidates[0], candidates[-1]
        preflight(root, endpoints, count=count, policy_only=True)
        return ','.join(map(str, endpoints))
    if len(candidates)<3:
        raise ValueError(f'need three common ACPI levels at or below {ceiling//1000} MHz: {sorted(common)}')
    low,high = candidates[0],candidates[-1]
    middle = min(candidates[1:-1],key=lambda v:abs(2*v-low-high))
    text = f'{low},{middle},{high}'
    preflight(root, milan_levels(text, profile), count=count, threads=threads)
    return text


def cpu_set(text):
    cpus = set()
    for part in text.replace(',', ' ').split():
        first, _, last = part.partition('-')
        cpus.update(range(int(first), int(last or first) + 1))
    return cpus


def private_domain(root, i, text, core=None):
    """CPU i may share its ACPI frequency domain only with offline CPUs.

    With nosmt, _PSD still lists the disabled SMT sibling (EPYC 7443P: "0 24").
    With SMT on, the domain may also hold the online sibling in core."""
    try:
        cpus = cpu_set(text)
        return i in cpus and all(c in (core or ()) or (root/f'cpu{c}/online').read_text().strip() == '0'
                                 for c in cpus - {i})
    except (OSError, ValueError):
        return False


def preflight(root, levels=DEFAULTS, count=16, policy_only=False, threads=1):
    """Check every affected policy before invoking the existing guardian.

    threads=2: CPUs 0..2*count-1 online, CPU i and i+count share one core and
    each keeps its own policy. The sibling of CPU2 receives the background
    request like every other non-target CPU."""
    if (root/'online').read_text().strip() != f'0-{count*threads-1}':
        raise ValueError(f'expected CPUs 0-{count*threads-1} online')
    for i in ((2,) if policy_only else range(count*threads)):
        base = root/f'cpu{i}'
        p = root/f'cpufreq/policy{i}'
        core = {i} if threads == 1 else {i % count, i % count + count}
        try:
            siblings = cpu_set((base/'topology/thread_siblings_list').read_text())
        except ValueError:
            siblings = None
        if ((base/'cpufreq').resolve() != p or siblings != core
                or any((p/key).read_text().strip() != str(i)
                       for key in ('affected_cpus', 'related_cpus'))
                or not private_domain(root, i, (p/'freqdomain_cpus').read_text(), core)
                or (p/'scaling_driver').read_text().strip() != 'acpi-cpufreq'
                or 'userspace' not in (p/'scaling_available_governors').read_text().split()):
            raise ValueError(f'unexpected CPU topology or driver at {p}')
        table = (p/'scaling_available_frequencies').read_text().split()
        low, high = (int((p/k).read_text()) for k in ('scaling_min_freq','scaling_max_freq'))
        for f in (levels if i==2 else levels[:1]):
            if str(f) not in table or not low <= f <= high:
                raise ValueError(f'{p}: {f} kHz outside available table or bounds')


def completed(status):
    return [line for line in status.read_text().splitlines() if line.startswith('state=')] == ['state=complete']


def verify_pilot(root, method='grid_sweep_v1'):
    s = settings(root)
    pairs = pairs_for(s)
    rows = read_rows(root/'difference-summary.csv')
    expected = {'grid_sweep_v1': 'grid-sweep-pilot', 'latency_only_v1': 'latency-only-pilot'}[method]
    if (s.get('method') != method or s.get('strategy') != expected
            or not completed(root/'comparison-status.txt')
            or len(rows) != len(pairs)
            or {(int(r['start_mhz'])*1000,int(r['target_mhz'])*1000) for r in rows} != set(pairs)
            or any(int(r['attempted']) != 10 or not 8 <= int(r['accepted']) <= 10 for r in rows)):
        raise ValueError('pilot requires at least 8/10 accepted trials for every direction')
    if method == 'latency_only_v1':
        for row in rows:
            start, target = (int(row[k])*1000 for k in ('start_mhz','target_mhz'))
            folder = root/name(start, target)/'batch-0'
            cfg = settings(folder)
            log = (folder/'helper.log').read_text().splitlines()
            if (pairs_for(cfg) != pairs or cfg.get('method') != method or cfg.get('strategy') != expected
                    or int(cfg['start_khz']) != start or int(cfg['target_khz']) != target
                    or not completed(folder/'measurement-status.txt')
                    or 'BOOST_RESTORATION errors=0' not in log
                    or 'HELPER_RESTORATION errors=0 child_status=0' not in log
                    or (root/'before/cpufreq.txt').read_bytes() != (folder/'after/cpufreq.txt').read_bytes()
                    or int(row['accepted']) != sum(int(r['accepted']) for r in latency_rows(folder, 10))):
                raise ValueError(f'inconsistent latency pilot: {folder}')


def plan(mode, *, legacy=False, pairs=PAIRS):
    # Legacy latency runs used one batch of 100 per direction. Historical
    # 1,000-trial grid sweeps instead used ten batches of 100.
    sizes = {'grid-sweep-pilot': 10, 'grid-sweep': 100,
             'trace-20ms-pilot': 2, 'trace-20ms': 10,
             'latency-only-pilot': 10, 'latency-only': 100 if legacy else 1000}
    if mode not in sizes:
        raise ValueError('unexpected sweep mode')
    n = sizes[mode]
    order = list(pairs)
    rng = random.Random(9175)
    batches = 10 if legacy and mode == 'grid-sweep' else 1
    for batch in range(batches):
        rng.shuffle(order)
        for start, target in order:
            yield batch, start, target, n


def name(start, target):
    return f'{start//1000}-to-{target//1000}'


def read_rows(file):
    with file.open() as stream:
        return list(csv.DictReader(stream))


def tick_bands(refs, fit, means):
    """Model bands for block means at both endpoints, checked against the fixed controls.

    Valid control blocks without a trimmed mean (too many interruptions) count as outside."""
    bands = {}
    for freq in sorted(refs):
        band = grid['model_band'](fit, freq)
        inside = sum(grid['in_band'](m, band) for m in means[freq])
        total = refs[freq]['valid_blocks']
        if inside*5 < 4*total:
            raise ValueError(f'{freq}: fixed block means outside the model band')
        band.update(fixed_inside_blocks=inside, fixed_valid_blocks=total)
        bands[freq] = band
    low, high = (bands[f] for f in sorted(bands))
    if low['low_ticks'] <= high['high_ticks']:
        raise ValueError('overlapping model bands')
    return bands


def latency_rows(folder, n):
    rows = read_rows(folder/'latency.csv')
    if len(rows) != n or list(rows[0]) != ['trial','accepted','arrival_us','reason','baseline_hits','validation_hits']:
        raise ValueError(f'{folder}: incomplete latency batch')
    for i, row in enumerate(rows):
        reason = row['reason']
        base, checks = int(row['baseline_hits']), int(row['validation_hits'])
        if (None in row or int(row['trial']) != i or row['accepted'] != str(int(reason == 'ok'))
                or reason not in ('ok', 'baseline', 'timeout', 'validation')
                or not 0 <= base <= 5 or not 0 <= checks <= 5 or (base < 4) != (reason == 'baseline')
                or (reason == 'ok' and (checks < 4 or not 0 < float(row['arrival_us']) < DURATION))
                or (reason != 'ok' and row['arrival_us'] != '')):
            raise ValueError(f'{folder}: invalid latency trial {i}')
    return rows


def analyze_batch(folder):
    s = settings(folder)
    start, target, batch, n = (int(s[k]) for k in ('start_khz', 'target_khz', 'batch', 'trials'))
    legacy = batch > 0 or (s['strategy'] == 'latency-only' and n == 100)
    if (batch, start, target, n) not in plan(s['strategy'], legacy=legacy, pairs=pairs_for(s)):
        raise ValueError('unexpected condition')
    if s.get('method') == 'latency_only_v1':
        if batch or s['strategy'] not in ('latency-only-pilot', 'latency-only'):
            raise ValueError('invalid latency-only settings')
        return sum(int(r['accepted']) for r in latency_rows(folder, n))
    means = {}
    refs = grid['calibrate'](folder/'grid-control.csv', sorted((start, target)), strict=True,
                             means=means, trimmed=True)
    fit = grid['fit_ticks'](refs)
    bands = tick_bands(refs, fit, means)
    write_csv(folder/'grid-reference.csv', list(refs.values()))
    write_csv(folder/'tick-model.csv', [fit])
    write_csv(folder/'tick-band.csv', list(bands.values()))
    blocks = plot['iter_trace'](folder, n, DURATION, 2048)
    trials = []
    with (folder/'trial-bins.csv').open('w', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['trial', 'begin_us', *METRICS])
        for i, group in groupby(blocks, key=lambda r: r['trial']):
            run = list(group)
            q = math.gcd(*(r['ticks_gcd'] for r in run))
            if q != grid['EXPECTED_Q']:
                raise ValueError(f'{folder}: trial {i} observed gcd {q}')
            trial = grid['evaluate'](run, refs, start, target, DURATION, bands)
            trial.update(batch=batch, trial=batch*n+i, gcd_ticks=q, raw_samples=100*len(run),
                         write_us=run[0]['write_us'], max_gap_us=max(r['gap_us'] for r in run[5:]),
                         valid_blocks=sum(r['valid'] for r in run[5:]))
            trials.append(trial)
            bins = [[] for _ in range(DURATION//BIN)]
            for row in run[5:]:
                if row['valid']:
                    # Same interruption-free mean as the calibration and the model bands.
                    row['estimated_mhz'] = (grid['estimate_mhz'](row['trimmed_mean_ticks'], fit)
                                            if row['outlier_samples'] <= grid['MAX_OUTLIERS'] else '')
                    bins[int((row['begin_us']+row['end_us'])//(2*BIN))].append(row)
            for j, rows in enumerate(bins):
                values = [[r[key] for r in rows if r[key] != ''] for key in METRICS]
                writer.writerow([trial['trial'], j*BIN, *(median(v) if v else '' for v in values)])
    result = grid['save_summary'](folder, trials, 'grid')
    print(folder, result)
    return result['accepted']


def load_bins(folder, n, batch, np):
    data = np.genfromtxt(folder/'trial-bins.csv', delimiter=',', skip_header=1)
    size = DURATION//BIN
    if (data.shape != (n*size, len(METRICS)+2) or
            not np.array_equal(data[:, 0], np.repeat(np.arange(n)+batch*n, size)) or
            not np.array_equal(data[:, 1], np.tile(np.arange(size)*BIN, n)) or
            np.isinf(data[:, 2:]).any()):
        raise ValueError(f'incomplete or invalid time series in {folder}')
    return data[:, 2:].reshape(n, size, len(METRICS))


def draw_series(dest, title, data, plt, np):
    from matplotlib.ticker import AutoMinorLocator, MultipleLocator
    x = (np.arange(DURATION//BIN)+.5)*BIN/1000
    points = [dict(begin_us=i*BIN, end_us=(i+1)*BIN) for i in range(len(x))]
    for k, (key, (stem, label)) in enumerate(METRICS.items()):
        values = data[:, :, k]
        counts = np.isfinite(values).sum(axis=0)
        good = counts >= len(data)/2
        bands = np.full((3, len(x)), np.nan)
        if good.any():
            bands[:, good] = np.nanpercentile(values[:, good], [10, 50, 90], axis=0)
        for i, point in enumerate(points):
            point[key+'_n'] = counts[i]
            for p, value in zip(('p10', 'median', 'p90'), bands[:, i]):
                point[key+'_'+p] = value if good[i] else ''
        fig, ax = plt.subplots(figsize=(12, 5), layout='constrained')
        ax.fill_between(x, bands[0], bands[2], color='#c6e2ec', label='10th–90th percentile')
        ax.plot(x, values[0], lw=.9, color=plot['ORANGE'], label='Trial 0', alpha=.8)
        ax.plot(x, bands[1], lw=2, color=plot['BLUE'], label='Median across trials')
        ax.set(xlim=(0, DURATION/1000), xlabel='Time from request write completion (ms)',
               ylabel=label.split('   ·')[0])
        ax.set_title(f'{title}    |    {label}    ·    n = {len(data):,}')
        ax.xaxis.set_major_locator(MultipleLocator(2))
        if key in ('estimated_mhz', 'cycles_per_thread_us') and np.ptp(ax.get_ylim()) < 5000:
            step = 200 if np.ptp(ax.get_ylim()) < 2100 else 400
            ax.yaxis.set_major_locator(MultipleLocator(step))
            ax.yaxis.set_minor_locator(AutoMinorLocator(step//100))
        ax.legend(loc='upper center', bbox_to_anchor=(.5, -.15), ncols=3)
        plot['save_figure'](fig, dest, 'trace-'+stem, plt)
    write_csv(dest/'trace-100us.csv', points)


def condition(dest, start, target, trials, plt, np, *, latency=False, hist=None):
    dest.mkdir(exist_ok=True)
    title = f'{start//1000} → {target//1000} MHz'
    if not latency:
        write_csv(dest/'grid-trials.csv', trials)
    kept = [t for t in trials if int(t['accepted'])]
    times = np.array([float(t['arrival_us']) for t in kept])
    diff = abs(target-start)//1000
    summary = dict(start_mhz=start//1000, target_mhz=target//1000,
                   direction='up' if target > start else 'down', difference_mhz=diff,
                   steps=(diff//100 if diff%100==0 else diff/100), attempted=len(trials), accepted=len(kept))
    for key, p in [('min', 0), ('p05', 5), ('median', 50), ('p95', 95), ('p99', 99), ('max', 100)]:
        summary[key+'_us'] = np.percentile(times, p) if kept else ''
    reasons = (('baseline', 'timeout', 'validation') if latency
               else ('baseline', 'no_confirmation', 'validation', 'tail'))
    for reason in reasons:
        summary[reason+'_failures'] = sum(reason in t['reason'].split('|') for t in trials)
    fig, ax = plt.subplots(figsize=(11, 5), layout='constrained')
    ax.set_title(f'{title}    |    {len(kept):,} / {len(trials):,} accepted')
    if kept:
        ax.scatter([int(t['trial']) for t in kept], times/1000, s=10, color=plot['BLUE'])
        ax.set(xlabel='Trial index', ylabel='Arrival latency (ms)', xlim=(-.5, len(trials)-.5))
    else:
        plot['message'](ax, 'No accepted trials')
    plot['save_figure'](fig, dest, 'grid-latency', plt)
    fig, ax = plt.subplots(figsize=(11, 5), layout='constrained')
    if kept:
        if hist is None:
            width = 25*max(1, math.ceil(np.ptp(times)/2500))
            edges = np.arange(times.min()//width, times.max()//width+2)*width
        else:
            width, edges, peak = hist
            ax.set(xlim=(edges[0]/1000,edges[-1]/1000), ylim=(0,peak*1.1))
        ax.hist(times/1000, bins=edges/1000, color=plot['BLUE'], rwidth=.92)
        ax.set(xlabel='Arrival latency (ms)', ylabel='Accepted trials')
        ax.set_title(f'{title}    |    {width} µs bins    ·    median {np.median(times)/1000:.3f} ms'
                     + (f'    |    {len(kept)} / {len(trials)} accepted' if hist is not None else ''))
    else:
        plot['message'](ax, 'No accepted trials')
    plot['save_figure'](fig, dest, 'grid-histogram', plt)
    return summary


def relationship(root, summaries, plt, np):
    fig, ax = plt.subplots(figsize=(11, 5.5), layout='constrained')
    models = []
    for direction, color, marker in [('up', plot['BLUE'], 'o'), ('down', plot['ORANGE'], '^')]:
        rows = sorted((r for r in summaries if r['direction']==direction and r['accepted']),
                      key=lambda r:r['steps'])
        if not rows:
            continue
        x = np.array([r['steps'] for r in rows])
        lo, y, hi = (np.array([r[k] for r in rows])/1000 for k in ('p05_us','median_us','p95_us'))
        ax.errorbar(x*100, y, yerr=[y-lo, hi-y], fmt=marker, color=color, capsize=4,
                    markersize=7, label=direction.capitalize()+'   ·   median and P5–P95')
        if len(rows)==3:
            slope, intercept = np.polyfit(x, y, 1)
            models.append(dict(direction=direction, ms_per_100mhz=slope, intercept_ms=intercept,
                               max_abs_residual_ms=max(abs(y-(slope*x+intercept)))))
            ax.plot(x*100, slope*x+intercept, '--', color=color, lw=1.2,
                    label=f'{direction.capitalize()} fit   ·   {slope:.3f} ms / 100 MHz')
    diffs = [r['difference_mhz'] for r in summaries]
    xmin, xmax = min(diffs)//100*100-100, math.ceil(max(diffs)/100)*100+100
    ax.set(xlabel='Absolute requested frequency difference (MHz)', ylabel='Arrival latency (ms)',
           xticks=range(xmin, xmax+1, 100), xlim=(xmin, xmax))
    ax.set_title('Frequency difference and arrival latency    |    3 pairs per direction')
    if ax.lines:
        ax.legend(ncols=2)
    else:
        plot['message'](ax, 'No accepted trials')
    plot['save_figure'](fig, root, 'difference-latency', plt)
    with (root/'difference-fit.csv').open('w', newline='') as stream:
        w = csv.DictWriter(stream, fieldnames=['direction','ms_per_100mhz','intercept_ms','max_abs_residual_ms'])
        w.writeheader()
        w.writerows(models)


def report(root):
    plt, np = plot['plot_modules']()
    info = settings(root)
    mode = info['strategy']
    latency = info['method'] == 'latency_only_v1'
    if latency != (mode in ('latency-only', 'latency-only-pilot')):
        raise ValueError('measurement method and strategy disagree')
    total = int(info['trials_per_condition'])
    legacy = (mode == 'grid-sweep' and total == 1000) or (mode == 'latency-only' and total == 100)
    pairs = pairs_for(info)
    tasks = list(plan(mode, legacy=legacy, pairs=pairs))
    if sum(n for _, _, _, n in tasks) != len(pairs) * total:
        raise ValueError('unexpected trials per condition')
    # Use the same bins and axis limits for all six directions of a latency run.
    hist = None
    if latency:
        groups = [[float(t['arrival_us']) for t in latency_rows(root/name(a,b)/'batch-0',total)
                   if int(t['accepted'])] for a,b in pairs]
        values = [t for group in groups for t in group]
        if values:
            width = 25*max(1, math.ceil(np.ptp(values)/2500))
            edges = np.arange(min(values)//width, max(values)//width+2)*width
            hist = width, edges, max(np.histogram(group, bins=edges)[0].max() for group in groups)
    summaries = []
    for start, target in pairs:
        dest = root/name(start, target)
        trials, batches = [], []
        for batch, a, b, n in tasks:
            if (a, b) != (start, target):
                continue
            path = dest/f'batch-{batch}'
            s = settings(path)
            if (s['strategy'] != mode or not completed(path/'measurement-status.txt')
                    or tuple(int(s[k]) for k in ('batch','start_khz','target_khz','trials')) != (batch,a,b,n)):
                raise ValueError(f'incomplete condition {path}')
            if latency:
                if pairs_for(s) != pairs or s['method'] != info['method'] or batch:
                    raise ValueError('unexpected latency batch')
                trials.extend(latency_rows(path, n))
                continue
            if not (path/'tick-band.csv').is_file():
                # Batches analyzed with the earlier +/-q median band must not be mixed in.
                raise ValueError(f'{path}: analyzed without model bands; rerun grid_sweep.py batch')
            rows = read_rows(path/'grid-trials.csv')
            if ([int(r['trial']) for r in rows] != list(range(batch*n, (batch+1)*n))
                    or any(r['accepted'] not in ('0','1') or (r['accepted']=='1'
                           and not 0 < float(r['arrival_us']) < DURATION) for r in rows)):
                raise ValueError(f'invalid trials {path}')
            trials.extend(rows)
            batches.append(load_bins(path, n, batch, np))
        summaries.append(condition(dest, start, target, trials, plt, np, latency=latency, hist=hist))
        if not latency:
            draw_series(dest, f'{start//1000} → {target//1000} MHz', np.concatenate(batches), plt, np)
    write_csv(root/'difference-summary.csv', summaries)
    relationship(root, summaries, plt, np)


if __name__ == '__main__':
    action, arg, *options = sys.argv[1:]
    model = action.split('-')[0]
    if model in MILAN and action in (model, model+'-trace') and not options:
        print(milan_profile(Path(arg), policy_only=action.endswith('-trace'), profile=model))
        sys.exit(0)
    if options and (action not in ('pilot','plan') or len(options) != 1):
        sys.exit('Unexpected options')
    if action == 'preflight':
        preflight(Path(arg))
    elif action == 'epyc9175f' and not options:
        preflight(Path(arg))
        print(','.join(map(str, DEFAULTS)))
    elif action == 'epyc9175f-trace':
        preflight(Path(arg), DEFAULTS[:2])
    elif action == 'pilot':
        verify_pilot(Path(arg), *options)
    elif action == 'plan':
        if arg in ('trace-20ms','trace-20ms-pilot'):
            if not options:
                sys.exit('Matched trace requires three frequencies')
        elif options and arg not in ('latency-only','latency-only-pilot'):
            sys.exit('Unexpected custom levels')
        pairs = tuple(permutations(milan_levels(options[0]),2)) if options else PAIRS
        for row in plan(arg, pairs=pairs):
            print(*row)
    elif action == 'batch':
        sys.exit(0 if analyze_batch(Path(arg)) else 2)
    else:
        sys.exit('Expected plan MODE or batch DIRECTORY')

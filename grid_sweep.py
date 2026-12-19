#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded EPYC sweep. Analysis only, no privileged operations."""
import csv
from itertools import groupby, permutations
import hashlib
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
GENERIC = 'amd-acpi'
LATENCY = ('latency_only_v1', 'latency_only_v2')
BIN = 100
METRICS = {'estimated_mhz': ('frequency', 'Estimated frequency (MHz)   ·   ΔTSC = a + b/f'),
           'execution_ns': ('execution', 'Time per 1024 ADD (ns)   ·   ΔTSC / 4.2'),
           'cycles_per_thread_us': ('cycles', 'Core cycles / thread µs'),
           'median_ticks': ('ticks', 'Median ΔTSC (ticks)')}


# Cores and highest non-boost request (kHz) for the two six-direction experiments.
ACPI_PROFILES = {'epyc9175f': (16, 4200000), 'epyc7373x': (16, 3050000),
                 'epyc7443p': (24, 2850000), 'epyc9124': (16, 3000000)}
# Profiles whose latency and 20 ms runs also accept SMT on (two threads per core,
# sibling of CPU i is i+cores, one acpi-cpufreq policy per logical CPU).
SMT_PROFILES = ('epyc7443p',)


def acpi_threads(root, profile):
    """Return 1 (SMT off or nosmt) or 2 (SMT on) from the online CPU list."""
    count = ACPI_PROFILES[profile][0]
    online = (root/'online').read_text().strip()
    if online == f'0-{count-1}':
        return 1
    if online == f'0-{2*count-1}' and profile in SMT_PROFILES:
        return 2
    raise ValueError(f'{profile} requires CPUs 0-{count-1} online'
                     + (f' (or 0-{2*count-1} with SMT on)' if profile in SMT_PROFILES else ''))


def acpi_levels(text, profile='epyc7373x'):
    levels = tuple(map(int, text.split(',')))
    if profile == GENERIC:
        if (len(levels) not in (2, 3) or any(v%1000 or not 800000 <= v < 10000000 for v in levels)
                or any(b-a < 200000 for a,b in zip(levels,levels[1:]))):
            raise ValueError(f'unsupported AMD frequency plan: {text}')
        return levels
    if (len(levels) != 3 or any(v%1000 for v in levels)
            or not 1000000 <= levels[0] <= 2000000
            or not 2800000 <= levels[2] <= ACPI_PROFILES[profile][1]
            or min(levels[1]-levels[0], levels[2]-levels[1]) < 200000):
        raise ValueError(f'unsupported {profile} frequency plan: {text}')
    return levels


def pairs_for(cfg):
    model = cfg.get('cpu_profile', 'epyc9175f')
    # Historical sweeps and early latency results had no saved profile.
    if model == 'epyc9175f' and ('cpu_profile' not in cfg or cfg.get('method') not in LATENCY):
        if 'levels_khz' in cfg and cfg['levels_khz'] != ','.join(map(str, DEFAULTS)):
            raise ValueError('unexpected EPYC 9175F frequencies')
        return PAIRS
    if model not in (*ACPI_PROFILES, GENERIC) or cfg['method'] not in LATENCY:
        raise ValueError('unexpected CPU profile')
    return tuple(permutations(acpi_levels(cfg['levels_khz'], model), 2))


def acpi_profile(root, profile='epyc7373x'):
    count, ceiling = ACPI_PROFILES[profile]
    threads = acpi_threads(root, profile)
    packages = set()
    cores = set()
    common = None
    for i in range(count*threads):
        topo = root/f'cpu{i}/topology'
        packages.add(int((topo/'physical_package_id').read_text()))
        cores.add(int((topo/'core_id').read_text()))
        p = root/f'cpufreq/policy{i}'
        if (p/'scaling_driver').read_text().strip() != 'acpi-cpufreq':
            raise ValueError(f'{p}: acpi-cpufreq required')
        if (p/'boost').read_text().strip() not in ('0','1'):
            raise ValueError(f'{p}: cannot verify per-policy Boost')
        table = {int(v) for v in (p/'scaling_available_frequencies').read_text().split()}
        common = table if common is None else common & table
    if len(packages)!=1 or min(packages)<0 or len(cores)!=count or min(cores)<0:
        raise ValueError(f'{profile} requires one socket and {count} distinct cores')
    if (root/'cpufreq/boost').read_text().strip() not in ('0','1'):
        raise ValueError('cannot verify global Boost')
    # Exclude boost pseudo-states. Never raise a policy limit to make a run pass.
    candidates = sorted(v for v in common if 1000000 <= v <= ceiling and v%1000==0)
    if len(candidates)<3:
        raise ValueError(f'need three common ACPI levels at or below {ceiling//1000} MHz: {sorted(common)}')
    low,high = candidates[0],candidates[-1]
    middle = min(candidates[1:-1],key=lambda v:abs(2*v-low-high))
    text = f'{low},{middle},{high}'
    preflight(root, acpi_levels(text, profile), count=count, threads=threads)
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


def generic_profile(root):
    """Derive the common requests and actual sibling sets. No CPU-name lookup."""
    online = (root/'online').read_text().strip()
    if not online.startswith('0-') or not online[2:].isdigit() or not 2 <= int(online[2:]) < 4096:
        raise ValueError('expected a contiguous online range starting at 0 and including CPU2')
    count = int(online[2:])+1
    if {p.name for p in (root/'cpufreq').glob('policy*')} != {f'policy{i}' for i in range(count)}:
        raise ValueError('one policy per online logical CPU required')
    if (root/'cpufreq/boost').read_text().strip() not in ('0','1'):
        raise ValueError('cannot verify global Boost')
    cores, topology, common = {}, [], None
    for i in range(count):
        topo = root/f'cpu{i}/topology'
        package, core = (int((topo/key).read_text()) for key in ('physical_package_id','core_id'))
        group = cpu_set((topo/'thread_siblings_list').read_text())
        if min(package,core)<0 or i not in group or len(group)>2 or max(group)>=count:
            raise ValueError(f'invalid topology at CPU{i}')
        cores[i] = group
        topology.append((package,core,sorted(group)))
        p = root/f'cpufreq/policy{i}'
        if (p/'scaling_driver').read_text().strip() != 'acpi-cpufreq':
            raise ValueError(f'{p}: acpi-cpufreq required')
        if (p/'boost').read_text().strip() not in ('0','1'):
            raise ValueError(f'{p}: cannot verify per-policy Boost')
        low, high = (int((p/k).read_text()) for k in ('scaling_min_freq','scaling_max_freq'))
        if (p/'base_frequency').exists():
            high = min(high, int((p/'base_frequency').read_text()))
        table = set(map(int,(p/'scaling_available_frequencies').read_text().split()))
        # Drop the +1 MHz pseudo-state even if the boost list is absent.
        if table and max(table)-1000 in table:
            table.remove(max(table))
        if (p/'scaling_boost_frequencies').exists():
            table.difference_update(map(int,(p/'scaling_boost_frequencies').read_text().split()))
        allowed = {v for v in table if low<=v<=high and 800000<=v<10000000 and v%1000==0}
        common = allowed if common is None else common & allowed
    if any(topology[i]!=topology[j] for i in cores for j in cores[i]):
        raise ValueError('inconsistent SMT siblings')
    if len(common)<2 or max(common)-min(common)<200000:
        raise ValueError(f'need two common ACPI levels at least 200 MHz apart: {sorted(common)}')
    low,high = min(common),max(common)
    inner = sorted(v for v in common if low+200000<=v<=high-200000)
    levels = [low,high]
    if inner:
        levels.insert(1,min(inner,key=lambda v:abs(2*v-low-high)))
    preflight(root, levels, count, groups=cores)
    digest = hashlib.sha256(repr(topology).encode()).hexdigest()
    return (','.join(map(str,levels)), count, max(map(len,cores.values())),
            next(iter(cores[2]-{2}),-1), len({t[0] for t in topology}), digest)


def preflight(root, levels=DEFAULTS, count=16, threads=1, groups=None):
    """Check every affected policy before invoking the existing guardian.

    threads=2: CPUs 0..2*count-1 online, CPU i and i+count share one core and
    each keeps its own policy. The sibling of CPU2 receives the background
    request like every other non-target CPU."""
    if (root/'online').read_text().strip() != f'0-{count*threads-1}':
        raise ValueError(f'expected CPUs 0-{count*threads-1} online')
    for i in range(count*threads):
        base = root/f'cpu{i}'
        p = root/f'cpufreq/policy{i}'
        core = groups[i] if groups else ({i} if threads == 1 else {i % count, i % count + count})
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
    expected = {'grid_sweep_v1': 'grid-sweep-pilot', **{k:'latency-only-pilot' for k in LATENCY}}[method]
    if (s.get('method') != method or s.get('strategy') != expected
            or not completed(root/'comparison-status.txt')
            or len(rows) != len(pairs)
            or {(int(r['start_mhz'])*1000,int(r['target_mhz'])*1000) for r in rows} != set(pairs)
            or any(int(r['attempted']) != 10 or not 8 <= int(r['accepted']) <= 10 for r in rows)):
        raise ValueError('pilot requires at least 8/10 accepted trials for every direction')
    if method in LATENCY:
        for row in rows:
            start, target = (int(row[k])*1000 for k in ('start_mhz','target_mhz'))
            folder = root/name(start, target)/'batch-0'
            cfg = settings(folder)
            log = (folder/'helper.log').read_text().splitlines()
            if method=='latency_only_v2':
                keys = ('fixed_wait_us','window_samples','confirmation_windows','validation_windows',
                        'required_hits','zero','timeout_us','return_timeout_us')
                generic = s['cpu_profile']==GENERIC
                fd = '4' if generic else 'none'
                if (any(cfg.get(k)!=s.get(k) for k in keys)
                        or not any(t.startswith('MEASUREMENT ') and t.endswith(' fd_cycles='+fd) for t in log)
                        or (generic and sum(t.startswith('LATENCY_PMU ') for t in log)!=2)
                        or f'LATENCY_COMPLETE trials=10 start_khz={start} target_khz={target}' not in log):
                    raise ValueError(f'incompatible moving-window pilot: {folder}')
            if (cfg.get('cpu_profile') != s.get('cpu_profile') or pairs_for(cfg) != pairs
                    or cfg.get('method') != method or cfg.get('strategy') != expected
                    or cfg.get('trials') != '10' or cfg.get('batch') != '0'
                    or int(cfg['start_khz']) != start or int(cfg['target_khz']) != target
                    or not completed(folder/'measurement-status.txt')
                    or 'BOOST_RESTORATION errors=0' not in log
                    or 'HELPER_RESTORATION errors=0 child_status=0' not in log
                    or (root/'before/cpufreq.txt').read_bytes() != (folder/'after/cpufreq.txt').read_bytes()
                    or int(row['accepted']) != sum(int(r['accepted']) for r in latency_rows(folder, 10))):
                raise ValueError(f'inconsistent latency pilot: {folder}')


LATENCY_TRIALS = 10000


def plan(mode, *, legacy=False, pairs=PAIRS, recorded_trials=None):
    # Preserve single-batch 100- and 1,000-trial latency archives.
    # Only offline readers supply a recorded size. New plans always use 10,000.
    latency_n = 100 if legacy else LATENCY_TRIALS
    if mode == 'latency-only' and recorded_trials in (100, 1000, LATENCY_TRIALS):
        latency_n = recorded_trials
    sizes = {'grid-sweep-pilot': 10, 'grid-sweep': 100,
             'trace-20ms-pilot': 2, 'trace-20ms': 10,
             'latency-only-pilot': 10, 'latency-only': latency_n}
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


def moving_rows(rows, folder, n, cfg):
    fields = ('trial accepted arrival_us reason baseline_hits validation_hits jitter_us '
              'return_candidate_us return_confirmed_us return_end_us return_hits '
              'candidate_us confirmed_us end_us').split()
    limit = DURATION
    if cfg['cpu_profile'] == GENERIC:
        levels = acpi_levels(cfg['levels_khz'], GENERIC)
        limit = 1000*min(80,max(40,10+(levels[-1]-levels[0]+99999)//100000))
    if (len(rows)!=n or list(rows[0])!=fields or cfg.get('timeout_us')!=str(limit)
            or cfg.get('window_samples')!='20' or cfg.get('fixed_wait_us')!='5000'
            or cfg.get('confirmation_windows')!='5' or cfg.get('validation_windows')!='5'
            or cfg.get('required_hits')!='4' or cfg.get('return_timeout_us')!=str(limit)
            or cfg.get('zero')!='write_done'):
        raise ValueError(f'{folder}: invalid moving-window batch')
    for i,r in enumerate(rows):
        reason = r['reason']
        ok = reason=='ok'
        returning = reason in ('return_validation','return_timeout')
        sent = not returning and reason!='baseline'
        base,checks,back = (int(r[k]) for k in ('baseline_hits','validation_hits','return_hits'))
        if (None in r or int(r['trial'])!=i or r['accepted']!=str(int(ok))
                or reason not in ('ok','baseline','timeout','validation','return_timeout','return_validation')
                or not 0<=int(r['jitter_us'])<1000 or not all(0<=k<=5 for k in (base,checks,back))
                or (returning and base) or (sent and (base<4 or back<4))
                or (reason=='baseline' and back<4) or (ok and checks<4)
                or r['arrival_us']!=(r['candidate_us'] if ok else '')):
            raise ValueError(f'{folder}: inconsistent trial {i}')
        for prefix,issued,passed,hits in [('return_',True,not returning,back),('',sent,ok,checks)]:
            a,c,e = (float(r[prefix+k+'_us']) for k in ('candidate','confirmed','end'))
            if not issued:
                valid = a==c==e==hits==0
            elif reason==prefix+'timeout':
                valid = a==c==hits==0 and math.isfinite(e) and e>=limit
            else:
                valid = 0<a<c<limit and c<e and math.isfinite(e) and (not passed or e<=limit)
            if not valid:
                raise ValueError(f'{folder}: invalid {prefix}timing at trial {i}')
    return rows


def latency_rows(folder, n):
    rows = read_rows(folder/'latency.csv')
    cfg = settings(folder)
    if cfg.get('method') == 'latency_only_v2':
        return moving_rows(rows, folder, n, cfg)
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
    legacy = batch > 0
    if (batch, start, target, n) not in plan(s['strategy'], legacy=legacy, pairs=pairs_for(s), recorded_trials=n):
        raise ValueError('unexpected condition')
    if s.get('method') in LATENCY:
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
    if latency and 'return_hits' in trials[0]:
        reasons += ('return_timeout','return_validation')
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
    ax.set_title(f'Frequency difference and arrival latency    |    {len(summaries)//2} frequency pair(s)')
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
    latency = info['method'] in LATENCY
    if latency != (mode in ('latency-only', 'latency-only-pilot')):
        raise ValueError('measurement method and strategy disagree')
    total = int(info['trials_per_condition'])
    legacy = mode == 'grid-sweep' and total == 1000
    pairs = pairs_for(info)
    tasks = list(plan(mode, legacy=legacy, pairs=pairs, recorded_trials=total))
    if sum(n for _, _, _, n in tasks) != len(pairs) * total:
        raise ValueError('unexpected trials per condition')
    # Use the same bins and axis limits for all directions of a latency run.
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
                if (s.get('cpu_profile') != info.get('cpu_profile') or pairs_for(s) != pairs
                        or s['method'] != info['method'] or batch):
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
    if action == GENERIC and not options:
        print(*generic_profile(Path(arg)))
        sys.exit(0)
    if action in ACPI_PROFILES and not options:
        print(acpi_profile(Path(arg), profile=action))
        sys.exit(0)
    if options and not ((action == 'pilot' and len(options) == 1) or
                        (action == 'plan' and (len(options) == 1 or
                         (len(options) == 2 and options[1] in (*ACPI_PROFILES,GENERIC))))):
        sys.exit('Unexpected options')
    if action == 'preflight':
        preflight(Path(arg))
    elif action == 'pilot':
        verify_pilot(Path(arg), *options)
    elif action == 'plan':
        if options and arg not in ('latency-only','latency-only-pilot','trace-20ms','trace-20ms-pilot'):
            sys.exit('Unexpected custom levels')
        pairs = tuple(permutations(acpi_levels(*options),2)) if options else PAIRS
        for row in plan(arg, pairs=pairs):
            print(*row)
    elif action == 'batch':
        sys.exit(0 if analyze_batch(Path(arg)) else 2)
    else:
        sys.exit('Expected plan MODE or batch DIRECTORY')

#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Post-process independent fixed controls and complete request windows. No CPU writes."""
import csv
import math
from pathlib import Path
import runpy
from statistics import median
import sys

plot = runpy.run_path(str(Path(__file__).with_name('plot_results.py')))
FREQ = (1500000, 2800000)
STEP_MHZ = 100
MAX_GAP_US = 100
MAX_OUTLIERS = 10  # Model bands accept a block mean only with at most 10% interruption samples.


# The timebase hypothesis and the frequency step hypothesis are independent.
NOMINAL_TSC_MHZ = 4200
TIMEBASE_MHZ = 100
EXPECTED_Q = NOMINAL_TSC_MHZ // TIMEBASE_MHZ


def calibrate(path, frequencies=FREQ, strict=False, means=None, trimmed=False):
    """Estimate one common quantum from raw integers, never rounded block medians.

    When given a dict, means receives the block means of the valid control blocks.
    With trimmed, block means exclude interruption samples as in model bands,
    and blocks with more than MAX_OUTLIERS such samples give no mean."""
    controls = {}
    with path.open() as stream:
        rows = csv.reader(stream)
        header = ['khz', 'block', 'wall_ns', 'thread_ns', 'cycles'] + [f'ticks_{j}' for j in range(100)]
        if next(rows, None) != header:
            raise ValueError('invalid control header')
        for freq in frequencies:
            observed = set()
            block_means = []
            q = 0
            valid = []
            for i in range(100):
                k, block, wall, cpu, cycles, *ticks = map(int, next(rows, []))
                if ((k, block) != (freq, i) or len(ticks) != 100 or min(ticks) <= 0
                        or wall <= 0 or min(cpu, cycles) < 0):
                    raise ValueError('malformed fixed block')
                observed.update(ticks)
                q = math.gcd(q, *ticks)
                if .90 <= cpu/wall <= 1.05 and wall <= 200000 and cycles:
                    valid.append((median(ticks), cycles*1000/cpu))
                    if not trimmed:
                        block_means.append(sum(ticks)/len(ticks))
                    elif (value := plot['trimmed_mean'](ticks))[1] <= MAX_OUTLIERS:
                        block_means.append(value[0])
            ordered = sorted(observed)
            gap = min((y-x for x,y in zip(ordered, ordered[1:])), default=0)
            if strict and (q != EXPECTED_Q or gap != EXPECTED_Q):
                raise ValueError(f'{freq}: expected {EXPECTED_Q} ticks, gcd={q}, minimum spacing={gap}')
            if means is not None:
                means[freq] = block_means
            controls[freq] = reference(freq, valid, q, 90)
            controls[freq].update(expected_q=EXPECTED_Q, gcd_ticks=q, min_spacing_ticks=gap,
                                  mean_center_ticks=median(block_means))
        if next(rows, None) is not None:
            raise ValueError('extra control rows')
    return check_pair(controls)


def reference(freq, valid, q, minimum):
    if len(valid) < minimum:
        raise ValueError(f'{freq}: insufficient valid control blocks')
    center, rate = (median(column) for column in zip(*valid))
    if not .95 <= rate/(freq/1000) <= 1.05:
        raise ValueError(f'{freq}: unexpected control cycles per thread us')
    if sum(abs(t-center) <= q for t, _ in valid)*5 < 4*len(valid):
        raise ValueError(f'{freq}: unstable fixed control ticks')
    return dict(khz=freq, valid_blocks=len(valid), quantum_ticks=q,
                center_ticks=center, low_ticks=center-q, high_ticks=center+q,
                cycles_per_thread_us=rate)


def check_pair(controls):
    lo, hi = (controls[f] for f in sorted(controls))
    if lo['quantum_ticks'] != hi['quantum_ticks'] or lo['quantum_ticks'] <= 1:
        raise ValueError('fixed controls do not establish a common discrete TSC quantum')
    if lo['low_ticks'] <= hi['high_ticks']:
        raise ValueError('overlapping endpoint bands')
    for ref in controls.values():
        if ref['low_ticks'] <= 0:
            raise ValueError('invalid reference')
    return controls


def in_band(ticks, ref):
    return ref['low_ticks'] <= ticks <= ref['high_ticks']


def fit_ticks(refs):
    """Two independent stationary endpoints. MHz in, ticks out."""
    low, high = sorted(refs)
    x, y = (refs[k]['mean_center_ticks'] for k in (low, high))
    b = (x-y)/(1000/low-1000/high)
    if b <= 0:
        raise ValueError('expected decreasing ADD duration with increasing MHz')
    return dict(a_ticks=x-b*1000/low, b_tick_mhz=b)


def model_band(fit, khz, step_mhz=STEP_MHZ):
    """Band of block-mean ticks bounded by the midpoints to both adjacent steps.

    D(f) = a + b/f is convex, so the half-width w toward the slower step (more
    ticks) exceeds that toward the faster step. The model gives these widths,
    not the TSC quantum q, which only describes the observed tick spacing."""
    mhz = khz/1000
    if mhz <= step_mhz:
        raise ValueError('no lower adjacent step')
    ticks = {f: fit['a_ticks']+fit['b_tick_mhz']/f for f in (mhz-step_mhz, mhz, mhz+step_mhz)}
    center = ticks[mhz]
    w_low, w_high = (center-ticks[mhz+step_mhz])/2, (ticks[mhz-step_mhz]-center)/2
    if not 0 < w_low < w_high or center-w_low <= 0:
        raise ValueError(f'{khz}: invalid model band')
    return dict(khz=khz, center_ticks=center, w_low_ticks=w_low, w_high_ticks=w_high,
                low_ticks=center-w_low, high_ticks=center+w_high)


def estimate_mhz(mean_ticks, fit):
    delta = mean_ticks-fit['a_ticks']
    return fit['b_tick_mhz']/delta if delta > 0 else ''


def evaluate(blocks, refs, start, target, duration_us=20000, bands=None):
    """Keep timing of a first observation separate from that of subsequent checks.

    Without bands, block medians are compared with the +/-q band around the
    fixed median (grid_latency_v1). With bands from model_band, block means
    without interruption samples are compared with the model band, and a block
    with more than MAX_OUTLIERS such samples is never in the band. The cycles
    check applies to both."""
    low, high = sorted(refs)
    lo, hi = (refs[f]['cycles_per_thread_us'] for f in (low, high))
    def in_ticks(row, freq):
        if not bands:
            return in_band(row['median_ticks'], refs[freq])
        return row['outlier_samples'] <= MAX_OUTLIERS and in_band(row['trimmed_mean_ticks'], bands[freq])
    # Calibrate the cycles/thread-time proxy to both measured endpoints.
    def matches(row, freq):
        mhz = low/1000 + (row['cycles_per_thread_us']-lo)/(hi-lo)*((high-low)/1000)
        return row['valid'] and in_ticks(row, freq) and abs(mhz-freq/1000) < STEP_MHZ/2

    pre, post = blocks[:5], blocks[5:]
    baseline = sum(matches(r, start) for r in pre)
    tail = [r for r in post if r['valid'] and r['begin_us'] >= duration_us-2000]
    tail_hits = sum(matches(r, target) for r in tail)
    hits = [matches(r, target) for r in post]
    tick_end = next((r['end_us'] for r in post if r['valid'] and in_ticks(r, target)), '')
    # Do not skip over an invalid block, bridge a gap, or search again after
    # a failed validation. One first candidate per trial.
    first = next((i for i in range(len(post)-2) if all(hits[i:i+3])
                  and max(r['gap_us'] for r in post[i+1:i+3]) <= MAX_GAP_US), None)
    problems = []
    if baseline < 4:
        problems.append('baseline')
    if len(tail) < 10 or tail_hits*5 < 4*len(tail):
        problems.append('tail')
    arrival = confirm = validation = check_count = ''
    if first is None:
        problems.append('no_confirmation')
    else:
        arrival = post[first]['end_us']
        confirm = post[first+2]['end_us']
        after = post[first+3:first+8]
        check_count = sum(hits[first+3:first+8])
        if len(after) == 5 and after[-1]['end_us'] <= duration_us:
            validation = after[-1]['end_us']
        if not validation or check_count < 4 or any(r['gap_us'] > MAX_GAP_US for r in after):
            problems.append('validation')
    return dict(trial=blocks[0]['trial'], baseline_hits=baseline,
                **{'band_only_end_us' if bands else 'tick_only_end_us': tick_end},
                arrival_us=arrival, confirmed_us=confirm, validation_end_us=validation,
                validation_hits=check_count, tail_hits=tail_hits, tail_valid=len(tail),
                accepted=int(not problems), reason='|'.join(problems) or 'ok')


def analyze(folder):
    s = plot['settings'](folder)
    start, target = int(s['start_khz']), int(s['target_khz'])
    if s['method'] != 'grid_latency_v1' or tuple(sorted((start, target))) != FREQ:
        raise ValueError('wrong grid experiment or frequency pair')
    refs = calibrate(folder/'grid-control.csv')
    blocks = plot['read_trace'](folder)
    q = refs[start]['quantum_ticks']
    if any(r['ticks_gcd'] % q for r in blocks):
        raise ValueError('request trace inconsistent with reference quantum')
    trials = [evaluate([r for r in blocks if r['trial'] == i], refs, start, target) for i in range(10)]
    plot['write_csv'](folder/'grid-reference.csv', list(refs.values()))
    summary = save_summary(folder, trials, 'grid')
    print(f'Grid {start} -> {target} kHz, quantum={q} ticks, {summary}')
    return trials


def save_summary(folder, trials, prefix):
    kept = [t['arrival_us'] for t in trials if t['accepted']]
    summary = dict(attempted=len(trials), accepted=len(kept), min_us=min(kept) if kept else '',
                   median_us=median(kept) if kept else '', max_us=max(kept) if kept else '')
    plot['write_csv'](folder/f'{prefix}-trials.csv', trials)
    plot['write_csv'](folder/f'{prefix}-summary.csv', [summary])
    return summary


def replay(source, output):
    """Explore legacy traces with pre-request blocks, never as fixed controls."""
    paths = {2800000: source/'forward', 1500000: source/'reverse'}
    data = {}
    for freq, path in paths.items():
        s = plot['settings'](path)
        if (s.get('method') != 'request_trace_v1' or int(s['start_khz']) != freq
                or int(s['target_khz']) != sum(FREQ)-freq):
            raise ValueError('expected a pair of original 20 ms request traces')
        data[freq] = plot['read_trace'](path)
    controls = {}
    for i in range(10):
        refs = {}
        for freq, rows in data.items():
            # Exclude the tested index in BOTH directions, including its own baseline.
            base = [r for r in rows if r['trial'] != i and r['block'] < 0 and r['valid']]
            q = math.gcd(*(r['ticks_gcd'] for r in base))
            values = [(r['median_ticks'], r['cycles_per_thread_us']) for r in base]
            refs[freq] = reference(freq, values, q, 40)
        controls[i] = check_pair(refs)
    output.mkdir(mode=0o700)
    for start, path in paths.items():
        dest = output/path.name
        dest.mkdir()
        trials = []
        for i, refs in controls.items():
            rows = [r for r in data[start] if r['trial'] == i]
            if any(r['ticks_gcd'] % refs[start]['quantum_ticks'] for r in rows):
                raise ValueError('inconsistent quantum')
            trials.append(evaluate(rows, refs, start, sum(FREQ)-start))
        plot['write_csv'](dest/'replay-reference.csv',
                          [dict(excluded_trial=i, **r) for i, refs in controls.items() for r in refs.values()])
        save_summary(dest, trials, 'replay')
        plot['trace'](path, dest)
        plot['grid_plot'](path, dest, trials)
        print('Exploratory baseline replay:', path.name, sum(t['accepted'] for t in trials), '/10')


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit('usage: grid_latency.py GRID_DIRECTION_DIRECTORY')
    sys.exit(0 if any(t['accepted'] for t in analyze(Path(sys.argv[1]))) else 2)

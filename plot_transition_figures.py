#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Summarize saved transition runs of several CPUs and draw the comparison figures.

The experiments render one run at a time with plot_results.py. This program reads
the finished latency and 30 ms runs of five CPUs and never measures anything.

    uv run --no-project --with 'numpy>=1.24,<3' --with 'matplotlib>=3.7,<4' \\
        python -I -B plot_transition_figures.py RESULTS_DIR OUTPUT_DIR

OUTPUT_DIR receives data/*.csv (values behind the tables) and image/*.png, *.pdf.
Overlaid series differ only in color. Every line is solid and every axis is linear.
"""
import argparse
import csv
import json
import math
import re
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
from matplotlib import font_manager
from matplotlib.lines import Line2D
from matplotlib.ticker import StrMethodFormatter

E7373X, E9124, E9175F = 'EPYC 7373X', 'EPYC 9124', 'EPYC 9175F'
E2136, G6326 = 'Xeon E-2136', 'Xeon Gold 6326'
# CPU, microarchitecture, directory of the 10,000-trial latency run
LATENCY_RUNS = [
    (E7373X, 'Zen 3', 'epyc7373x-latency.uk9LULPn/main'),
    (E9124, 'Zen 4', 'epyc9124-latency.ypZ0n0C5/main'),
    (E9175F, 'Zen 5', 'epyc9175f-latency.Y4ZgUukL/main'),
    (E2136, 'Coffee Lake', 'intelrxeonre2136cpu330ghz-transitions.4BoRbacI/latency-main'),
    (G6326, 'Ice Lake-SP', 'intelrxeonrgold6326cpu290ghz-transitions.XaYYHdqI/latency-main'),
]
TRACE_9175F = 'epyc9175f-30ms.JpB2huyq/response/trace-30ms'
TRACE_6326 = 'intelrxeonrgold6326cpu290ghz-transitions.KFNxiL5I/30ms-main'
TRACE_US = 30000
STEP_MHZ = 100

BLUE, ORANGE, GREEN = '#257de0', '#f47230', '#00b894'
SERIES = (BLUE, ORANGE, GREEN)
INK, INK2, GRID, GRAY = '#191919', '#666666', '#e5e5e5', '#b8b8b8'

INSTALLED = {f.name for f in font_manager.fontManager.ttflist}
JAPANESE = [f for f in ('Yu Gothic', 'Meiryo', 'Noto Sans CJK JP', 'IPAexGothic') if f in INSTALLED]
THOUSANDS = StrMethodFormatter('{x:,.0f}')

plt.rcParams.update({
    'font.family': JAPANESE+['sans-serif'],
    'font.size': 9,
    'axes.unicode_minus': False,
    'axes.edgecolor': INK2,
    'axes.labelcolor': INK,
    'xtick.color': INK2,
    'ytick.color': INK2,
    'axes.grid': True,
    'grid.color': GRID,
    'grid.linewidth': 0.6,
    'axes.spines.top': False,
    'axes.spines.right': False,
    'legend.frameon': False,
    'pdf.fonttype': 42,
    'savefig.dpi': 200,
})


# ---------------------------------------------------------------- input and output
def read_csv(path):
    with open(path, newline='', encoding='utf-8') as f:
        return list(csv.DictReader(f))


def write_csv(path, rows):
    with open(path, 'w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def directions(run):
    """(start, target, path): up low-mid, mid-high, low-high, then the three reverses."""
    found = {}
    for d in run.glob('*-to-*'):
        s, t = (int(x) for x in d.name.split('-to-'))
        found[(s, t)] = d
    levels = sorted({x for key in found for x in key})
    if len(levels) != 3 or len(found) != 6:
        raise SystemExit(f'six directions of three frequencies are required: {run}')
    lo, mid, hi = levels
    order = [(lo, mid), (mid, hi), (lo, hi), (mid, lo), (hi, mid), (hi, lo)]
    return [(s, t, found[(s, t)]) for s, t in order]


# ---------------------------------------------------------------- latency
def detection_samples(cpu, d, s, t):
    """Target-side samples (of 20) needed before the moving average enters the target band.

    The frequency is assumed to switch at once. Only the EPYC 9175F moves in 100 MHz
    steps, so its last level before the target replaces the start frequency."""
    log = (d/'batch-0'/'helper.log').read_text(encoding='utf-8')
    fixed = {int(m[1])//1000: float(m[2])
             for m in re.finditer(r'LATENCY_FIXED khz=(\d+) median_ticks=([\d.]+)', log)}
    ctrl = {int(m[1])//1000: (float(m[2]), float(m[3]))
            for m in re.finditer(r'LATENCY_CONTROL khz=(\d+) center=[\d.]+ low=([\d.]+) high=([\d.]+)', log)}
    fl, fh = min(s, t), max(s, t)
    b = (fixed[fl]-fixed[fh])/(1/fl-1/fh)
    a = fixed[fl]-b/fl
    old = s
    if cpu == E9175F:
        old = t-STEP_MHZ if t > s else t+STEP_MHZ
    dt, do = a+b/t, a+b/old
    lo, hi = ctrl[t]
    return 20-math.floor(20*((hi-dt)/(do-dt) if do > dt else (dt-lo)/(dt-do)))


def ks_uniform(a):
    """KS distance between the central 99% and the uniform distribution on that range."""
    lo, hi = np.percentile(a, [0.5, 99.5])
    x = np.sort(a[(a >= lo) & (a <= hi)])
    n = len(x)
    u = (x-lo)/(hi-lo)
    i = np.arange(1, n+1)
    return float(max(np.max(i/n-u), np.max(u-(i-1)/n)))


def phase_r(values_us, period_us):
    """1 when all values share one phase of the period, near 0 when they are spread evenly."""
    return float(abs(np.mean(np.exp(2j*np.pi*np.asarray(values_us)/period_us))))


def summarize_latency(root):
    summary, latency, jitter = [], {}, {}
    for cpu, gen, rel in LATENCY_RUNS:
        for s, t, d in directions(root/rel):
            rows = read_csv(d/'batch-0'/'latency.csv')
            acc = [r for r in rows if r['accepted'] == '1']
            a = np.array([float(r['arrival_us']) for r in acc])
            j = np.array([float(r['jitter_us']) for r in acc])
            latency[(cpu, s, t)], jitter[(cpu, s, t)] = a, j
            win = np.median([(float(r['confirmed_us'])-float(r['candidate_us']))/4 for r in acc])
            k = detection_samples(cpu, d, s, t)
            q = {p: np.percentile(a, p) for p in (0.5, 5, 50, 95, 99.5)}
            r = {'cpu': cpu, 'generation': gen, 'start_mhz': s, 'target_mhz': t,
                 'direction': 'up' if t > s else 'down', 'diff_mhz': abs(t-s),
                 'attempted': len(rows), 'accepted': len(a),
                 'p0_5_us': round(q[0.5], 1), 'p05_us': round(q[5], 1), 'median_us': round(q[50], 1),
                 'p95_us': round(q[95], 1), 'p99_5_us': round(q[99.5], 1), 'max_us': round(float(a.max()), 1),
                 'width90_us': round((q[95]-q[5])/0.9, 1), 'ks_uniform': round(ks_uniform(a), 4),
                 'over160_us': int((a > 160).sum()), 'over300_us': int((a > 300).sum()),
                 'phase_r_1ms': round(phase_r(a+j, 1000), 3), 'phase_r_500us': round(phase_r(a+j, 500), 3),
                 'window_us': round(float(win), 1), 'detect_samples': k}
            r['detect_delay_us'] = round(k*float(win)/20, 1)
            r['corr_p0_5_us'] = round(r['p0_5_us']-r['detect_delay_us'], 1)
            r['corr_median_us'] = round(r['median_us']-r['detect_delay_us'], 1)
            summary.append(r)
    return summary, latency, jitter


def fit_9175f(summary, latency):
    """Least-squares lines of latency on the requested difference, and the part left after N-1 steps."""
    fits, rest = [], []
    for kind in ('up', 'down'):
        rows = [r for r in summary if r['cpu'] == E9175F and r['direction'] == kind]
        values = [latency[(E9175F, r['start_mhz'], r['target_mhz'])]/1000 for r in rows]
        k, c = np.polyfit([r['diff_mhz']/100 for r in rows], [r['median_us']/1000 for r in rows], 1)
        ka, ca = np.polyfit(np.concatenate([np.full(len(v), r['diff_mhz']/100) for r, v in zip(rows, values)]),
                            np.concatenate(values), 1)
        fits.append({'direction': kind, 'slope_ms_per_100mhz_median': round(k, 5), 'intercept_ms_median': round(c, 4),
                     'slope_ms_per_100mhz_all': round(ka, 5), 'intercept_ms_all': round(ca, 4),
                     'n_all': sum(map(len, values))})
        for r, v in zip(rows, values):
            n = r['diff_mhz']//STEP_MHZ
            q = np.percentile(v*1000-(n-1)*1000, [0.5, 5, 50, 95, 99.5])
            rest.append({'start_mhz': r['start_mhz'], 'target_mhz': r['target_mhz'], 'steps': n,
                         **{name: round(float(x), 1) for name, x in
                            zip(('p0_5_us', 'p05_us', 'median_us', 'p95_us', 'p99_5_us'), q)}})
    return fits, rest


def spike_6326(summary, latency):
    """Upper-end peak of the Gold 6326 distribution and the flat part below it."""
    out = []
    for r in (x for x in summary if x['cpu'] == G6326):
        a = latency[(G6326, r['start_mhz'], r['target_mhz'])]
        n = len(a)
        dens = ((a >= 150) & (a < 450)).sum()/300
        h, e = np.histogram(a, bins=np.arange(400, 700, 2))
        peak = e[np.argmax(h)]+1
        lower = np.percentile(a, 0.5)
        out.append({'start_mhz': r['start_mhz'], 'target_mhz': r['target_mhz'],
                    'lower_us': round(float(lower), 1), 'peak_us': round(float(peak), 1),
                    'spike_percent': round(100*float(((a >= peak-6) & (a < peak+40)).sum())/n, 1),
                    'uniform_percent': round(100*float(((a >= lower) & (a < peak-6)).sum())/n, 1),
                    'density_percent_per_100us': round(100*float(dens)*100/n, 2),
                    'implied_width_us': round(float(n/dens)),
                    'model_uniform_percent': round(100*float((peak-6-lower)/(n/dens)), 1)})
    return out


# ---------------------------------------------------------------- 30 ms traces
def trace_blocks(d):
    out = {}
    for r in read_csv(d/'trace-blocks.csv'):
        if r['valid'] == '1' and r['estimated_mhz'] != '':
            out.setdefault(int(r['trial']), []).append(
                (float(r['begin_us']), float(r['end_us']), float(r['estimated_mhz'])))
    return out


def after_request(blocks):
    return [x for x in blocks if x[0] >= 0 and x[1] <= TRACE_US]


def find_steps(blocks):
    """Times and sizes of the changes between plateaus on the 100 MHz grid."""
    plate = []
    for begin, end, f in after_request(blocks):
        level = int(round(f/STEP_MHZ))*STEP_MHZ
        if abs(f-level) > 30:
            continue
        if plate and plate[-1][0] == level:
            plate[-1][2] = end
            plate[-1][3] += 1
        else:
            plate.append([level, begin, end, 1])
    merged = []
    for p in (p for p in plate if p[3] >= 3):
        if merged and merged[-1][0] == p[0]:
            merged[-1][2] = p[2]
        else:
            merged.append(p)
    pairs = list(zip(merged, merged[1:]))
    return [(a[2]+b[1])/2 for a, b in pairs], [b[0]-a[0] for a, b in pairs]


def load_probe(d):
    """Per-sample end times (µs after the request) and ΔTSC of every trial, plus absolute request times."""
    a = np.loadtxt(d/'probe.csv', delimiter=',', skiprows=1, dtype=np.int64)
    out = {}
    for k in np.unique(a[:, 0]):
        b = a[a[:, 0] == k]
        x = b[:, 6:106].astype(float)
        share = np.cumsum(x, axis=1)/x.sum(axis=1, keepdims=True)
        t = (b[:, 4]-b[:, 3])[:, None]+(b[:, 5]-b[:, 4])[:, None]*share
        out[int(k)] = (int(b[0, 3]), t.ravel()/1000, x.ravel())
    return out


def moving_frequency(d, sample, t_from, t_to):
    """20-sample moving average converted to MHz. Windows with an interruption are left out."""
    m = read_csv(d/'tick-model.csv')[0]
    a, b = float(m['a_ticks']), float(m['b_tick_mhz'])
    _, ts, x = sample
    sel = (ts >= t_from-50) & (ts <= t_to)
    ts, x = ts[sel], x[sel]
    f = b/(np.convolve(x, np.ones(20)/20, mode='valid')-a)
    f[np.convolve((x > 2*np.median(x)).astype(float), np.ones(20), mode='valid') > 0] = np.nan
    return ts[19:], f


def summarize_9175f_trace(root):
    rows, dips, levels, blocks, means, probes = [], [], {}, {}, {}, {}
    for s, t, d in directions(root/TRACE_9175F):
        tb, probe = trace_blocks(d), load_probe(d)
        blocks[(s, t)], probes[(s, t)] = tb, probe
        steps = {k: find_steps(b) for k, b in tb.items()}
        first = [st[0] for st, _ in steps.values()]
        last = [st[-1] for st, _ in steps.values()]
        mean = [(st[-1]-st[0])/(len(st)-1) for st, _ in steps.values()]
        means[(s, t)] = mean
        row = {'start_mhz': s, 'target_mhz': t, 'trials': len(tb), 'expected_steps': abs(t-s)//STEP_MHZ,
               'trials_with_expected_steps': sum(len(st) == abs(t-s)//STEP_MHZ for st, _ in steps.values()),
               'trials_all_steps_100mhz': sum(all(abs(z) == STEP_MHZ for z in sz) for _, sz in steps.values())}
        for name, v in (('first_step', first), ('last_step', last), ('mean_interval', mean)):
            for label, f in (('min', min), ('median', np.median), ('max', max)):
                row[f'{name}_{label}_us'] = round(float(f(v)), 1)
        rows.append(row)
        for k, (st, sz) in steps.items():
            level = s
            inside = after_request(tb[k])
            for ts, dz in zip(st, sz):
                new = level+dz
                win = [f for b, e, f in inside if ts <= (b+e)/2 <= ts+300]
                n, low = levels.get(('up' if dz > 0 else 'down', new), (0, 0))
                levels[('up' if dz > 0 else 'down', new)] = (n+1, low+any(f < min(level, new)-20 for f in win))
                level = new
            x, y = moving_frequency(d, probe[k], st[-1]-100, st[-1]+400)
            rel = x-st[-1]
            sel = (rel >= 30) & (rel <= 400) & ~np.isnan(y)
            low = sel & (y < t-50)
            dips.append({'start_mhz': s, 'target_mhz': t, 'trial': k, 'min_mhz': round(float(y[sel].min()), 1),
                         'below_band_us': round(float(np.diff(x)[low[1:]].sum()), 1)})
    by_level = [{'direction': d, 'landing_mhz': m, 'steps': n, 'steps_with_dip': low}
                for (d, m), (n, low) in sorted(levels.items())]
    return rows, dips, by_level, blocks, means, probes


def summarize_6326_trace(root):
    rows, blocks, probes = [], {}, {}
    for s, t, d in directions(root/TRACE_6326):
        tb = trace_blocks(d)
        blocks[(s, t)], probes[(s, t)] = tb, load_probe(d)
        between = []
        for b in map(after_request, tb.values()):
            to = next(i for i in range(len(b)) if all(0.95*t <= x[2] <= 1.05*t for x in b[i:i+5]))
            at_start = [i for i in range(to) if 0.95*s <= b[i][2] <= 1.05*s]
            if at_start:
                between.append(to-at_start[-1]-1)
        rows.append({'start_mhz': s, 'target_mhz': t, 'trials': len(tb),
                     'trials_with_start_block': len(between), 'intermediate_blocks_max': max(between)})
    return rows, blocks, probes


def absolute_phase(root, step_blocks, step_probes, gold_probes):
    """Do transitions follow a clock that runs independently of the requests?

    Request times come from CLOCK_MONOTONIC_RAW. The EPYC 9175F period is fitted near
    1 ms with one phase per direction. For the Gold 6326 the period is fixed at 500 µs of
    TSC time, and latencies are permuted within each direction while requests stay put."""
    steps, group = [], []
    for g, key in enumerate(step_blocks):
        for k, b in step_blocks[key].items():
            for ts in find_steps(b)[0]:
                steps.append((step_probes[key][k][0], ts))
                group.append(g)
    zero = min(x[0] for x in steps)
    v, group = np.array([(w-zero)/1000+ts for w, ts in steps]), np.array(group)
    ppm = np.arange(-30, 30, 0.05)
    def resultants(p):
        z = np.exp(2j*np.pi*v/(1000*(1+p*1e-6)))
        return [abs(z[group == g].mean()) for g in range(6)]
    best = max(ppm, key=lambda p: sum(resultants(p)))
    rows = [{'cpu': E9175F, 'events': len(v), 'span_s': round(float(np.ptp(v))/1e6, 1),
             'period_us': round(1000*(1+best*1e-6), 4), 'r': round(min(resultants(best)), 3),
             'r_note': 'smallest of six directions', 'permutation_p95_r': '', 'permutation_p': ''}]

    request, delay, group = [], [], []
    for g, ((s, t), trials) in enumerate(gold_probes.items()):
        for w, ts, x in trials.values():
            start, target = np.median(x[ts < 0]), np.median(x[ts > 5000])
            hit = ((x-(start+target)/2)*np.sign(target-start) > 0) & (ts > 0)
            total = np.concatenate([[0], np.cumsum(hit)])
            i = next(i for i in np.nonzero(hit)[0] if total[i+20]-total[i] >= 19)
            request.append(w)
            delay.append(ts[i-1])           # the first target-side sample begins here
            group.append(g)
    tsc_us = next(float(x.split('=')[1]) for x in (root/TRACE_6326/'tsc.txt').read_text().splitlines()
                  if x.startswith('tsc_ticks_per_us'))
    period = 500*round(tsc_us, -2)/tsc_us    # 500 µs of nominal TSC time in raw-clock µs
    q, delay, group = np.array([(w-min(request))/1000 for w in request]), np.array(delay), np.array(group)
    rng = np.random.default_rng(9175)
    null = []
    for _ in range(20000):
        p = np.arange(len(delay))
        for g in range(6):
            i = np.nonzero(group == g)[0]
            p[i] = rng.permutation(i)
        null.append(phase_r(q+delay[p], period))
    r = phase_r(q+delay, period)
    rows.append({'cpu': G6326, 'events': len(delay), 'span_s': round(float(np.ptp(q))/1e6, 1),
                 'period_us': round(period, 4), 'r': round(r, 3), 'r_note': 'all directions together',
                 'permutation_p95_r': round(float(np.percentile(null, 95)), 3),
                 'permutation_p': round(float(np.mean(np.array(null) >= r)), 4)})
    return rows


# ---------------------------------------------------------------- figures
class Figures:
    def __init__(self, out, summary, latency, jitter):
        self.out, self.summary, self.latency, self.jitter = out, summary, latency, jitter

    def save(self, fig, name):
        for suffix in ('.pdf', '.png'):
            fig.savefig(self.out/(name+suffix), bbox_inches='tight')
        plt.close(fig)

    def rows(self, cpu, kind=None):
        return [r for r in self.summary if r['cpu'] == cpu and kind in (None, r['direction'])]

    def group(self, cpu, kind):
        return [(r['start_mhz'], r['target_mhz'], self.latency[(cpu, r['start_mhz'], r['target_mhz'])])
                for r in self.rows(cpu, kind)]

    @staticmethod
    def histogram(ax, data, bins, loc='upper right', size=7.5):
        for (_, _, a), color in zip(data, SERIES):
            ax.hist(a, bins=bins, histtype='step', color=color, lw=1.2)
        ax.legend(handles=[Line2D([], [], color=color, lw=1.5, label=f'{s:,}→{t:,} MHz')
                           for (s, t, _), color in zip(data, SERIES)], loc=loc, fontsize=size)

    def trial_flow(self):
        fig, ax = plt.subplots(figsize=(6.6, 2.6))
        ax.grid(False)
        for side in ('left', 'bottom'):
            ax.spines[side].set_visible(False)
        ax.set_xticks([])
        ax.set_yticks([])
        edges = (0.0, 2.0, 4.4, 5.8, 7.9, 9.6, 11.5)    # schematic widths that fit the labels
        t0, t1, end = edges[3], edges[4], edges[6]
        ax.plot([-0.4, 0.15, 0.45], [0.75, 0.75, 0.25], color=GRAY, lw=2)
        ax.plot([0.45, 7.15, 7.35, end], [0.25, 0.25, 0.75, 0.75], color=INK, lw=2)
        ax.text(-0.5, 0.25, '開始', ha='right', va='center', color=INK2)
        ax.text(-0.5, 0.75, '目標', ha='right', va='center', color=INK2)
        ax.axhspan(0.70, 0.80, color=BLUE, alpha=0.10, lw=0)
        ax.axvline(t0, color=ORANGE, lw=1.2)
        ax.text(t0-0.1, 1.0, '$t_0$：目標の書き込み完了', ha='right', va='bottom', color=INK)
        ax.axvline(t1, color=BLUE, lw=1.2)
        ax.text(t1+0.1, 1.0, '$t_1$：到達（先頭窓の終了）', ha='left', va='bottom', color=INK)
        labels = ('① 開始へ復帰\n（5 窓連続＋4/5）', '② 5 ms＋0〜999 µs\nの能動待機', '③ 再検査\n（4/5）',
                  '④ 20 標本の移動\n平均で到達を探索', '⑤ 5 窓連続\nの一致で確定', '⑥ 直後の 5 窓中\n4 窓で採用')
        for i, (a, b, text) in enumerate(zip(edges, edges[1:], labels)):
            ax.add_patch(plt.Rectangle((a+0.04, -0.46), b-a-0.08, 0.34, color=(GRID, '#d6e6f9')[i % 2], lw=0))
            ax.text((a+b)/2, -0.29, text, ha='center', va='center', fontsize=7.2, color=INK)
        ax.annotate('', xy=(t1, 0.13), xytext=(t0, 0.13), arrowprops={'arrowstyle': '<->', 'color': INK, 'lw': 1})
        ax.text((t0+t1)/2, 0.07, '遅延 $t_1-t_0$', ha='center', va='top', color=INK)
        ax.text(end, 0.81, '目標の到達範囲', ha='right', va='bottom', fontsize=7.5, color=BLUE)
        ax.text(end, 0.20, '時間 →', ha='right', va='top', color=INK2, fontsize=8)
        ax.set_xlim(-1.3, end+0.1)
        ax.set_ylim(-0.52, 1.15)
        self.save(fig, 'fig_trial_flow')

    def overview(self):
        fig, axes = plt.subplots(2, 3, figsize=(6.9, 4.7))
        for ax, (cpu, gen, _), tag in zip(axes.flat, LATENCY_RUNS, 'abcde'):
            rows = self.rows(cpu)
            for i, r in enumerate(rows):
                med, lo, hi = (r[k] for k in ('median_us', 'p05_us', 'p95_us'))
                ax.errorbar(i, med, yerr=[[med-lo], [hi-med]], fmt='o', ms=4, capsize=2.5, lw=1.1,
                            color=BLUE if r['direction'] == 'up' else ORANGE)
            ax.set_xticks(range(6))
            ax.set_xticklabels([f"{r['start_mhz']:,}→{r['target_mhz']:,}" for r in rows],
                               rotation=50, ha='right', rotation_mode='anchor', fontsize=6.5)
            ax.set_xlim(-0.6, 5.6)
            ax.set_ylim(0, 1.12*max(r['p95_us'] for r in rows))
            ax.yaxis.set_major_formatter(THOUSANDS)
            ax.grid(axis='x', visible=False)
            ax.set_title(f'({tag}) {cpu}（{gen}）', loc='left', fontsize=8.5)
        for ax in axes[:, 0]:
            ax.set_ylabel('到達遅延 [µs]')
        for ax in axes[1, :2]:
            ax.set_xlabel('方向 [MHz]', fontsize=8)
        axes[0, 2].set_xlabel('方向 [MHz]', fontsize=8)
        axes[1, 2].axis('off')
        axes[1, 2].legend(handles=[Line2D([], [], color=c, marker='o', ms=4, lw=1.1, label=n)
                                   for c, n in ((BLUE, '上昇'), (ORANGE, '下降'))],
                          title='印：中央値\n縦線：P5〜P95', loc='center', fontsize=8.5, title_fontsize=8.5)
        fig.tight_layout()
        self.save(fig, 'fig_overview')

    def amd_histograms(self):
        fig, axes = plt.subplots(2, 2, figsize=(6.6, 4.6), sharex=True)
        for row, (cpu, gen, _) in enumerate(LATENCY_RUNS[:2]):
            for col, (kind, name) in enumerate((('up', '上昇'), ('down', '下降'))):
                ax = axes[row][col]
                self.histogram(ax, [(s, t, a/1000) for s, t, a in self.group(cpu, kind)],
                               np.arange(0, 1.8+1e-9, 0.025))
                ax.set_title(f'({"abcd"[row*2+col]}) {cpu}（{gen}）{name}', loc='left', fontsize=9, color=INK)
                ax.set_ylim(0, 480)
            axes[row][0].set_ylabel('採用試行数 [件]')
        for ax in axes[1]:
            ax.set_xlabel('到達遅延 [ms]')
        fig.tight_layout()
        self.save(fig, 'fig_amd_hist')

    def phase(self):
        fig, axes = plt.subplots(1, 4, figsize=(6.9, 2.3), sharex=True)
        panels = ((E7373X, 2400, 1500), (E9124, 3000, 2200), (E9175F, 2800, 1500), (G6326, 2900, 1850))
        for ax, (cpu, s, t), tag in zip(axes, panels, 'abcd'):
            shift = (abs(t-s)//STEP_MHZ-1)*1000 if cpu == E9175F else 0
            ax.plot(self.jitter[(cpu, s, t)], (self.latency[(cpu, s, t)]-shift)/1000, '.', ms=0.8,
                    color=BLUE, alpha=0.35, rasterized=True)
            r = next(x for x in self.rows(cpu) if (x['start_mhz'], x['target_mhz']) == (s, t))
            ax.text(0.97, 0.97, f"R = {r['phase_r_1ms']:.2f}", transform=ax.transAxes, ha='right', va='top', fontsize=7.5)
            ax.set_title(f"({tag}) {cpu.split(' ', 1)[1]}\n{s:,}→{t:,} MHz", loc='left', fontsize=8)
            ax.set_xlim(0, 1000)
            ax.set_xticks([0, 500, 1000])
            ax.set_xlabel('追加待機 [µs]')
            ax.set_ylim(0, 0.8 if cpu == G6326 else 1.6)
        axes[0].set_ylabel('遅延 [ms]')
        axes[2].set_ylabel('遅延 −（段数−1）ms [ms]', fontsize=7)
        fig.tight_layout()
        self.save(fig, 'fig_phase')

    def latency_9175f(self, fits):
        fig, axes = plt.subplots(2, 2, figsize=(6.6, 5.0))
        for col, (kind, name, color) in enumerate((('up', '上昇', BLUE), ('down', '下降', ORANGE))):
            ax, rows = axes[0][col], self.rows(E9175F, kind)
            x = np.array([r['diff_mhz'] for r in rows])
            med, lo, hi = (np.array([r[k] for r in rows])/1000 for k in ('median_us', 'p05_us', 'p95_us'))
            fit = next(f for f in fits if f['direction'] == kind)
            xx = np.array([0, 2800])
            ax.plot(xx, fit['intercept_ms_median']+fit['slope_ms_per_100mhz_median']*xx/100, color=GRAY, lw=1.2)
            ax.errorbar(x, med, yerr=[med-lo, hi-med], fmt='o', color=color, ms=4, capsize=3, lw=1.1)
            ax.set_xlim(0, 2900)
            ax.set_ylim(0, 30)
            ax.set_xlabel('要求周波数差 [MHz]')
            ax.set_title(f'({"ab"[col]}) {name}', loc='left', fontsize=9)
            ax = axes[1][col]
            self.histogram(ax, [(s, t, (a-(abs(t-s)//STEP_MHZ-1)*1000)/1000) for s, t, a in self.group(E9175F, kind)],
                           np.arange(0.2, 1.65, 0.025), loc='upper center', size=7)
            ax.set_xlabel('遅延 −（段数−1）ms [ms]')
            ax.set_title(f'({"cd"[col]}) {name}', loc='left', fontsize=9)
            ax.set_ylim(0, 520)
        axes[0][0].set_ylabel('到達遅延 [ms]')
        axes[1][0].set_ylabel('採用試行数 [件]')
        axes[0][0].legend(handles=[Line2D([], [], color=BLUE, marker='o', ms=4, lw=1.1, label='中央値とP5〜P95'),
                                   Line2D([], [], color=GRAY, lw=1.2, label='最小二乗法による直線')],
                          loc='upper left', fontsize=7.5)
        fig.tight_layout()
        self.save(fig, 'fig_9175f_latency')

    def trace_9175f(self, blocks):
        fig, axes = plt.subplots(1, 2, figsize=(6.8, 2.8), sharey=True)
        for ax, key, tag in zip(axes, ((1500, 4200), (4200, 1500)), 'ab'):
            for k in sorted(blocks[key], reverse=True):          # trial 0 is drawn last
                b = [x for x in blocks[key][k] if x[1] <= TRACE_US]
                ax.plot([(x[0]+x[1])/2000 for x in b], [x[2] for x in b], color=GRAY if k else BLUE,
                        lw=0.5 if k else 0.9)
            ax.axvline(0, color=INK2, lw=0.8)
            ax.set_xlim(-0.5, 30)
            ax.set_xticks(range(0, 31, 5))
            ax.set_xlabel('書き込み完了からの時間 [ms]')
            ax.set_title(f'({tag}) {key[0]:,}→{key[1]:,} MHz', loc='left', fontsize=9)
        axes[0].set_ylabel('推定周波数 [MHz]')
        axes[0].set_ylim(1300, 4400)
        self.trial_legend(axes[1], 'upper right')
        fig.tight_layout()
        self.save(fig, 'fig_9175f_trace')

    @staticmethod
    def trial_legend(ax, loc):
        ax.legend(handles=[Line2D([], [], color=BLUE, lw=1.1, label='試行 0'),
                           Line2D([], [], color=GRAY, lw=1.1, label='他の 9 試行')], loc=loc, fontsize=7.5)

    def steps_9175f(self, root, blocks, means, probes):
        fig, axes = plt.subplots(1, 3, figsize=(6.8, 2.5), gridspec_kw={'width_ratios': [1, 1.15, 1.15]})
        ax = axes[0]
        ax.axhline(1.0, color=GRAY, lw=0.8)
        for i, (key, v) in enumerate(means.items()):
            x = i+(np.arange(len(v))-(len(v)-1)/2)*0.045
            ax.plot(x, np.array(v)/1000, 'o', ms=3.2, mfc='none', mew=0.9, color=BLUE if key[1] > key[0] else ORANGE)
        ax.set_xticks(range(len(means)))
        ax.set_xticklabels([f'{s/1000:g}→{t/1000:g}' for s, t in means], rotation=40, ha='right', fontsize=6.5)
        ax.set_xlim(-0.6, len(means)-0.4)
        ax.set_ylim(0.98, 1.02)
        ax.set_xlabel('方向 [GHz]')
        ax.set_ylabel('試行ごとの平均段間隔 [ms]')
        ax.set_title('(a) 段間隔', loc='left', fontsize=9)
        ax.legend(handles=[Line2D([], [], color=c, marker='o', mfc='none', ls='', label=n)
                           for c, n in ((BLUE, '上昇'), (ORANGE, '下降'))], loc='upper right', fontsize=7)
        for ax, (s, t), tag in zip(axes[1:], ((4200, 2800), (2800, 4200)), 'bc'):
            before = t+STEP_MHZ if s > t else t-STEP_MHZ
            at = find_steps(blocks[(s, t)][0])[0][-1]
            x, y = moving_frequency(root/TRACE_9175F/f'{s}-to-{t}', probes[(s, t)][0], at-250, at+450)
            ax.axhspan(t-50, t+50, color=BLUE, alpha=0.12, lw=0)
            for level in (t, before):
                ax.axhline(level, color=GRAY, lw=0.8)
            ax.plot(x-at, y, color=INK, lw=0.8)
            ax.set_xlim(-200, 450)
            ax.set_ylim(min(t, before)-160, max(t, before)+90)
            ax.set_xlabel('段の切り替わりからの時間 [µs]')
            ax.set_title(f'({tag}) {s:,}→{t:,} MHz 最終段', loc='left', fontsize=9)
        axes[1].set_ylabel('20 標本平均の推定周波数 [MHz]')
        fig.tight_layout()
        self.save(fig, 'fig_9175f_steps')

    def intel_histograms(self, cpu, bins, top, name, loc, xlim=None):
        fig, axes = plt.subplots(1, 2, figsize=(6.6, 2.6), sharey=True)
        for ax, kind, title, tag in zip(axes, ('up', 'down'), ('上昇', '下降'), 'ab'):
            self.histogram(ax, self.group(cpu, kind), bins, loc=loc)
            ax.set_xlabel('到達遅延 [µs]')
            ax.set_title(f'({tag}) {title}', loc='left', fontsize=9)
            ax.set_ylim(0, top)
            ax.yaxis.set_major_formatter(THOUSANDS)
            if xlim:
                ax.set_xlim(*xlim)
        axes[0].set_ylabel('採用試行数 [件]')
        fig.tight_layout()
        self.save(fig, name)

    def trace_6326(self, blocks):
        fig, axes = plt.subplots(1, 2, figsize=(6.6, 2.6), sharey=True)
        for ax, key, tag in zip(axes, ((800, 2900), (2900, 800)), 'ab'):
            for k in sorted(blocks[key], reverse=True):
                xs, ys, prev = [], [], None
                for begin, end, f in blocks[key][k]:
                    if begin > 1500:
                        break
                    if prev is not None and begin-prev > 5:      # do not bridge unobserved time
                        xs.append(np.nan)
                        ys.append(np.nan)
                    xs += [begin/1000, end/1000]
                    ys += [f, f]
                    prev = end
                ax.plot(xs, ys, color=GRAY if k else BLUE, lw=0.8 if k else 1.1)
            ax.axvline(0, color=INK2, lw=0.8)
            ax.set_xlim(-0.3, 1.2)
            ax.set_xlabel('書き込み完了からの時間 [ms]')
            ax.set_title(f'({tag}) {key[0]:,}→{key[1]:,} MHz', loc='left', fontsize=9)
        axes[0].set_ylabel('推定周波数 [MHz]')
        self.trial_legend(axes[1], 'center right')
        fig.tight_layout()
        self.save(fig, 'fig_gold6326_trace')


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('results', type=Path, help='directory that contains the saved result directories')
    parser.add_argument('output', type=Path, help='directory for data/ and image/')
    args = parser.parse_args()
    root = args.results.resolve()
    needed = [rel for _, _, rel in LATENCY_RUNS]+[TRACE_9175F, TRACE_6326]
    missing = [rel for rel in needed if not (root/rel).is_dir()]
    if missing:
        raise SystemExit('missing results: '+', '.join(missing))
    if not JAPANESE:
        raise SystemExit('a Japanese font is required: Yu Gothic, Meiryo, Noto Sans CJK JP, or IPAexGothic')
    data, image = args.output/'data', args.output/'image'
    data.mkdir(parents=True, exist_ok=True)
    image.mkdir(parents=True, exist_ok=True)

    summary, latency, jitter = summarize_latency(root)
    fits, rest = fit_9175f(summary, latency)
    steps, dips, levels, blocks, means, probes = summarize_9175f_trace(root)
    gold, gold_blocks, gold_probes = summarize_6326_trace(root)
    for name, rows in (('latency_summary', summary), ('epyc9175f_fit', fits), ('epyc9175f_residual', rest),
                       ('gold6326_spike', spike_6326(summary, latency)), ('epyc9175f_steps', steps),
                       ('epyc9175f_final_step_dip', dips), ('epyc9175f_step_dips_by_level', levels),
                       ('gold6326_trace', gold), ('absolute_phase', absolute_phase(root, blocks, probes, gold_probes))):
        write_csv(data/(name+'.csv'), rows)

    fig = Figures(image, summary, latency, jitter)
    fig.trial_flow()
    fig.overview()
    fig.amd_histograms()
    fig.phase()
    fig.latency_9175f(fits)
    fig.trace_9175f(blocks)
    fig.steps_9175f(root, blocks, means, probes)
    fig.intel_histograms(E2136, np.arange(30, 160+1e-9, 1), 6000, 'fig_e2136_hist', 'upper right')
    fig.intel_histograms(G6326, np.arange(0, 820, 10), 2000, 'fig_gold6326_hist', 'upper left', (0, 820))
    fig.trace_6326(gold_blocks)
    print(json.dumps({'data': len(list(data.glob('*.csv'))), 'image': len(list(image.glob('*.png')))}))


if __name__ == '__main__':
    main()

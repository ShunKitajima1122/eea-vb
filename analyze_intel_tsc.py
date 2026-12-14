#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Fit fixed controls, retain individual TSC samples, never snap to a grid."""
import csv
import hashlib
import json
from pathlib import Path
import sys

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.ticker import MultipleLocator
import numpy as np


def require(ok, why):
    if not ok:
        raise ValueError(why)


def read_capture(path, grid, n):
    plan = [(f,f) for f in grid]*3 + [(grid[0],grid[-1]), (grid[-1],grid[0])]*n
    runs = []
    with path.open() as raw:
        tag, rate = raw.readline().strip().split(',')
        rate = float(rate)
        require(tag == 'T' and 500 < rate < 6000, 'bad TSC rate')
        for idx, (a,b) in enumerate(plan):
            tag, *fields = raw.readline().strip().split(',')
            i, lo, hi, initial, due, begin, done, count = map(int, fields)
            require(tag == 'R' and (i,lo,hi) == (idx,a*1000,b*1000)
                    and 0 < count <= 20000 and 19999 <= (due-initial)/rate <= 21001
                    and due <= begin < done <= due+rate*1000, f'bad trial {idx}')
            data = np.array([raw.readline().strip().split(',') for _ in range(count)], dtype=np.int64)
            require(data.shape == (count,2) and np.all(np.diff(data.ravel()) > 0),
                    f'invalid sample order {idx}')
            start, end = data.T
            # Subtract integer timestamps before conversion to avoid precision loss.
            runs.append((a,b,(begin-done)/rate,(start-done)/rate,(end-done)/rate,end-start))
        require(not raw.read().strip(), 'unexpected extra trials')
    return rate, runs


def fit(freq, ticks):
    b, a = np.polyfit(1/freq, ticks, 1)
    return float(a), float(b)


def invert(ticks, a, b):
    d = np.asarray(ticks, dtype=float)-a
    return np.divide(b, d, out=np.full_like(d,np.nan), where=(d>0) & (b>0))


def calibration(grid, runs):
    samples = {f:[] for f in grid}
    stable = True
    for f,g,_,s,e,t in runs:
        if f != g:
            continue
        x = t[(s>=0) & (e<=2000)]
        require(len(x)>0, f'empty control {f}')
        samples[f].append(x)
        stable &= len(x)>=500
    q = np.array([np.percentile(np.concatenate(samples[f]),[5,50,95]) for f in grid])
    freq = np.array(grid,dtype=float)
    a,b = fit(freq,q[:,1])
    rows = []
    for i,f in enumerate(grid):
        mask = freq!=f
        ai,bi = fit(freq[mask],q[mask,1])
        cv = float(invert(q[i,1],ai,bi))
        matched = all(abs(float(invert(np.median(x),a,b))-f)<=25 for x in samples[f])
        ok = bool(matched and abs(cv-f)<=25)
        stable &= ok
        rows.append(dict(mhz=f, samples=sum(map(len,samples[f])), ticks_p05_p50_p95=q[i].tolist(),
                         held_out_mhz=cv if np.isfinite(cv) else None, passed=ok))
    resolved = bool(np.all(q[:-1,0] > q[1:,2]))
    return dict(a=a,b=b,controls=rows,controls_100mhz_resolved=resolved,
                calibration_ok=bool(stable and b>0 and np.all(np.diff(q[:,1])<0)))


def finish(fig, ax, path):
    ax.grid(True,alpha=.28)
    ax.grid(True,which='minor',alpha=.09)
    fig.tight_layout()
    fig.savefig(path,dpi=140)
    plt.close(fig)


def curve(out, grid, result):
    fig,ax = plt.subplots(figsize=(10,5))
    x = np.linspace(grid[0],grid[-1],400)
    ax.plot(x,result['a']+result['b']/x,label='a + b / f')
    q = np.array([row['ticks_p05_p50_p95'] for row in result['controls']])
    ax.errorbar(grid,q[:,1],yerr=[q[:,1]-q[:,0],q[:,2]-q[:,1]],fmt='o',
                color='#bc5428',label='Median and P05–P95')
    ax.set(title='Fixed requests • 3 trials per frequency • background 800 MHz',
           xlabel='Requested frequency (MHz)',ylabel='ΔTSC (ticks / 1024 ADD)')
    ax.xaxis.set_major_locator(MultipleLocator(100))
    ax.legend()
    finish(fig,ax,out/'calibration.png')


def figures(out, label, k, run, result, rate, high, histogram, n, common_top):
    a,b,begin,s,e,t = run
    folder = out/label
    folder.mkdir(exist_ok=True)
    f = invert(t,result['a'],result['b'])
    x = (s+e)/2
    title = f'{a} → {b} MHz  |  background 800 MHz'
    limits = np.array([1300, high+200])
    bounds = result['a'] + result['b']/limits[::-1]
    if not (0 < bounds[0] < bounds[1]):
        bounds = np.percentile(t,[1,99])+[-50,50]
    for name,y,unit,ylim,dy in [
            ('frequency',f,'Estimated frequency (MHz)',limits,100),
            ('ticks',t,'ΔTSC (ticks)',bounds,100),
            ('duration',t*1000/rate,'Measured interval (ns)',bounds*1000/rate,50)]:
        for suffix,left,right,dx in [('',-200,2000,100),('-early',-50,150,10)]:
            fig,ax = plt.subplots(figsize=(12,5))
            visible = (x>=left)&(x<=right)
            clipped = int(np.sum(visible & (~np.isfinite(y)|(y<ylim[0])|(y>ylim[1]))))
            ax.axvspan(begin,0,color='#e9a847',alpha=.24,label='Request write')
            ax.axvline(0,color='#72381e',lw=1)
            ax.scatter(x[visible],y[visible],s=5,c='#006e75')
            ax.set(xlim=(left,right),ylim=ylim,xlabel='Time from request completion (µs)',ylabel=unit,
                   title=f'{title}  |  trial {k+1}/{n}  |  outside y-axis: {clipped}')
            ax.xaxis.set_major_locator(MultipleLocator(dx))
            ax.xaxis.set_minor_locator(MultipleLocator(dx/5))
            ax.yaxis.set_major_locator(MultipleLocator(dy))
            ax.yaxis.set_minor_locator(MultipleLocator(dy/5))
            ax.legend(loc='upper right')
            finish(fig,ax,folder/f'{name}-{k:03d}{suffix}.png')
    fig,ax = plt.subplots(figsize=(11,5))
    counts,edges,total = histogram
    ax.stairs(counts,edges,fill=True,color='#006e75')
    ax.set_ylim(.8,common_top)
    ax.set_yscale('log')
    if not counts.any():
        ax.text(.5,.5,'No finite estimates in range',transform=ax.transAxes,ha='center')
    ax.set(xlim=limits,xlabel='Estimated frequency (MHz)',
           ylabel='Samples per 5 MHz (log scale)',
           title=f'{title}  |  0–2 ms, all {n} trials  |  outside axis or undefined: {total-counts.sum()}')
    ax.xaxis.set_major_locator(MultipleLocator(100))
    ax.xaxis.set_minor_locator(MultipleLocator(20))
    finish(fig,ax,folder/'histogram.png')


def analyze(out, trial):
    meta = json.loads((out/'settings.json').read_text())
    env, n = meta['environment'], meta['trials']
    status = json.loads((out/'status.json').read_text())
    path = out/'capture.csv'
    require(status['restored'] and hashlib.sha256(path.read_bytes()).hexdigest()==status['capture_sha256'],
            'unverified restoration or changed capture')
    require(env['protocol']=='intel-tsc-v1' and n in (10,100) and 0<=trial<n and
            env['high'] in (2300000,2800000), 'bad protocol, trials or plot index')
    high = env['high']//1000
    grid = list(range(1500,high+1,100))
    require(env['controls']==[f*1000 for f in grid], 'incorrect control frequencies')
    rate,runs = read_capture(path,grid,n)
    result = calibration(grid,runs)
    result.update(tsc_mhz=rate, directions={})
    curve(out,grid,result)
    edges = np.arange(1300,high+201,5)
    hist,selected = {},{}
    with (out/'trials.csv').open('w',newline='') as tf, (out/'samples.csv').open('w',newline='') as sf:
        writer = csv.writer(tf)
        writer.writerow(['id','from_mhz','to_mhz','write_us','baseline_ok','post_samples',
                         'largest_gap_or_interval_us','quality_ok','tail_mhz'])
        sf.write('id,start_us,end_us,ticks,duration_ns,estimated_mhz\n')
        for i,run in enumerate(runs):
            a,b,begin,s,e,t = run
            f = invert(t,result['a'],result['b'])
            np.savetxt(sf,np.column_stack((np.full(len(s),i),s,e,t,t*1000/rate,f)),
                       fmt='%d,%.6f,%.6f,%d,%.6f,%.6f')
            pre = (s>=begin-150)&(e<=begin)
            post = (s>=0)&(e<=2000)
            tail = post&(s>=1800)
            baseline = bool(pre.sum()>=50 and abs(np.median(f[pre])-a)<=.05*a)
            gap = max(float(np.max(e-s)),float(np.max(s[1:]-e[:-1],initial=0)))
            quality = bool(baseline and s[0]<=begin-150 and e[-1]>=2000 and post.sum()>=500 and gap<=10)
            writer.writerow([i,a,b,begin*-1,int(baseline),post.sum(),gap,int(quality),
                             np.median(f[tail]) if tail.any() else ''])
            if a==b:
                result['calibration_ok'] &= quality
                continue
            label = f'{a}-to-{b}'
            d = result['directions'].setdefault(label,dict(trials=0,quality_trials=0))
            if d['trials']==trial:
                selected[label]=run
            d['trials']+=1
            d['quality_trials']+=int(quality)
            counts,_,total = hist.setdefault(label,(np.zeros(len(edges)-1,dtype=int),edges,0))
            counts += np.histogram(f[post],bins=edges)[0]
            hist[label]=(counts,edges,total+int(post.sum()))
    top = max(2,2*max(c.max() for c,_,_ in hist.values()))
    for label,run in selected.items():
        figures(out,label,trial,run,result,rate,high,hist[label],n,top)
    result['ready'] = (result['calibration_ok'] and result['controls_100mhz_resolved']
                       and all(d['quality_trials']>=.8*n for d in result['directions'].values()))
    text=json.dumps(result,indent=2,allow_nan=False)
    (out/'summary.json').write_text(text+'\n')
    print(text)


if __name__=='__main__' and sys.argv[1:]!=['--check']:
    analyze(Path(sys.argv[1]),int(sys.argv[2]))

#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Analyze the Intel response trace without fitting or rounding to a frequency grid."""
import csv
import hashlib
import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.ticker import MultipleLocator
import numpy as np

DURATION = 2_000_000


def require(ok, message):
    if not ok:
        raise ValueError(message)


def records(path, env, n):
    controls = env['controls']
    lo, hi = 1500000, env['high']
    plan = [(f, f) for f in controls]*3 + [(lo,hi),(hi,lo)]*n
    with path.open(newline='') as stream:
        reader = csv.reader(stream)
        def get(kind, size):
            row = next(reader, [])
            require(len(row) == size+1 and row[0] == kind, f'invalid {kind} at line {reader.line_num}')
            return tuple(map(int,row[1:]))
        for seq,(a,b) in enumerate(plan):
            i,start,target,initial,due,begin,done,np_,na = get('R',9)
            require((i,start,target)==(seq,a,b) and initial<due<=begin<=done<=due+1_000_000
                    and 2<=np_<=700 and 0<=na<=20000, 'request order or bounds')
            p = np.array([get('P',7) for _ in range(np_)], dtype=np.int64)
            adds = np.array([get('A',3) for _ in range(na)], dtype=np.int64).reshape(-1,3)
            require(np.all(np.diff(p[:,0])>0) and p[-1,0]>=done+DURATION and
                    np.all((p[:,6]==0)|(p[:,6]==1)), 'bad or incomplete PMU trace')
            require(np.all(adds[:,0]<adds[:,1]) and np.all(adds[:,2]>0)
                    and np.all(adds[1:,0]>=adds[:-1,1])
                    and np.all(adds[:,0]>=p[0,0]) and np.all(adds[:,1]<=p[-1,0]), 'bad ADD times')
            p[:,0] -= done
            adds[:,:2] -= done
            yield i,a,b,begin-done,p,adds
        require(next(reader,None) is None,'surplus records')


def windows(p, adds, step):
    # Counter timestamps are read midpoints. CPU time is a quality check only.
    t,cycles,thread,cost,en,run,ok = p.T
    dt,dc,exec_ns,de,dr = map(np.diff,(t,cycles,thread,en,run))
    valid = ((ok[:-1]==1)&(ok[1:]==1)&(dc>0)&(dt>=step*.75)&(dt<=step*1.25)
             &(exec_ns>=dt*.95)&(exec_ns<=dt*1.05)&(cost[:-1]<=step/5)&(cost[1:]<=step/5)
             &(de>=0)&(de==dr))
    freq = dc*1000/dt
    # Every raw ADD retains its own begin/end timestamps. No smoothing across windows.
    left = np.searchsorted(adds[:,0],t[:-1])
    right = np.searchsorted(adds[:,1],t[1:],side='right')
    ticks = np.array([np.median(adds[i:j,2]) if j>i else np.nan for i,j in zip(left,right)])
    return t[:-1],t[1:],freq,valid,ticks,np.maximum(0,right-left)


def series(a,b):
    return f'fixed-{a//1000}' if a==b else f'{a//1000}-to-{b//1000}'


def plot(out,label,k,begin,win,adds,limits):
    t,u,f,valid,_,_ = win
    folder = out/label
    folder.mkdir(exist_ok=True)
    for metric in ['frequency','ticks']:
        for zoom in [False,True]:
            fig,ax = plt.subplots(figsize=(12.4,5.5),layout='constrained')
            low,high=limits[metric]
            ax.set_ylim(low,high)
            if metric=='frequency':
                # Horizontal segments show the actual integration interval.
                ax.hlines(f[valid],t[valid]/1000,u[valid]/1000,color='#007b75',lw=2.2)
                ax.scatter((t[valid]+u[valid])/2000,f[valid],s=6,color='#007b75')
                ylabel='Effective frequency (MHz)'
                ax.yaxis.set_major_locator(MultipleLocator(100))
                ax.yaxis.set_minor_locator(MultipleLocator(50))
                hidden=int(np.sum(valid & ((f<low)|(f>high)) & (u>=-100000) & (t<=(150000 if zoom else DURATION))))
                if hidden:
                    ax.text(.99,.02,f'{hidden} points outside plot; retained in windows.csv',
                            transform=ax.transAxes,ha='right',fontsize=9)
            else:
                xx=adds[:,:2].mean(axis=1)/1000
                yy=adds[:,2]
                if len(yy):
                    keep=(yy>=low)&(yy<=high)
                    ax.scatter(xx[keep],yy[keep],s=7,alpha=.7,color='#375fa0',edgecolors='none')
                    hidden=int(np.sum(~keep & (xx>=-100) & (xx<=(150 if zoom else 2000))))
                    if hidden:
                        ax.text(.99,.02,f'{hidden} outliers outside plot; retained in capture.csv',
                                transform=ax.transAxes,ha='right',fontsize=9)
                ylabel='Raw ΔTSC (ticks / 1024 dependent ADDs)'
            ax.axvspan(begin/1000,0,color='#f3ab49',alpha=.35)
            ax.axvline(0,color='#9d4700',ls='--',lw=1)
            ax.set(xlim=(-100,150 if zoom else 2000),xlabel='Time from write completion (µs)',
                   ylabel=ylabel,title=f'{label} MHz   /   trial {k}   /   write duration {-begin/1000:.2f} µs')
            ax.set_axisbelow(True)
            ax.grid(alpha=.26)
            ax.tick_params(labelsize=9)
            ax.xaxis.set_major_locator(MultipleLocator(10 if zoom else 100))
            ax.xaxis.set_minor_locator(MultipleLocator(2 if zoom else 20))
            fig.savefig(folder/f'{metric}-{k:03d}{"-early" if zoom else ""}.png',dpi=150)
            plt.close(fig)


def heatmap(out,label,rows,step,limits):
    for name,idx,ylabel in [('frequency',0,'MHz'),('ticks',1,'Median ΔTSC (ticks)')]:
        data=np.array([r[idx] for r in rows])
        fig,ax=plt.subplots(figsize=(11.6,4.7),layout='constrained')
        lo,hi=limits[name]
        opt=dict(vmin=lo,vmax=hi)
        im=ax.imshow(data,interpolation='nearest',aspect='auto',cmap='viridis',
                     extent=[0,2000,len(rows)-.5,-.5],**opt)
        fig.colorbar(im,ax=ax,label=ylabel,extend='both')
        ax.set(title=f'{label} MHz   /   n={len(rows)}   /   {step//1000} µs bins   /   white = missing',
               xlabel='Time from write completion (µs)',ylabel='Trial')
        ax.xaxis.set_major_locator(MultipleLocator(100))
        ax.tick_params(labelsize=9)
        fig.savefig(out/label/f'{name}-trials.png',dpi=150)
        plt.close(fig)


def analyze(out, trial):
    meta=json.loads((out/'settings.json').read_text())
    env,n=meta['environment'],meta['trials']
    require(env['protocol']=='intel-response-v1' and 0<=trial<n and n in (10,100),'invalid trial or mode')
    status=json.loads((out/'status.json').read_text())
    path=out/'capture.csv'
    require(status['restored'] and status['capture_sha256']==hashlib.sha256(path.read_bytes()).hexdigest(),
            'unverified restoration or changed capture')
    step=env['window_us']*1000
    require(step in (5000,10000),'window size')
    count=DURATION//step
    groups={}
    controls={}
    selected=[]
    with (out/'windows.csv').open('w',newline='') as wf, (out/'trials.csv').open('w',newline='') as tf:
        w=csv.writer(wf)
        w.writerow('condition,trial,begin_ns,end_ns,pmu_valid,effective_mhz,add_count,median_ticks'.split(','))
        tr=csv.writer(tf)
        tr.writerow('id,condition,trial,write_ns,baseline_ok,valid_post_windows,coverage,quality_ok,tail_mhz'.split(','))
        for i,a,b,begin,p,adds in records(path,env,n):
            win=windows(p,adds,step)
            t,u,f,v,ticks,na=win
            key=series(a,b)
            rows=groups.setdefault(key,[])
            k=len(rows)
            for j in range(len(t)):
                w.writerow((key,k,t[j],u[j],int(v[j]),round(f[j],4) if v[j] else '',
                            na[j],ticks[j] if na[j] else ''))
            pre=v&(u<=begin)&(t>=begin-150000)
            baseline=bool(pre.sum()>=5 and abs(np.median(f[pre])-a/1000)<=a/1000*.05)
            post=v&(t>=0)&(u<=DURATION)&(na>0)
            coverage=float((u-t)[post].sum()/DURATION)
            quality=bool(baseline and coverage>=.90)
            tail=post&(t>=1800000)
            tr.writerow((i,key,k,-begin,int(baseline),post.sum(),coverage,int(quality),
                         np.median(f[tail]) if tail.any() else ''))
            if a==b:
                controls.setdefault(key,[]).append((f[post],ticks[post]))
            if k==(0 if a==b else trial):
                selected.append((key,k,begin,win,adds))
            # Bin by the actual window midpoint. Never interpolate missing intervals.
            bins=((t+u)//(2*step))[post]
            arrays=[]
            for values in [f,ticks]:
                sums=np.bincount(bins,weights=values[post],minlength=count)
                sizes=np.bincount(bins,minlength=count)
                arrays.append(np.divide(sums,sizes,out=np.full(count,np.nan),where=sizes>0))
            rows.append((*arrays,quality))
    # Keep identical axes and color scales across directions and fixed controls.
    # Use all trials to set a robust tick range. Raw observations stay untouched.
    tick_data = np.concatenate([r[1] for rows in groups.values() for r in rows])
    tick_data = tick_data[np.isfinite(tick_data)]
    if not tick_data.size:
        tick_data = np.concatenate([item[-1][:,2] for item in selected])
    require(tick_data.size>0, 'no ADD observations')
    low,high=np.percentile(tick_data,[.1,99.9])
    pad=max(50, (high-low)*.18)
    limits={'ticks':(max(0,low-pad),high+pad), 'frequency':(1200,env['high']/1000+300)}
    for item in selected:
        plot(out,*item,limits)
    summary={'conditions':{},'ready':True}
    for key,rows in groups.items():
        good=sum(r[2] for r in rows)
        st={'trials':len(rows),'quality_trials':good}
        if key in controls:
            target=int(key.split('-')[1])
            freq,tsc=[np.concatenate(v) for v in zip(*controls[key])]
            band=float(np.mean(abs(freq-target)<=.05*target)) if freq.size else 0.
            st.update(in_band_fraction=band,frequency_mhz_p05_p50_p95=np.percentile(freq,[5,50,95]).tolist() if freq.size else [],
                      ticks_p05_p50_p95=np.percentile(tsc,[5,50,95]).tolist() if freq.size else [])
            st['pass']=good==len(rows) and band>=.95
        else:
            st['pass']=good>=.8*len(rows)
            heatmap(out,key,rows,step,limits)
        summary['conditions'][key]=st
        summary['ready'] &= st['pass']
    c=summary['conditions']
    def separated(name,reverse):
        low,high=[c[f'fixed-{x}'][name] for x in (2000,2100)]
        if reverse:low,high=high,low
        return bool(low and high and low[2]<high[0])
    summary['controls_100mhz_resolved'] = (separated('frequency_mhz_p05_p50_p95',False)
                                          and separated('ticks_p05_p50_p95',True))
    (out/'summary.json').write_text(json.dumps(summary,indent=2,allow_nan=False)+'\n')
    print(json.dumps(summary,indent=2))


if __name__=='__main__' and sys.argv[1:]!=['--check']:
    analyze(Path(sys.argv[1]),int(sys.argv[2]))

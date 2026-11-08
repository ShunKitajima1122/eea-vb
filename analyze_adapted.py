#!/usr/bin/env python3
"""Validate complete v9 pilots; keep zero-accepted results as failures.
Exit 2 means complete/recovered but no author-filter samples; 1 means bad data.
"""
import csv
import math
import runpy
import statistics
import sys
from collections import Counter
from pathlib import Path


def read_csv(path):
    with path.open(encoding='utf-8-sig') as f:
        return list(csv.DictReader(line for line in f if not line.startswith('#')))


def analyze(directory, ticks, strategy, start, target, *, fixed_path=False):
    method="fixed_path_v1" if fixed_path else "adapted_v9"
    calibration_frequencies=("1500000","2800000") if fixed_path else (start,target)
    out=Path(directory)
    # A failed re-analysis must not leave a previous "complete" status current.
    (out/'analysis-status.txt').write_text(f'state=failed\nmethod={method}\npaper_equivalent=0\n',encoding='utf-8')
    ticks=float(ticks)
    if not math.isfinite(ticks) or ticks<=0 or strategy not in ('iqr-stable','wait-5ms'):
        raise ValueError('invalid conversion/strategy')
    if (not fixed_path and {start,target}!={'1500000','2800000'}) or (fixed_path and (start,target)!=('2800000','2800000')):raise ValueError('invalid directed pair')
    support=runpy.run_path(str(Path(__file__).with_name('summarize_settling.py')))
    overlap=support['overlap']
    probe=read_csv(out/'probe.csv');trials=read_csv(out/'trials.csv')
    if len(probe)!=566 or len(trials)!=100:raise ValueError('incomplete pilot rows')
    counts={'startup-reference':2,'reference':2,'calibration-block':200,'control':60,
            'control-frequency':2,'baseline':100,'target-validation':100,'return-validation':100}
    if Counter(r['kind'] for r in probe)!=counts:raise ValueError('invalid probe phases')
    for rows,size,label in ((probe,24,'probe'),(trials,41,'trial')):
        for r in rows:
            if len(r)!=size or None in r or any(v is None for v in r.values()):raise ValueError(f'malformed {label} CSV')
            for key,val in r.items():
                if key!='kind' and not math.isfinite(float(val)):raise ValueError('nonfinite value')
    for r in probe:
        if int(r['sample_count'])>0 and (float(r['sd_ticks'])<0 or not 0<=int(r['ci_low'])<=float(r['mean_ticks'])<=int(r['ci_high'])):
            raise ValueError('invalid sample statistics')
    refs={r['requested_khz']:r for r in probe if r['kind']=='reference'}
    if set(refs)!={'1500000','2800000'}:raise ValueError('missing/duplicate references')
    if any(int(r['ci_low'])<=0 or int(r['ci_low'])>int(r['ci_high']) or int(r['sample_count'])!=10000 for r in refs.values()):
        raise ValueError('invalid calibration')
    if overlap(refs["1500000"],refs["2800000"]):raise ValueError('inseparable reference CIs')
    for kind,n in (('startup-reference',1),('calibration-block',100),('control',30)):
        for khz in calibration_frequencies:
            g=[r for r in probe if r['kind']==kind and r['requested_khz']==khz]
            if len(g)!=n:raise ValueError('missing calibration/control phase')
            if n>1 and {int(r['trial']) for r in g}!=set(range(n)):raise ValueError('duplicate calibration/control index')
            if kind=='startup-reference' and any(int(r['sample_count'])!=10000 for r in g):raise ValueError('invalid startup sample count')
            if kind=='calibration-block' and any(int(r['sample_count'])!=100 for r in g):raise ValueError('invalid calibration block count')
    for kind in ('control','baseline','target-validation','return-validation'):
        for r in (x for x in probe if x['kind']==kind):
            ref=refs.get(r['requested_khz'])
            if ref is None or int(r['sample_count'])!=100 or int(r['ci_overlap'])!=int(overlap(r,ref)):
                raise ValueError('invalid validation block')
            if (r['ref_low'],r['ref_high'])!=(ref['ci_low'],ref['ci_high']):raise ValueError('wrong comparison reference')
    for r in (x for x in probe if x['kind']=='control-frequency'):
        if r['cycles_valid']!='1' or int(r['cycles'])<=0 or int(r['wall_ns'])<5000000 or not .9<=float(r['thread_cpu_fraction'])<=1.05:
            raise ValueError('invalid 5-ms control frequency probe')
    if Counter(r['requested_khz'] for r in probe if r['kind']=='control-frequency')!={'1500000':1,'2800000':1}:
        raise ValueError('missing control frequency')
    raw_stats=support['validate_calibration'](probe,out/'calibration-samples.csv')
    q1,q3=raw_stats[('reference',int(start))][1:3]
    tq1,tq3=raw_stats[('reference',int(target))][1:3]
    if [int(t['trial']) for t in trials]!=list(range(100)):raise ValueError('trial ordering/duplicates')
    with (out/'raw.txt').open() as f:
        raw=[list(map(int,p)) for line in f if len(p:=line.split())==3 and all(x.isdecimal() for x in p)]
    if len(raw)!=100:raise ValueError('incomplete raw latency rows')
    last_stamp=stamp0=int(trials[0]['timestamp_ticks'])
    target_failed=return_failed=0
    for i,t in enumerate(trials):
        if int(t['timestamp_ticks'])<=0 or (i and int(t['timestamp_ticks'])<=int(trials[i-1]['timestamp_ticks'])):
            raise ValueError('non-increasing TSC timestamps')
        phases={}
        for kind in ('baseline','target-validation','return-validation'):
            selected=[r for r in probe if r['kind']==kind and int(r['trial'])==i]
            if len(selected)!=1:raise ValueError('missing/duplicate per-trial validation')
            r=selected[0];phases[kind]=r
            if r['requested_khz']!=(target if kind=='target-validation' else start):raise ValueError('wrong phase frequency')
            prefix={'baseline':'baseline','target-validation':'target','return-validation':'return'}[kind]
            for field,pfield in (('mean','mean_ticks'),('sd','sd_ticks'),('low','ci_low'),('high','ci_high')):
                if not math.isclose(float(t[prefix+'_'+field]),float(r[pfield]),abs_tol=.000001,rel_tol=0):
                    raise ValueError('trial/probe validation disagreement')
        target_ok=overlap(phases['target-validation'],refs[target]);return_ok=overlap(phases['return-validation'],refs[start])
        target_failed+=not target_ok;return_failed+=not return_ok
        reason=(0 if target_ok else 2)|(0 if return_ok else 4)
        if int(t['reason_mask'])!=reason or int(t['accepted'])!=int(not reason):raise ValueError('acceptance/reason mismatch')
        if not 0<int(t['return_elapsed_ns'])<=100000000 or not 0<=int(t['random_wait_us'])<10000:
            raise ValueError('return deadline/random wait violation')
        if int(t['long_ticks'])<int(t['short_ticks']) or int(t['short_ticks'])<=0:raise ValueError('invalid latency candidate')
        if strategy=='wait-5ms':
            if int(t['guard_checks']) or int(t['guard_streak']) or int(t['guard_ci_failed']) or int(t['guard_mean_failed']) or int(t['post_detection_ns'])<5000000:
                raise ValueError('invalid fixed 5-ms recovery')
        else:
            if int(t['guard_checks'])<3 or int(t['guard_streak'])!=3 or int(t['post_detection_ns'])<200000:
                raise ValueError('missing sustained-return evidence')
            if any(not 0<=int(t[key])<=int(t['guard_checks'])-3 for key in ('guard_ci_failed','guard_mean_failed')):
                raise ValueError('invalid guard rejection counts')
            for j in (1,2,3):
                guard={'ci_low':t[f'guard{j}_low'],'ci_high':t[f'guard{j}_high']}
                if (not 0<int(guard['ci_low'])<=float(t[f'guard{j}_mean'])<=int(guard['ci_high'])
                        or float(t[f'guard{j}_sd'])<0 or not q1<=float(t[f'guard{j}_mean'])<=q3 or not overlap(guard,refs[start])):
                    raise ValueError('invalid guard mean/CI')
        valid=not reason
        if not tq1<=int(t['target_first_ticks'])<=tq3 or int(t['target_first_ticks'])!=int(phases['target-validation']['first_ticks']):
            raise ValueError('invalid target detection evidence')
        low,high=(q1,q3) if strategy=='iqr-stable' else (math.ceil(int(refs[start]['ci_low'])*.95),math.floor(int(refs[start]['ci_high'])*1.05))
        if not low<=int(t['return_first_ticks'])<=high:raise ValueError('invalid return detection evidence')
        if valid:last_stamp=int(t['timestamp_ticks'])
        expected=[int(t['long_ticks']) if valid else 0,last_stamp-stamp0,int(t['short_ticks']) if valid else 0]
        if raw[i]!=expected:raise ValueError('raw/trace latency disagreement')
    records=[]
    for i,t in enumerate(trials):
        valid=int(t['accepted'])
        records.append((i,raw[i][0]/ticks,raw[i][1]/ticks,raw[i][2]/ticks,valid,
                        int(valid and i<99 and int(trials[i+1]['accepted'])),
                        int(valid and (i==0 or int(trials[i-1]['accepted'])))))
    with (out/'converted.csv').open('w',newline='') as f:
        w=csv.writer(f);w.writerow(('trial','long_us','timestamp_us','short_us','raw_valid','author_filter','paper_next_filter'));w.writerows(records)
    with (out/'summary.csv').open('w',newline='') as f:
        w=csv.writer(f);w.writerow(('filter','completed_rows','accepted','min_us','mean_us','max_us'))
        for col,name in ((4,'raw_valid'),(5,'author_shift_minus_1'),(6,'paper_invalid_and_next')):
            values=[r[3] for r in records if r[col]]
            w.writerow((name,100,len(values),min(values) if values else '',statistics.mean(values) if values else '',max(values) if values else ''))
    for col,name in ((5,'histogram-25us.csv'),(6,'histogram-paper-25us.csv')):
        bins=Counter(int(r[3]/25)*25 for r in records if r[col])
        with (out/name).open('w',newline='') as f:
            w=csv.writer(f);w.writerow(('bin_start_us','bin_end_us','count'))
            w.writerows((b,b+25,n) for b,n in sorted(bins.items()))
    accepted=sum(r[4] for r in records);author=sum(r[5] for r in records)
    state='complete' if author else 'no_samples'
    (out/'analysis-status.txt').write_text(f'state={state}\nmethod={method}\nstrategy={strategy}\npaper_equivalent=0\ncompleted_trials=100\nraw_accepted={accepted}\nauthor_accepted={author}\n',encoding='utf-8')
    print(f'ADAPTED_RESULT strategy={strategy} start_khz={start} target_khz={target} completed=100 raw_accepted={accepted} author_accepted={author} target_ci_failed={target_failed} return_ci_failed={return_failed} paper_equivalent=0')
    for khz in calibration_frequencies:
        g=[r for r in probe if r['kind']=='control' and r['requested_khz']==khz]
        print(f'CONTROL khz={khz} CI_matching={sum(int(r["ci_overlap"]) for r in g)}/30 mean_median={statistics.median(float(r["mean_ticks"]) for r in g):.6f}')
    if fixed_path: print('FIXED_PATH diagnostic_only=1 latency_validated=0; candidate timing is NOT frequency-transition latency')
    print('Recovery timing and validation overhead are outside each target latency. This adapted method differs from author ftalat.')
    return 0 if author else 2


if __name__=='__main__':
    try:
        if len(sys.argv)!=6:raise ValueError('Usage: analyze_adapted.py DIRECTORY TSC_TICKS_PER_US STRATEGY START_KHZ TARGET_KHZ')
        sys.exit(analyze(*sys.argv[1:]))
    except (OSError,ValueError,KeyError,OverflowError,statistics.StatisticsError) as exc:
        print(f'ADAPTED_ANALYSIS_ERROR: {exc}',file=sys.stderr);sys.exit(1)

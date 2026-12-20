#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Unprivileged CPU rail sampling, separate from the CPU2 measurement process."""
import csv
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

HWMON = Path('/sys/class/hwmon')
PERIOD_NS = 1_000_000
RAW = ('read_begin_ns', 'read_end_ns', 'millivolts', 'error')


def sampler_cpu(allowed, sibling):
    candidates = allowed - {2, sibling}
    if not candidates:
        raise ValueError('no voltage sampler CPU outside the measured core')
    return max(candidates)

def optional(path):
    try:
        return path.read_text().strip()
    except OSError:
        return ''


def channels(root):
    for path in sorted(root.glob('hwmon*/in*_input')):
        if not re.fullmatch('hwmon[0-9]+/in[0-9]+_input', str(path.relative_to(root))):
            continue
        device = path.parent
        label = optional(path.with_name(path.name.replace('_input', '_label')))
        chip = optional(device/'name')
        key = re.sub('[^a-z0-9]', '', label.lower())
        # A bare in0_input is not evidence that this is a CPU supply.
        cpu = key in ('cpuvcore','cpu0vcore','cpu1vcore','vddcrcpu','vddcrcore','vddcpu')
        if chip in ('zenpower','k10temp') or chip.startswith(('nct','it87','w83')):
            cpu |= key in ('vcore','svi2core','svi3core')
        if chip in ('amdgpu','nouveau') or '/drm/' in str(path.resolve()):
            cpu = False
        yield dict(path=str(path), device=str(device.resolve()), chip=chip, label=label,
                   cpu_candidate=cpu, update_interval_ms=optional(device/'update_interval'),
                   update_interval_us=optional(device/'update_interval_us'))


def read_mv(fd):
    mv = int(os.pread(fd, 64, 0))
    if not 0 < mv <= 2000:
        raise ValueError('unexpected CPU rail mV')
    return mv


def discover(root, choice):
    entries = list(channels(root))
    automatic = choice in ('auto','required')
    for entry in entries:
        print('Voltage channel:', json.dumps(entry), file=sys.stderr)
    matches = [e for e in entries if (e['cpu_candidate'] if automatic else e['path']==choice)]
    reason = f'expected one CPU rail, found {len(matches)}'
    if len(matches)==1:
        source = matches[0]
        try:
            with open(source['path'], 'rb', buffering=0) as stream:
                read_mv(stream.fileno())
        except (ValueError, OSError) as error:
            reason = str(error)
        else:
            interval = source['update_interval_us']
            if not interval and source['update_interval_ms'].isdigit():
                interval = str(int(source['update_interval_ms'])*1000)
            if not interval.isdigit() or int(interval)==0:
                print('WARNING: unknown sensor update interval', file=sys.stderr)
            elif int(interval)>=30000:
                print('WARNING: sensor update interval >= 30 ms', file=sys.stderr)
            return dict(source, state='enabled', required=choice!='auto', period_ns=PERIOD_NS,
                        declared_interval_us=int(interval) if interval.isdigit() and int(interval)>0 else None,
                        clock='CLOCK_MONOTONIC_RAW', unit='mV')
    if choice!='auto':
        raise ValueError(reason)
    print('WARNING: CPU voltage unavailable:', reason, file=sys.stderr)
    return dict(state='unavailable', reason=reason, required=False)


def now():
    return time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW)


def capture(folder, command):
    source = json.loads((folder/'voltage-source.json').read_text())
    if source['state']=='unavailable':
        os.execvp(command[0], command)
    path = source['path']
    if discover(HWMON, path) != dict(source, required=True):
        raise ValueError('voltage source changed since preflight')
    settings = folder/'settings.txt'
    config = dict(line.split('=',1) for line in settings.read_text().splitlines()) if settings.is_file() else {}
    if config.get('smt')=='on' and 'cpu2_sibling' not in config:
        raise ValueError('missing CPU2 sibling information')
    sibling = int(config.get('cpu2_sibling', '-1'))
    cpu = sampler_cpu(os.sched_getaffinity(0), sibling)
    print(f'VOLTAGE cpu={cpu} path={path} period_ns={PERIOD_NS}', file=sys.stderr)
    data = []
    with open(path,'rb',buffering=0) as stream:
        # Spawn the existing guardian with the caller's original affinity.
        # Only the separate sampler is pinned here. No sensor I/O on CPU2.
        with subprocess.Popen(command) as child:
            os.sched_setaffinity(0,{cpu})
            limit = now()+125_000_000_000
            while child.poll() is None and now()<limit and len(data)<125000:
                start = now()
                try:
                    value, error = read_mv(stream.fileno()), ''
                except (ValueError,OSError) as exc:
                    value, error = '', type(exc).__name__
                end = now()
                data.append((start,end,value,error))
                time.sleep(max(0, PERIOD_NS-(end-start))/1e9)
            rc = child.wait()
    with (folder/'voltage-raw.csv').open('x',newline='') as out:
        writer = csv.writer(out)
        writer.writerow(RAW)
        writer.writerows(data)
    return rc


def save(folder, name, keys, rows):
    with (folder/name).open('w',newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=keys)
        writer.writeheader()
        writer.writerows(rows)


def analyze(folder, write=True):
    """Align only reads fully inside the baseline or the post-request window."""
    source = json.loads((folder/'voltage-source.json').read_text())
    status = folder/'voltage-status.json'
    if source['state']=='unavailable':
        if write:
            status.write_text(json.dumps(source)+'\n')
        return []
    samples = []
    errors = 0
    previous = 0
    with (folder/'voltage-raw.csv').open() as stream:
        reader = csv.reader(stream)
        if next(reader,None)!=list(RAW):
            raise ValueError('unexpected voltage header')
        for begin,end,mv,error in reader:
            a,b = int(begin),int(end)
            if a<=0 or not previous<=a<=b:
                raise ValueError('invalid voltage read time')
            previous = b
            if error:
                errors += 1
                continue
            if not 0<int(mv)<=2000:
                raise ValueError('invalid voltage sample')
            samples.append((a,b,int(mv)))
    config = folder/'settings.txt'
    methods = {'method=amd_trace_v3','method=intel_trace_v1'}
    duration_us = 30000 if config.exists() and methods.intersection(config.read_text().splitlines()) else 20000
    windows = []
    with (folder/'probe.csv').open() as stream:
        for row in csv.DictReader(stream):
            if row['block']=='-5':
                windows.append((int(row['trial']),int(row['write_begin_ns']),int(row['write_done_ns'])))
    points, summaries = [], []
    for trial,before,zero in windows:
        post = []
        for a,b,mv in samples:
            if a < zero-5_000_000 or b>zero+duration_us*1000 or (a<zero and b>before):
                continue
            mid = ((a-zero)+(b-zero))/2000
            points.append(dict(trial=trial,write_done_ns=zero,begin_us=(a-zero)/1000,
                               end_us=(b-zero)/1000,mid_us=mid,millivolts=mv))
            if a>=zero:
                post.append((mid,mv))
        times = [t for t,_ in post]
        values = {v for _,v in post}
        edges = [0,*times,duration_us]
        summaries.append(dict(trial=trial,post_reads=len(post),distinct_mv=len(values),
                              first_us=times[0] if times else '',last_us=times[-1] if times else '',
                              max_gap_us=max(b-a for a,b in zip(edges,edges[1:]))))
    if not windows:
        raise ValueError('no voltage alignment timestamps')
    if write:
        save(folder,'trace-voltage.csv','trial write_done_ns begin_us end_us mid_us millivolts'.split(),points)
        save(folder,'voltage-trials.csv',list(summaries[0]),summaries)
    missing = [r['trial'] for r in summaries if not r['post_reads']]
    state = 'partial' if missing or errors else 'recorded'
    interval = source.get('declared_interval_us')
    warnings = []
    if not interval:
        warnings.append('sensor update interval unknown')
    elif interval >= duration_us:
        warnings.append(f'sensor update interval >= {duration_us//1000} ms')
    elif interval >= 1000:
        warnings.append('sensor update interval >= 1 ms')
    if any(r['post_reads'] < 2 or r['max_gap_us'] > 2000 for r in summaries):
        warnings.append('sparse reads or gap > 2 ms')
    if not any(r['distinct_mv']>1 for r in summaries):
        warnings.append('no within-trial voltage change observed')
    result = dict(state=state,read_errors=errors,missing_trials=missing,
                  declared_interval_us=interval, warnings=warnings,
                  trials_with_change=sum(r['distinct_mv']>1 for r in summaries))
    if write:
        status.write_text(json.dumps(result)+'\n')
    print('Voltage:',result,file=sys.stderr)
    if source['required'] and state!='recorded':
        raise ValueError('incomplete voltage capture; inspect voltage-status.json')
    return points


def plot_voltage(folder, dest, plt, save_figure, settings):
    points = analyze(folder)
    if not points:
        return
    source = json.loads((folder/'voltage-source.json').read_text())
    start,target = (int(settings[key])/1000 for key in ('start_khz','target_khz'))
    fig, ax = plt.subplots(figsize=(11,5),layout='constrained')
    for first,color,label in ((False,'#9ab5c4','Other trials'),(True,'#c65119','Trial 0')):
        group = [r for r in points if (r['trial']==0)==first]
        ax.scatter([r['mid_us']/1000 for r in group],[r['millivolts'] for r in group],
                   color=color,s=20,label=label)
    ax.axvline(0,color='#627488',lw=1)
    end_ms = 30 if settings.get('method') in ('amd_trace_v3','intel_trace_v1') else 20
    ax.set_xticks(range(-5,end_ms+1))
    ax.set(xlim=(-5,end_ms),xlabel='Time from request write completion (ms)',ylabel='Sensor voltage (mV)')
    ax.ticklabel_format(axis='y',style='plain',useOffset=False)
    label = source['label'] or Path(source['path']).name
    n = int(settings.get('trials',10))
    ax.set_title(f"{start:.7g} → {target:.7g} MHz    |    {source['chip']} {label}    |    n = {n}    |    hwmon read times")
    ax.legend(loc='upper center',bbox_to_anchor=(.5,-.15),ncols=2)
    save_figure(fig,dest,'trace-voltage',plt)


if __name__=='__main__':
    if os.geteuid()==0:
        sys.exit('Run the voltage reader without sudo')
    action,*args = sys.argv[1:]
    if action=='source':
        print(json.dumps(discover(HWMON,os.getenv('EPYC_VOLTAGE','auto')),sort_keys=True))
    elif action=='capture':
        sys.exit(capture(Path(args[0]),args[1:]))
    elif action in ('analyze','verify'):
        analyze(Path(args[0]), write=action=='analyze')
    else:
        sys.exit('expected source, capture, verify or analyze')

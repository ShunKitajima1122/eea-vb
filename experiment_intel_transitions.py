#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Intel passive CPUFreq discovery, moving-window latency and 30 ms traces."""
import argparse
import csv
import hashlib
from itertools import permutations
import json
import math
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
BUILD = ROOT/'build'
SYS = Path('/sys/devices/system/cpu')
common = runpy.run_path(str(ROOT/'experiment_intel_periodic.py'))
grid = runpy.run_path(str(ROOT/'grid_sweep.py'))
plot = grid['plot']
voltage = runpy.run_path(str(ROOT/'voltage_trace.py'))
HELPER = common['HELPER']
DRIVER = 'intel_cpufreq'
STEP_KHZ = 100000
METHODS = {'latency': 'intel_latency_v1', '30ms': 'intel_trace_v1'}
BINARIES = ('intel_scan','intel_latency','intel_trace30','tsc_calibrate')


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path, obj):
    path.write_text(json.dumps(obj, sort_keys=True, indent=2, allow_nan=False)+'\n')


def load(path):
    return json.loads(path.read_text())


def settings(folder, **items):
    (folder/'settings.txt').write_text(''.join(f'{key}={value}\n' for key,value in items.items()))


def policy_config(path):
    cfg = {key:(path/key).read_text().strip() for key in (
        'scaling_driver','scaling_governor','scaling_available_governors','related_cpus',
        'affected_cpus','cpuinfo_min_freq','scaling_min_freq','scaling_max_freq')}
    require(cfg['scaling_driver']==DRIVER, f'{path.name} requires intel_cpufreq')
    require('userspace' in cfg['scaling_available_governors'].split(), f'{path.name} needs userspace')
    require((path/'scaling_setspeed').is_file(), f'{path.name} needs scaling_setspeed')
    if cfg['scaling_governor']=='userspace':
        cfg['scaling_setspeed'] = int((path/'scaling_setspeed').read_text())
    table = path/'scaling_available_frequencies'
    cfg['table'] = sorted(set(map(int,table.read_text().split()))) if table.exists() else []
    low,high = int(cfg['scaling_min_freq']),int(cfg['scaling_max_freq'])
    available = [f for f in cfg['table'] if low<=f<=high]
    require(0<low<=high and (not cfg['table'] or available), f'{path.name} lacks a usable minimum')
    cfg['baseline_khz'] = min(available) if available else low
    return cfg


def read_base_frequency(policy):
    try:
        value = (policy/'base_frequency').read_text().strip()
    except (OSError, UnicodeError):
        return None
    if not re.fullmatch(r'[0-9]+',value):
        return None
    return int(value) or None


def snapshot():
    info = runpy.run_path(str(ROOT/'cpu_identity.py'))['identify'](2,'intel-transition')
    siblings = common['cpu_list']((SYS/'cpu2/topology/thread_siblings_list').read_text().strip())
    allowed = os.sched_getaffinity(0)
    online = (SYS/'online').read_text().strip()
    active = common['cpu_list'](online)
    require(2 in active & allowed and 2 in siblings and len(siblings)<=2 and (active & allowed)-siblings,
            'need CPU2 and an allowed controller on a separate physical core')
    for sibling in siblings:
        group = (SYS/f'cpu{sibling}/topology/thread_siblings_list').read_text().strip()
        require(common['cpu_list'](group)==siblings,'asymmetric SMT topology')
    target = (SYS/'cpu2/cpufreq').resolve(strict=True)
    require(target.parent==SYS/'cpufreq' and re.fullmatch('policy[0-9]+',target.name), 'invalid CPU2 policy')
    policies = {}
    covered = set()
    for p in sorted((SYS/'cpufreq').glob('policy*')):
        if not (p/'affected_cpus').read_text().strip():
            continue
        cfg = policy_config(p)
        members = common['cpu_list'](cfg['affected_cpus'])
        require(len(members)==1 and cfg['related_cpus']==cfg['affected_cpus'] and
                not covered & members, f'{p.name} needs a single independent CPU')
        covered.update(members)
        policies[p.name] = cfg
    require(target.name in policies and policies[target.name]['affected_cpus']=='2' and
            covered==active, 'invalid online policy coverage')
    policies[target.name]['base_frequency'] = read_base_frequency(target)
    limits = {name:(SYS/'intel_pstate'/name).read_text().strip()
              for name in ('no_turbo','min_perf_pct','max_perf_pct')
              if (SYS/'intel_pstate'/name).is_file()}
    require(limits.get('no_turbo') in ('0','1'), 'Intel intel_pstate/no_turbo is required')
    return dict(cpu=2, identity=info, target=target.name, policies=policies, scope='all',
                intel_limits=limits,
                online=online, siblings=sorted(siblings), affinity=sorted(allowed),
                controller=min((active & allowed)-siblings), kernel=os.uname().release,
                boot=digest(Path('/proc/sys/kernel/random/boot_id')), source=digest(ROOT/'SHA256SUMS'))


def search_limit(cfg, fallback):
    cap = cfg['base_frequency']
    source = 'base_frequency'
    if cap is None:
        require(fallback and re.fullmatch(r'[0-9]+',fallback) and 100000 < int(fallback) < 10000000,
                'CPU2 base_frequency unavailable. Set --fallback-max-khz to the manual upper '
                'limit in kHz (above 100000 and below 10000000) and repeat --check.')
        cap = int(fallback)
        source = 'manual'
    return dict(source=source, khz=cap, effective_khz=min(cap,int(cfg['scaling_max_freq'])))


def candidates(cfg, limit):
    lo = max(int(cfg[k]) for k in ('cpuinfo_min_freq','scaling_min_freq'))
    hi = limit['effective_khz']
    require(100000 < lo < hi < 10000000, 'invalid or unsupported CPU2 frequency limits')
    first = ((lo+STEP_KHZ-1)//STEP_KHZ)*STEP_KHZ
    values = [f for f in range(first,hi+1,STEP_KHZ) if not cfg['table'] or f in cfg['table']]
    require(len(values)>=3 and values[-1]-values[0]>=4*STEP_KHZ,
            'insufficient 100 MHz candidates for three separate frequency bands')
    return values


def middle(values, low, high):
    # Round half up, including midpoints such as 2050 MHz (not ties to even).
    mid = ((low+high+STEP_KHZ)//(2*STEP_KHZ))*STEP_KHZ
    require(low+STEP_KHZ < mid < high-STEP_KHZ,
            'measured endpoints too close for three separate frequency bands')
    require(mid in values, f'rounded midpoint {mid} kHz unavailable in the frequency table')
    return mid


def scan_result(folder, ordered):
    """Replay the search order and recompute every PMU decision from raw counters."""
    with (folder/'scan.csv').open() as stream:
        rows = list(csv.DictReader(stream))
    require(rows and len(rows)%3==0 and len(rows)<=3*len(ordered), 'invalid scan length')
    for i in range(len(rows)//3):
        f = ordered[i]
        hits = 0
        for j,r in enumerate(rows[i*3:i*3+3]):
            dc,dt,wall = (int(r[k]) for k in ('cycles','thread_ns','wall_ns'))
            require(int(r['khz'])==f and int(r['window'])==j and dc>0 and
                    wall>=5000000 and .9*wall<=dt<=wall, 'incomplete or inconsistent PMU scan')
            mhz,limit = 1000.*dc/dt,min(75.,f*.00005)
            hit = abs(mhz-f/1000.)<=limit
            require(math.isclose(mhz,float(r['pmu_mhz'])) and math.isclose(limit,float(r['limit_mhz']))
                    and str(int(hit))==r['match'], 'invalid PMU decision')
            hits += hit
        if hits==3:
            require(3*(i+1)==len(rows), 'scan did not stop on the first passing request')
            return f
    raise ValueError('no matching candidate')


def verify_log(folder, env):
    lines = (folder/'helper.log').read_text().splitlines()
    expected = {int(name[6:]):cfg['baseline_khz'] for name,cfg in env['policies'].items()}
    applied = {int(m[1]):int(m[2]) for line in lines
               if (m:=re.fullmatch(r'POLICY id=(\d+) .*baseline=(\d+)',line))}
    original = env['intel_limits']['no_turbo']
    require(applied==expected and f"CONTROLLER cpu={env['controller']}" in lines
            and f'TURBO_BEFORE no_turbo={original}' in lines
            and 'TURBO_DURING no_turbo=1' in lines
            and f'TURBO_RESTORATION errors=0 no_turbo={original}' in lines
            and 'SCHEDULING requested_rt_priority=0' in lines
            and any('cpu=2 scheduler=0 priority=0 fd_frequency=3 fd_cycles=4' in l for l in lines)
            and 'HELPER_RESTORATION errors=0 child_status=0' in lines,
            f'{folder}: check guardian, scheduling, PMU and restoration')
    return lines


def guarded(folder, env, child, bounds, output, timeout, monitor=False):
    # Refresh authentication outside the measured child. Never use sudo in a trial.
    subprocess.run(['sudo','-v'],check=True)
    require(snapshot()==env, 'system changed before measurement')
    save(folder/'before.json',env)
    # The unprivileged worker compares each live policy with the preflight plan.
    policy_plan = ','.join(f"{name[6:]}:{cfg['affected_cpus']}:{cfg['baseline_khz']}"
                           for name,cfg in sorted(env['policies'].items()))
    cmd = ['timeout','--foreground','--signal=TERM',f'{timeout}s','sudo','-n','--',str(HELPER),
           '--cpu','2','--from-khz',str(bounds[0]),'--to-khz',str(bounds[-1]),
           '--scope','all','--intel-turbo-off-all','--cycles-times','--rt-priority','0','--watch-pid',str(os.getpid()),
           '--',*map(str,child),policy_plan]
    if monitor:
        cmd = [sys.executable,'-I','-B',str(ROOT/'voltage_trace.py'),'capture',str(folder),*cmd]
    log = folder/'helper.log'
    try:
        with log.open('xb') as err,(folder/output).open('xb') as raw:
            rc = subprocess.run(cmd,stdout=raw,stderr=err).returncode
    finally:
        if log.exists():
            text = re.sub(r'\b(caller_uid|uid|euid)=[1-9]\d*',r'\1=nonroot',log.read_text(errors='replace'))
            log.write_text(text)
            for line in text.splitlines():
                if ('Recovery needed' in line or 'ERROR' in line or 'RESTORATION' in line
                        or line.startswith('CALIBRATION_BLOCKS ')):
                    print(line,file=sys.stderr)
        after = snapshot()
        save(folder/'after.json',after)
        require(env==after, f'{folder}: restoration mismatch, compare before.json and after.json')
    require(rc==0, f'measurement failed, see {log}')
    return verify_log(folder,env)


def discovery(path, env, limit, read_only=False):
    cfg = env['policies'][env['target']]
    if read_only:
        previous = load(path/'levels.json')
        require(previous.get('search_limit')==limit and previous.get('environment')==env,
                'search limit or environment changed. Repeat discovery in a new directory.')
    values = candidates(cfg,limit)
    def scan(label, ordered):
        folder = path/label
        if not read_only:
            folder.mkdir()
            file = folder/'candidates.txt'
            file.write_text(''.join(f'{v}\n' for v in ordered))
            print(f'Scanning {label} from {ordered[0]} kHz',flush=True)
            guarded(folder,env,[BUILD/'intel_scan',env['online'],file],values,'scan.csv',690)
        require(load(folder/'before.json')==load(folder/'after.json')==env, 'different scan environment')
        lines = verify_log(folder,env)
        selected = scan_result(folder,ordered)
        require(f'SCAN_COMPLETE khz={selected} candidates={ordered.index(selected)+1}' in lines,
                'scan completion record missing')
        return selected
    low = scan('low',values)
    high = scan('high',values[::-1])
    mid = scan('middle',[middle(values,low,high)])
    levels = [low,mid,high]
    evidence = {k:digest(path/k/'scan.csv') for k in ('low','middle','high')}
    result = dict(levels_khz=levels,search_limit=limit,evidence=evidence,environment=env,
                  scan_binary=digest(BUILD/'intel_scan'),helper=digest(HELPER))
    if read_only:
        require(previous==result,'scan evidence or environment changed')
    else:
        save(path/'levels.json',result)
    print('Measured levels (kHz):',*levels, 'range midpoint (kHz):',(low+high)/2)
    return levels


def validate_batch(folder, env, mode, a, b, n, pilot):
    lines = verify_log(folder,env)
    require(load(folder/'before.json')==load(folder/'after.json')==env,'batch settings changed')
    tag = f'trials={n} start_khz={a} target_khz={b}'
    require(sum(t.startswith('LATENCY_PMU ') for t in lines)==2,'missing stationary controls')
    if mode=='latency':
        plot['intel_block_limit'](folder,min(a,b),max(a,b),trace=False)
        require(f'LATENCY_COMPLETE {tag}' in lines,'missing latency completion')
        kept = sum(int(r['accepted']) for r in grid['latency_rows'](folder,n))
        print(f'{folder.parent.name}: accepted {kept}/{n}')
        require(kept >= (8 if pilot else 1),'insufficient accepted latency trials')
    else:
        require(f'TRACE_COMPLETE {tag} duration_us=30000' in lines and
                sum(t.startswith('TRACE_CHECK ') for t in lines)==2,'missing trace completion')
        plot['validate_trace'](folder)
        voltage['analyze'](folder,write=False)


def artifacts(path):
    names = {'settings.txt','measurement-status.txt','latency.csv','probe.csv','trace-calibration.csv',
             'calibration-blocks.csv',
             'helper.log','before.json','after.json','voltage-raw.csv','voltage-source.json','plan.txt'}
    return {str(p.relative_to(path)):digest(p) for p in path.rglob('*') if p.name in names}


def measure(args, path, env, levels):
    mode = args.mode
    latency = mode=='latency'
    pilot = args.pilot is not None
    strategy = ('latency-only' if latency else 'trace-30ms')+('-pilot' if pilot else '')
    pairs = tuple(permutations(levels,2))
    plan = list(grid['plan'](strategy,pairs=pairs))
    source = None if latency else voltage['discover'](voltage['HWMON'],args.voltage)
    metadata = dict(environment=env,mode=mode,levels=levels,scan=digest(args.levels/'levels.json'),
                    voltage=source,binaries={name:digest(BUILD/name) for name in BINARIES},
                    helper=digest(HELPER))
    if not pilot:
        prior = args.run[0]
        status = load(prior/'status.json')
        require(status.get('complete') and status.get('pilot') and status.get('metadata')==metadata
                and status.get('artifacts')==artifacts(prior),'need matching successful pilot and intact raw data')
        for _,a,b,n in grid['plan'](strategy+'-pilot',pairs=pairs):
            folder = prior/grid['name'](a,b)
            if latency:
                folder = folder/'batch-0'
            require(grid['completed'](folder/'measurement-status.txt'),'incomplete pilot')
            validate_batch(folder,env,mode,a,b,n,True)
    subprocess.run(['bash',str(ROOT/'plot_results.sh'),'--offline','--check'],check=True)
    path.mkdir(mode=0o700)
    state = dict(complete=False,pilot=pilot,metadata=metadata)
    save(path/'status.json',state)
    with (path/'tsc.csv').open('xb') as raw,(path/'tsc.txt').open('xb') as err:
        subprocess.run([str(BUILD/'tsc_calibrate'),'2'],stdout=raw,stderr=err,check=True,timeout=10)
    match = re.search(r'^tsc_ticks_per_us=(\S+)$',(path/'tsc.txt').read_text(),re.M)
    require(match,'TSC calibration missing')
    rate = float(match[1])
    require(100<=rate<=10000,'TSC calibration out of range')
    levels_text = ','.join(map(str,levels))
    other = set(env['siblings'])-{2}
    props = dict(method=METHODS[mode],strategy=strategy,cpu_profile=DRIVER,levels_khz=levels_text,
                 calibration_rule='median_1.5_cap_1ms',tsc_ticks_per_ns=rate/1000,zero='write_done',scope=env['scope'],
                 smt='on' if other else 'off',cpu2_sibling=next(iter(other),-1))
    if latency:
        limit = 1000*min(80,max(40,10+(levels[-1]-levels[0]+99999)//100000))
        props.update(window_samples=20,confirmation_windows=5,validation_windows=5,required_hits=4,
                     fixed_wait_us=5000,timeout_us=limit,return_timeout_us=limit)
    else:
        props.update(trace_us=30000,block_samples=100,warmup_us=40000,baseline_blocks=5)
    settings(path,**props,trials_per_condition=plan[0][3])
    (path/'plan.txt').write_text(''.join(f'{i} {a} {b} {n}\n' for i,a,b,n in plan))
    for batch,a,b,n in plan:
        require(digest(HELPER)==metadata['helper'],'guardian changed during measurement')
        folder = path/grid['name'](a,b)
        if latency:
            folder = folder/'batch-0'
        folder.mkdir(parents=True)
        settings(folder,**props,start_khz=a,target_khz=b,trials=n,batch=batch)
        print(f'Starting {a} -> {b} kHz, {n} trials',flush=True)
        params = [strategy,a,b,DRIVER,levels_text]
        report = folder/'calibration-blocks.csv'
        if latency:
            child = [BUILD/'intel_latency',*params,rate,env['online'],report]
            guarded(folder,env,child,(a,b),'latency.csv',240 if pilot else 2130)
        else:
            save(folder/'voltage-source.json',source)
            child = [BUILD/'intel_trace30',*params,env['online'],rate,folder/'trace-calibration.csv',report]
            guarded(folder,env,child,(a,b),'probe.csv',150,monitor=True)
            limit = plot['intel_block_limit'](folder,min(a,b),max(a,b),trace=True)
            settings(folder,**props,start_khz=a,target_khz=b,trials=n,batch=batch,block_limit_ns=limit)
        validate_batch(folder,env,mode,a,b,n,pilot)
        (folder/'measurement-status.txt').write_text('state=complete\n')
    subprocess.run(['bash',str(ROOT/'plot_results.sh'),'--offline',str(path)],check=True)
    state.update(complete=True,artifacts=artifacts(path))
    save(path/'status.json',state)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    action = ap.add_mutually_exclusive_group(required=True)
    action.add_argument('--check',action='store_true')
    action.add_argument('--discover',type=Path,metavar='NEW_DIRECTORY')
    action.add_argument('--pilot',type=Path,metavar='NEW_DIRECTORY')
    action.add_argument('--run',type=Path,nargs=2,metavar=('PILOT','NEW_DIRECTORY'))
    ap.add_argument('--mode',choices=METHODS)
    ap.add_argument('--fallback-max-khz',metavar='KHZ',
                    help='manual upper limit in kHz, only used when CPU2 base_frequency is unavailable')
    ap.add_argument('--levels',type=Path,metavar='DISCOVERY')
    ap.add_argument('--compare-before',type=Path,metavar='BEFORE_JSON',
                    help='check restored settings against a saved snapshot (read-only)')
    ap.add_argument('--allow-all-policies',action='store_true',
                    help='required for measurements: change all online policies and temporarily disable Turbo')
    ap.add_argument('--voltage',default='auto',help='auto, required or a verified hwmon path (30ms only)')
    args = ap.parse_args()
    require(sys.platform=='linux' and os.geteuid()!=0,'run on Linux as a regular user')
    require(args.mode=='30ms' or args.voltage=='auto','voltage is only available for 30ms')
    require(args.check or not args.compare_before,'--compare-before requires --check')
    require(not args.discover or not (args.mode or args.levels),'discovery is shared by both modes')
    subprocess.run(['sha256sum','--quiet','-c','SHA256SUMS'],cwd=ROOT,check=True)
    require(args.check or args.allow_all_policies,
            'All online policies and global Turbo are controlled. Use --allow-all-policies in an approved time slot.')
    env = snapshot()
    cfg = env['policies'][env['target']]
    limit = search_limit(cfg,args.fallback_max_khz)
    values = candidates(cfg,limit)
    print(f"CPU2 {env['identity']['brand']} driver={DRIVER} scope={env['scope']} "
          f"siblings={env['siblings']} controller={env['controller']} affinity={env['affinity']}")
    print(f"cpuinfo_min_khz={cfg['cpuinfo_min_freq']} upper_source={limit['source']} "
          f"upper_khz={limit['khz']} effective_upper_khz={limit['effective_khz']} "
          f"candidates_khz={values[0]}..{values[-1]} step_khz={STEP_KHZ} count={len(values)} intel_limits={env['intel_limits']}")
    print(f"All {len(env['policies'])} online policies: non-target CPUs will use their policy minima. "
          "Turbo will be disabled during discovery and measurements.")
    if args.check:
        if args.compare_before:
            before = load(args.compare_before)
            changes = [k for k in env if env[k]!=before.get(k)]
            require(not changes, f'restoration or environment mismatch: {changes}')
            print('Current settings match the saved snapshot.')
        if args.mode=='30ms':
            print(voltage['discover'](voltage['HWMON'],args.voltage))
        if args.levels:
            discovery(args.levels,env,limit,read_only=True)
        print('Read-only check. No requests issued.')
        return
    common['verify_helper'](BUILD)
    path = (args.discover or args.pilot or args.run[1]).absolute()
    require(not path.exists() and not path.is_symlink(),'output must be a new directory')
    require(shutil.disk_usage(path.parent).free>=512*1024**2,'need 512 MiB of free space')
    if args.discover:
        path.mkdir(mode=0o700)
        discovery(path,env,limit)
        return
    require(args.levels and args.mode,'specify --levels and --mode for pilot and main runs')
    measure(args,path,env,discovery(args.levels,env,limit,read_only=True))


if __name__=='__main__':
    try:
        main()
    except (ValueError,OSError,KeyError,IndexError,TypeError,AttributeError,csv.Error,subprocess.SubprocessError,KeyboardInterrupt) as exc:
        print(f'Step FAILED: {exc}\nNext action: stop and check helper.log, calibration-blocks.csv (if present) and before/after settings. '
              'Resolve any recovery first. Review the scan, pilot and limits before retrying in a new directory.',
              file=sys.stderr)
        sys.exit(1)
    print('Step PASSED')

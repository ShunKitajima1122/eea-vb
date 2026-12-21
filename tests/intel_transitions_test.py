#!/usr/bin/env python3
"""Intel transition integration with simulated sysfs, clocks, FD 3/4 and guardian."""
import csv
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
from unittest import TestCase
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
api = runpy.run_path(str(ROOT/'experiment_intel_transitions.py'))['main'].__globals__
raises = TestCase().assertRaises
real_run = subprocess.run

FAKES = r"""
static uint64_t ns;
#define sync_rdtsc1(x) do { (x)=ns*3; } while(0)
#define sync_rdtsc2(x) sync_rdtsc1(x)
static int released;
static unsigned current, samples_seen;
static const char *cal_fault;
static uint64_t now_ns(clockid_t clock) {
    if(released && clock!=CLOCK_MONOTONIC_RAW)abort();
    return ns+=100;
}
static uint64_t cycles_read(void) {
    if(released)abort();
    unsigned effective=current;
    if(current<500000 || current>2700000 || current==1400000)effective+=150000;
    return ns*effective/1000000;
}
static int release_counter(int fd){if(fd!=4 || released)abort();released=1;return 0;}
static unsigned long loop(void) {
    unsigned long ticks=3240000000UL/current;
    /* At 500 MHz even a clean block exceeds the former 320 us limit. */
    ns+=ticks/3+(current==500000?1500:0);
    if(!released && cal_fault) {
        unsigned j=samples_seen++;
        if(!strcmp(cal_fault,"cap"))ns+=11000;
        if(!strcmp(cal_fault,"edge") && j<10000) {
            if(j%100==0 && j>=6000)ns++; /* Half-ns median. */
            if(j<1000)ns+=5000;          /* Exactly 90 usable blocks. */
            if(j>=1000 && j%100<10)ticks*=3;
        }
        if(!strcmp(cal_fault,"slow") && j<1100)ns+=5000;
        if(!strcmp(cal_fault,"noisy") && j<1100 && j%100<11)ticks*=3;
        if(!strcmp(cal_fault,"check") && j>=20000)ns+=5000;
    }
    return ticks;
}
static void active_us(unsigned us){ns+=us*1000ULL;}
static void active_until(uint64_t deadline){ns=deadline;}
void ftalat_abort(const char *msg){fprintf(stderr,"%s\n",msg);exit(1);}
void ftalat_port_init(unsigned c){
    cal_fault=getenv("TEST_CAL_FAULT");
    fprintf(stderr,"MEASUREMENT uid=1000 euid=1000 cpu=%u scheduler=0 priority=0 fd_frequency=3 fd_cycles=4\n",c);
}
void pinCPU(int c){if(c!=2)abort();}
void setFreq(unsigned c,unsigned khz){
    if(c!=2)abort();
    current=khz;ns+=2000;
    static FILE *control;
    if(!control)control=fopen("/sys/devices/system/cpu/cpufreq/policy2/scaling_setspeed","w");
    rewind(control);
    /* Simulate rounded readback. Inject failures only after calibration. */
    unsigned observed=khz/1000*1000;
    const char *fault=getenv("TEST_INTEL_FAULT");
    if(released && fault) {
        if(!strcmp(fault,"target"))observed+=100000;
        else {
            const char *path=!strcmp(fault,"turbo")?"/sys/devices/system/cpu/intel_pstate/no_turbo":
                "/sys/devices/system/cpu/cpufreq/policy3/scaling_setspeed";
            FILE *f=fopen(path,"w");fputs(!strcmp(fault,"turbo")?"0":"1500000",f);fclose(f);
        }
    }
    fprintf(control,"%07u",observed);fflush(control);
}
void waitCurFreq(unsigned c,unsigned khz){(void)c;(void)khz;abort();}
char openFreqSetterFiles(void){return 0;}
void closeFreqSetterFiles(void){}
"""


def build(path):
    core = (ROOT/'settling_probe.c').read_text().replace('#include "patched/loop.h"','')
    core = core[:core.index('static uint64_t now_ns(')]+FAKES+core[core.index('static struct row *new_row'):]
    core = core.replace('sched_getcpu()!=2','0').replace('/sys/devices/system/cpu/',str(path/'sys')+'/')
    for name,src in [('intel_scan','intel_scan.c'),('intel_latency','latency_only.c'),('intel_trace30','adapted_ftalat.c')]:
        text = (ROOT/src).read_text().replace('#include "settling_probe.c"',core)
        text = text.replace('if(close(4))','if(release_counter(4))')
        real_run(['gcc','-DFTALAT_INTEL_TRANSITIONS','-DFTALAT_WALL_SECONDS=210','-std=gnu11',
                  '-O2','-Wall','-Werror','-Wno-unused-function','-Wno-unused-variable',
                  '-I'+str(ROOT),'-x','c','-','-lm','-o',str(path/name)],input=text,text=True,check=True)
    tool = path/'tsc_calibrate'
    tool.write_text('#!/bin/sh\necho tsc_ticks_per_us=3000 >&2\n')
    tool.chmod(0o700)


def fixture(base):
    sysroot = base/'sys'
    sysroot.mkdir()
    (sysroot/'online').write_text('0-3')
    (sysroot/'intel_pstate').mkdir()
    (sysroot/'intel_pstate/no_turbo').write_text('0')
    for i in range(4):
        p = sysroot/f'cpufreq/policy{i}'
        p.mkdir(parents=True)
        for k,v in dict(scaling_driver='intel_cpufreq',scaling_governor='schedutil',
                        scaling_available_governors='userspace schedutil',scaling_setspeed='<unsupported>',related_cpus=i,affected_cpus=i,
                        cpuinfo_min_freq=398000,scaling_min_freq=399000,
                        scaling_max_freq=2804500).items():
            (p/k).write_text(str(v))
    (sysroot/'cpufreq/policy3/scaling_min_freq').write_text('800000')
    (sysroot/'cpufreq/policy0/scaling_available_frequencies').write_text('600000 1200000')
    for i in (2,3):
        (sysroot/f'cpu{i}/topology').mkdir(parents=True)
        (sysroot/f'cpu{i}/topology/thread_siblings_list').write_text('2,3')
    (sysroot/'cpu2/cpufreq').symlink_to(sysroot/'cpufreq/policy2')
    return sysroot


with tempfile.TemporaryDirectory() as temp:
    base = Path(temp)
    root = fixture(base)
    build(base)
    policy = root/'cpu2/cpufreq'
    freq = policy/'base_frequency'
    freq.write_text('2802000\n')
    scan = base/'scan'
    invoked = []
    restoration_error = 0

    def command(cmd, **kw):
        if cmd[0]=='sudo':
            assert cmd==['sudo','-v']
            return
        if 'sudo' not in cmd:
            assert cmd[0] in ('sha256sum','bash',str(base/'tsc_calibrate'))
            return real_run(cmd,**kw)
        child = cmd[cmd.index('--',cmd.index('--watch-pid'))+1:]
        assert Path(child[0]).parent==base and '--cycles-times' in cmd and '--boost-off-all' not in cmd
        assert cmd[cmd.index('--scope')+1]=='all' and '--intel-turbo-off-all' in cmd
        assert child[-1]=='0:0:600000,1:1:399000,2:2:399000,3:3:800000'
        invoked.append(child[0])
        log = kw['stderr']
        log.write(b'CONTROLLER cpu=0\nSCHEDULING requested_rt_priority=0\n')
        log.write(b'TURBO_BEFORE no_turbo=0\nTURBO_DURING no_turbo=1\n')
        turbo.write_text('1')
        for i,minimum in enumerate([600000,399000,399000,800000]):
            p=root/f'cpufreq/policy{i}'
            log.write(f'POLICY id={i} original_governor=schedutil baseline={minimum}\n'.encode())
            (p/'scaling_governor').write_text('userspace')
            (p/'scaling_setspeed').write_text(str(minimum))
        log.flush()
        result = real_run(child,timeout=55,**kw)
        for i in range(4):
            (root/f'cpufreq/policy{i}/scaling_governor').write_text('schedutil')
        turbo.write_text('0')
        log.write(b'TURBO_RESTORATION errors=0 no_turbo=0\n')
        log.write(f'HELPER_RESTORATION errors={restoration_error} child_status={result.returncode}\n'.encode())
        if result.returncode:
            raise AssertionError(Path(log.name).read_text())
        return result

    def run(*args):
        with patch.object(sys,'argv',['intel','--allow-all-policies',*map(str,args)]):
            api['main']()

    identity = runpy.run_path(str(ROOT/'cpu_identity.py'))['identify']
    record = ('processor : 2\nvendor_id : GenuineIntel\nmodel name : Intel test CPU\n'
              'cpu family : 6\nmodel : 230\nflags : lm constant_tsc nonstop_tsc rdtscp\n')
    with raises(ValueError):
        identity(2,'intel-transition',record.replace('GenuineIntel','AuthenticAMD'))
    info = identity(2,'intel-transition',record)
    api.update(SYS=root,BUILD=base,HELPER=base/'intel_scan')
    api['common']['verify_helper'] = lambda build: None
    api['voltage']['HWMON'] = base/'no-hwmon'
    load_script = runpy.run_path
    def scripts(name,*a,**kw):
        if name.endswith('cpu_identity.py'):
            return {'identify':lambda cpu,profile:info}
        return load_script(name,*a,**kw)

    with patch.object(runpy,'run_path',scripts),patch.object(subprocess,'run',command), \
            patch.object(os,'sched_getaffinity',return_value={0,2,3}),patch.object(os,'geteuid',return_value=1000):
        run('--check')
        with patch.object(sys,'argv',['intel','--check']):api['main']()
        with patch.object(sys,'argv',['intel','--discover',str(scan)]),raises(ValueError):api['main']()
        turbo=root/'intel_pstate/no_turbo'
        turbo.unlink()
        with raises(ValueError):run('--check')
        turbo.write_text('0')
        sibling=root/'cpufreq/policy3/scaling_driver'
        sibling.write_text('acpi-cpufreq')
        with raises(ValueError):run('--check')
        sibling.write_text('intel_cpufreq')
        for wrong in ('intel_pstate','acpi-cpufreq'):
            (policy/'scaling_driver').write_text(wrong)
            with raises(ValueError):run('--discover',scan)
        (policy/'scaling_driver').write_text('intel_cpufreq')
        with patch.object(os,'sched_getaffinity',return_value={2,3}),raises(ValueError):run('--check')
        table = policy/'scaling_available_frequencies'
        table.write_text('2803000 2801000 2800000 1600500 1600000 400000 398000')
        cfg = api['snapshot']()['policies']['policy2']
        cap = api['search_limit'](cfg,'1900000')
        assert cap==dict(source='base_frequency',khz=2802000,effective_khz=2802000)
        assert api['candidates'](cfg,cap)==[400000,1600000,2800000]
        freq.write_text('3000000')
        cfg = api['snapshot']()['policies']['policy2']
        assert api['search_limit'](cfg,None)['effective_khz']==2804500
        freq.unlink()
        cfg = api['snapshot']()['policies']['policy2']
        assert api['candidates'](cfg,api['search_limit'](cfg,'2801200'))==[400000,1600000,2800000]
        assert api['search_limit'](cfg,'3000000')['effective_khz']==2804500
        table.unlink()
        with raises(ValueError):run('--check','--mode','30ms','--voltage','required')
        for invalid in (None,'0','-1000','2800','2.8GHz','500000'):
            opts = [] if invalid is None else ['--fallback-max-khz',invalid]
            with raises(ValueError):run('--discover',scan,*opts)
        for bad in ('','0','not available','-1'):
            freq.write_text(bad)
            with raises(ValueError):run('--check')
            run('--check','--fallback-max-khz','2400000')
        freq.unlink()
        assert not invoked and not scan.exists()
        manual = base/'manual'
        fallback = ['--fallback-max-khz','2400123']
        run('--discover',manual,*fallback)
        result = api['load'](manual/'levels.json')
        assert result['search_limit']==dict(source='manual',khz=2400123,effective_khz=2400123)
        assert result['levels_khz']==[500000,1500000,2400000]  # 1450 MHz rounds up
        for part in ('low','middle','high'):
            requests = list(map(int,(manual/part/'candidates.txt').read_text().split()))
            assert all(399000<=f<=2400123 and f%100000==0 for f in requests)
            if part=='middle':
                assert requests==[1500000]
        run('--check','--levels',manual,*fallback)
        for mode in ('latency','30ms'):
            with raises(ValueError):
                run('--mode',mode,'--levels',manual,'--pilot',base/'changed','--fallback-max-khz','2400124')
        freq.write_text('2400123')
        with raises(ValueError):run('--check','--levels',manual,*fallback)
        assert len(invoked)==3
        invoked.clear()
        freq.unlink()
        # Both adjacent grid points would pass, but the required 1400 MHz fails.
        failed = base/'failed-middle'
        with raises(AssertionError) as caught:
            run('--discover',failed,'--fallback-max-khz','2300000')
        assert 'no matching frequency in scan' in str(caught.exception)
        assert (failed/'middle/candidates.txt').read_text().split()==['1400000']
        assert not (failed/'levels.json').exists()
        invoked.clear()
        freq.write_text('2802000')
        cfg = dict(cfg,table=[],cpuinfo_min_freq='800000')
        values = api['candidates'](cfg,dict(effective_khz=3300000))
        assert values==list(range(800000,3300001,100000))
        assert api['middle'](values,800000,3300000)==2100000
        assert api['middle'](values,1100000,3300000)==2200000
        with raises(ValueError):api['middle']([800000,2000000,3300000],800000,3300000)
        with raises(ValueError):api['middle'](values,800000,1100000)
        with raises(ValueError):api['candidates'](cfg,dict(effective_khz=1199999))
        run('--discover',scan,'--fallback-max-khz','2200000')
        assert api['load'](scan/'levels.json')['search_limit']==cap
        for label,expected in [('low',[400000,500000]),('high',[2800000,2700000]),('middle',[1600000])]:
            with (scan/label/'scan.csv').open() as f:
                assert [int(r['khz']) for r in csv.DictReader(f)]==[v for v in expected for _ in range(3)]
        freq.write_text('2802100')
        with raises(ValueError):run('--check','--levels',scan)
        freq.write_text('2802000')
        assert api['load'](scan/'levels.json')['levels_khz']==[500000,1600000,2700000]
        run('--check','--compare-before',scan/'low/before.json','--levels',scan)
        (policy/'scaling_max_freq').write_text('2801000')
        with raises(ValueError):run('--check','--compare-before',scan/'low/before.json')
        with raises(ValueError):run('--levels',scan,'--mode','latency','--pilot',base/'different')
        (policy/'scaling_max_freq').write_text('2804500')
        assert len(invoked)==3
        legacy = dict(method='intel_trace_v1',start_khz='500000',target_khz='2700000')
        assert api['plot']['block_ns'](legacy)==320000
        for mode in ('latency','30ms'):
            pilot,main = base/(mode+'pilot'),base/(mode+'main')
            args = ['--mode',mode,'--levels',scan]
            faults = {'slow':'timeout=11','noisy':'outliers=11','cap':'limit_ns=1000000'}
            if mode=='30ms':
                faults['check']='phase=check'
            for fault,expected in faults.items():
                failed = base/(mode+fault)
                with patch.dict(os.environ,TEST_CAL_FAULT=fault),raises(AssertionError) as caught:
                    run(*args,'--pilot',failed)
                assert expected in str(caught.exception) and 'invalid latency controls' in str(caught.exception)
                report, = failed.rglob('calibration-blocks.csv')
                with report.open() as f:
                    blocks = list(csv.DictReader(f))
                assert len(blocks)==(300 if fault=='check' else 100)
                assert sum(r['reason']!='ok' for r in blocks)==(11 if fault in ('slow','noisy') else 100)
                if fault=='noisy':
                    assert blocks[0]['outliers']=='11'
                if fault=='check':
                    assert blocks[0]['limit_ns']==blocks[-1]['limit_ns']
                assert not api['load'](failed/'status.json')['complete']
                invoked.pop()
            if mode=='latency':
                edge = base/'boundary'
                with patch.dict(os.environ,TEST_CAL_FAULT='edge'),raises(AssertionError) as caught:
                    # The first endpoint passes before the simulated policy fault below.
                    with patch.dict(os.environ,TEST_INTEL_FAULT='turbo'):
                        run(*args,'--pilot',edge)
                assert 'Turbo, CPU' in str(caught.exception)
                report, = edge.rglob('calibration-blocks.csv')
                with report.open() as f:
                    first = list(csv.DictReader(f))[:100]
                assert sum(r['reason']=='ok' for r in first)==90
                assert first[10]['outliers']=='10'
                assert int(first[0]['limit_ns'])==(3*int(first[10]['elapsed_ns']))//2+1
                invoked.pop()
            for fault in ('turbo','sibling','target'):
                with patch.dict(os.environ,TEST_INTEL_FAULT=fault),raises(AssertionError) as caught:
                    run(*args,'--pilot',base/(mode+fault))
                assert {'turbo':'Turbo, CPU','sibling':'minimum request changed',
                        'target':'target request changed'}[fault] in str(caught.exception)
                invoked.pop()
            run(*args,'--pilot',pilot)
            reports = list(pilot.rglob('calibration-blocks.csv'))
            assert len(reports)==6
            for report in reports:
                with report.open() as f:
                    blocks = list(csv.DictReader(f))
                assert len(blocks)==(200 if mode=='latency' else 400)
                assert all(r['reason']=='ok' for r in blocks)
                assert all(int(r['limit_ns'])==(3*int(r['elapsed_ns'])+1)//2 for r in blocks)
                if mode=='30ms':
                    folder = report.parent
                    cfg = api['plot']['settings'](folder)
                    limit = max(int(r['limit_ns']) for r in blocks)
                    assert int(cfg['block_limit_ns'])==limit
                    assert limit==(549150 if any(r['khz']=='500000' for r in blocks) else 101400)
                    config = folder/'settings.txt'
                    saved = config.read_text()
                    config.write_text(saved.replace(f'block_limit_ns={limit}', 'block_limit_ns=200000'))
                    with raises(ValueError):api['plot']['validate_trace'](folder)
                    config.write_text(saved)
            run(*args,'--run',pilot,main)
            assert api['load'](main/'status.json')['complete']
            if mode=='latency':
                with (main/'difference-summary.csv').open() as f:
                    rows = list(csv.DictReader(f))
                assert len(rows)==6 and all(r['accepted']=='10000' for r in rows)
            else:
                plots = list(main.glob('*/trace-frequency.svg'))
                assert len(plots)==6 and all('Intel' in p.read_text() for p in plots)
            calls = len(invoked)
            (pilot/'plan.txt').write_text('corrupt\n')
            with raises(ValueError):run(*args,'--run',pilot,base/'blocked')
            assert len(invoked)==calls
        (scan/'low/scan.csv').write_text('invalid\n')
        with raises(ValueError):run('--levels',scan,'--mode','latency','--pilot',base/'invalid')
        assert len(invoked)==27
        restoration_error = 1
        with raises(ValueError):run('--discover',base/'not-restored')
        assert len(invoked)==28 and not (base/'not-restored/high').exists()
print('PASS: Intel Turbo and all-policy monitoring, base and fallback ceilings, empirical limits, 100 MHz steps and half-up midpoint, six directions, plots and pilot checks')

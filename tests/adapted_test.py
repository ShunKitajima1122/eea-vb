#!/usr/bin/env python3
"""Actual v9 C phase logic with fake clocks/counters/requests, then real analyzer.
Never changes CPUFreq, Boost, PMU, scheduling or privileges.
"""
import csv
import io
import itertools
import os
import subprocess
import tempfile
import zipfile
import runpy
from pathlib import Path

root=Path(__file__).resolve().parents[1]
core=(root/'settling_probe.c').read_text().replace('#include "patched/loop.h"','static unsigned long loop(void);')
a=core.index('static uint64_t now_ns(');b=core.index('static void active_until(',a)
counter=core[core.index('static uint64_t cycles_read('):b].replace('read(4,','fake_read(4,')
core=core[:a]+r'''
static uint64_t fake_ns,last_request;
static int pmu_closed;
static unsigned fake_khz,requests,calls,test_case;
static uint64_t now_ns(clockid_t id){assert(!trace30 || requests<=4 || id==CLOCK_MONOTONIC_RAW);fake_ns+=1000;return fake_ns;}
static int fake_close(int fd){
 assert(fd==4 && trace30 && requests==4 && !pmu_closed);
 pmu_closed=1;
 return 0;
}
static ssize_t fake_read(int fd,void *out,size_t size){
 assert(!pmu_closed && (!trace30 || requests<=4));
 assert(fd==4 && size==(FTALAT_TIMED_CYCLES?3:1)*sizeof(uint64_t));
 uint64_t sample[]={test_case==9?0:fake_ns*(fake_khz?fake_khz:2800000)/1000000,
                    fake_ns,test_case==18?fake_ns/2:fake_ns};
 memcpy(out,sample,size);
 return (ssize_t)size;
}
#define sync_rdtsc1(v) do{(v)=fake_ns*4;}while(0)
#define sync_rdtsc2(v) sync_rdtsc1(v)
static unsigned long loop(void){
 fake_ns+=1000;calls++;unsigned long base=fake_khz==1500000?200:100;
 if(test_case==17)return 3294000000UL/fake_khz;
 if(test_case==19)return 3078000000UL/fake_khz;
 if(test_case==20)return 4536000000UL/fake_khz;
 if(test_case==21)return 3240000000UL/fake_khz;
 if(test_case==16){
    if(requests>2 && !(requests%2) && fake_ns-last_request<27000000)return 2100;
    return (fake_khz==1500000?3024:fake_khz==2800000?1638:1092)+(calls%4==0?42:0);
 }
 if(test_case==15){
    int low=fake_khz==1500000;
    if(requests>2 && !(requests%2) && fake_ns-last_request<12000000)low=!low;
    return (low?3024:1638)+(calls%4==0?42:0);
 }
 if(test_case==14){
    unsigned khz=(requests>4 && !(requests%2) && fake_ns-last_request<12000000)?
                 (fake_khz==1500000?2800000:1500000):fake_khz;
    return 4536000000UL/khz;
 }
 if(test_case==22)return (requests>2?3600000000UL:3240000000UL)/fake_khz;
 if(requests>=8){
  int target_phase=!((requests-8)%2);
  if(test_case==13 && target_phase && calls>1 && calls<=400)return base+20;
  if(test_case==12 && target_phase && calls>1 && calls<=30)return base+20;
  if(test_case==6 && target_phase)return base+30;
  if(test_case==2 && target_phase && calls>1)return base+20;
  if(test_case==10 && target_phase && ((requests-8)/2)%3==1 && calls>1)return base+20;
  if(!target_phase){
   if(test_case==4)return base+30;
   if(test_case==5 && calls>1 && calls%100==1)return base+1000;
   if(test_case==3 && calls>(!strcmp(strategy,"iqr-stable")?301:1))return base+20;
   if(test_case==1 && fake_ns-last_request<2000000)return base+4;
  }
 }
 return base;
}
void setFreq(unsigned c,unsigned khz){assert(c==2 && (!trace30 || requests<4 || pmu_closed));fake_khz=khz;requests++;calls=0;fake_ns+=2000;last_request=fake_ns;}
void waitCurFreq(unsigned c,unsigned khz){assert(c==2 && khz==fake_khz && !trace30);}
void ftalat_port_init(unsigned c){
 assert(c==2);test_case=(unsigned)atoi(getenv("ADAPTED_TEST_CASE"));
 if(test_case==7){struct rlimit limit={1024,1024};assert(!setrlimit(RLIMIT_FSIZE,&limit));signal(SIGXFSZ,SIG_IGN);}
}
void pinCPU(int c){assert(c==2);}
char openFreqSetterFiles(void){return 0;}
void closeFreqSetterFiles(void){fprintf(stderr,"TEST_REQUESTS=%u\n",requests);}
void ftalat_failure_snapshot(const char *p,unsigned c){(void)p;(void)c;}
void ftalat_abort(const char *p){fprintf(stderr,"TEST_ABORT=%s\n",p);exit(1);}
''' +counter+core[b:]
a=core.index('static int read_word(');b=core.index('static void finish_reference(',a)
core=core[:a]+'static void verify_environment(void){assert(requested==fake_khz || !requests);assert(FTALAT_BACKGROUND_REQUEST==(unsigned)atoi(getenv("TEST_BACKGROUND")));}\n'+core[b:]
adapted=(root/'adapted_ftalat.c').read_text().replace('#include "settling_probe.c"',core)
adapted=adapted.replace('if(close(4))','if(fake_close(4))')
# Fake loop needs strategy declared before the shared core (definition below
# is a compatible tentative definition).
adapted='#include <assert.h>\n#include <sys/resource.h>\n#include <signal.h>\nstatic const char *strategy;\n'+adapted


def parse(path):
    with Path(path).open() as f:return list(csv.DictReader(l for l in f if not l.startswith('#')))


with tempfile.TemporaryDirectory(prefix='adapted-v9-') as td:
    base=Path(td);src=base/'test.c';src.write_text(adapted);binary=base/'pilot'
    subprocess.run(['gcc','-std=gnu11','-fgnu89-inline','-O2','-Wall','-Wextra','-Werror','-Wno-unused-function',
                    '-I'+str(root),str(src),str(root/'patched/ConfInterval.c'),'-o',str(binary),'-lm'],check=True)
    ids=itertools.count()
    bad_pmu=subprocess.run([str(binary),'trace-30ms','3050000','1500000','amd-acpi','1500000,2400000,3050000','0-15','4200',str(base/f'check-{next(ids)}.csv')],
                           env=dict(os.environ,ADAPTED_TEST_CASE='18',TEST_BACKGROUND='1500000'),capture_output=True,text=True,timeout=5)
    assert bad_pmu.returncode==1 and 'incomplete PMU coverage' in bad_pmu.stderr
    for high,case in [('4200000','20'),('3050000','17'),('3000000','21'),('3000000','22')]:
        result=subprocess.run([str(binary),'trace-30ms-pilot','1500000',high,'amd-acpi',
                               '1500000,2200000,'+high,'0-31','4200',str(base/f'check-{next(ids)}.csv')],
                              env=dict(os.environ,ADAPTED_TEST_CASE=case,TEST_BACKGROUND='1500000'),
                              stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,text=True,timeout=5)
        if case=='22':
            assert result.returncode==1 and 'trace frequency cross-check failed' in result.stderr
        else:
            assert result.returncode==0,result.stderr
            assert result.stderr.count('limit_mhz=75.000000')==2
    def genoa_trace(levels,target):
        return subprocess.run([str(binary),'trace-30ms',target,'1500000','amd-acpi',levels,'0-15','4200',str(base/f'check-{next(ids)}.csv')],
                              env=dict(os.environ,ADAPTED_TEST_CASE='18',TEST_BACKGROUND='1500000'),capture_output=True,text=True,timeout=5)
    genoa_pmu=genoa_trace('1500000,2200000,3000000','3000000')
    assert genoa_pmu.returncode==1 and 'incomplete PMU coverage' in genoa_pmu.stderr
    assert genoa_trace('1500000,2200000,3050000','3050000').returncode==1
    assert genoa_trace('1500000,2200000,2350000','2350000').returncode==2
    def run(case,strategy='iqr-stable',reverse=False,background='1500000',median=False,post=False):
        directory=base/f'run-{next(ids)}';directory.mkdir()
        start,target=('1500000','2800000') if reverse else ('2800000','1500000')
        p=subprocess.run([str(binary),strategy,start,target,str(directory/'calibration-samples.csv'),str(directory/'raw.txt'),str(directory/'trials.csv'), background, *(['--compare-median'] if median or post else []),
                          *([str(directory/'post.csv')] if post else [])],
                         env=dict(os.environ,ADAPTED_TEST_CASE=str(case),TEST_BACKGROUND=background),capture_output=True,text=True,timeout=20)
        (directory/'probe.csv').write_text(p.stdout)
        p.directory=directory;p.start=start;p.target=target;p.strategy=strategy
        return p
    def analyze(p):
        return subprocess.run(['python3','-I','-B',str(root/'analyze_adapted.py'),str(p.directory),'4000',p.strategy,p.start,p.target],capture_output=True,text=True,timeout=20)
    fixtures={}
    for strategy in ('iqr-stable','wait-5ms'):
        for reverse in (False,True):
            p=run(0,strategy,reverse)
            assert p.returncode==0,p.stderr
            assert 'probe_rows=566' in p.stderr and 'TEST_REQUESTS=207' in p.stderr
            assert len(parse(p.directory/'probe.csv'))==566 and len(parse(p.directory/'calibration-samples.csv'))==40000
            result=analyze(p);assert result.returncode==0,result.stderr
            summary=parse(p.directory/'summary.csv')
            assert summary[0]['accepted']=='100' and summary[1]['accepted']=='99' and summary[2]['accepted']=='100'
            trace=parse(p.directory/'trials.csv');assert len(trace)==100 and len(trace[0])==41
            assert all(t['accepted']=='1' and t['reason_mask']=='0' for t in trace)
            fixtures[(strategy,reverse)]=p
        p=run(1,strategy);assert p.returncode==0,p.stderr
        assert analyze(p).returncode==0
        trace=parse(p.directory/'trials.csv')
        if strategy=='wait-5ms':assert all(int(t['post_detection_ns'])>=5000000 for t in trace)
        else:assert all(t['guard_streak']=='3' and int(t['guard_checks'])>=3 for t in trace)
        # Adding 5ms recovery must not add 5ms to target latency candidates.
        assert max(int(t['short_ticks']) for t in trace)<4000000
        for case,reason in ((2,2),(3,4)):
            p=run(case,strategy);assert p.returncode==0,p.stderr
            result=analyze(p);assert result.returncode==2,(result.stdout,result.stderr)
            assert all(t['reason_mask']==str(reason) and t['accepted']=='0' for t in parse(p.directory/'trials.csv'))
            assert 'state=no_samples' in (p.directory/'analysis-status.txt').read_text()
        for case,reason in ((4,8),(6,1)):
            p=run(case,strategy)
            assert p.returncode!=0 and 'ADAPTED_COMPLETE' not in p.stderr
            assert parse(p.directory/'trials.csv')[-1]['reason_mask']==str(reason)
    p=run(5)
    assert p.returncode!=0 and 'sustained-return timeout' in p.stderr
    assert parse(p.directory/'trials.csv')[-1]['guard_streak']=='0'
    assert int(parse(p.directory/'trials.csv')[-1]['guard_mean_failed'])>0
    p=run(7);assert p.returncode!=0 and 'output failed' in p.stderr and 'ADAPTED_COMPLETE' not in p.stderr
    p=run(9);assert p.returncode!=0 and 'control cycles/CPU-time/frequency gate failed' in p.stderr
    p=run(10);assert p.returncode==0 and analyze(p).returncode==0
    mixed=parse(p.directory/'summary.csv')
    assert [int(r['accepted']) for r in mixed]==[67,33,34],mixed
    invalid_conversion=subprocess.run(['python3','-I','-B',str(root/'analyze_adapted.py'),str(p.directory),'bad',p.strategy,p.start,p.target],capture_output=True)
    assert invalid_conversion.returncode==1 and 'state=failed' in (p.directory/'analysis-status.txt').read_text()
    refused=base/'existing-raw.txt';refused.write_text('keep existing output\n')
    p0=subprocess.run([str(binary),'iqr-stable','2800000','1500000',str(base/'new-cal.csv'),str(refused),str(base/'new-trials.csv')],
                      env=dict(os.environ,ADAPTED_TEST_CASE='0'),capture_output=True,text=True)
    assert p0.returncode!=0 and refused.read_text()=='keep existing output\n' and 'ADAPTED_COMPLETE' not in p0.stderr
    # Reject forged acceptance and guard evidence without touching raw latency.
    p=run(0);path=p.directory/'trials.csv';rows=parse(path)
    for field,value in (('guard_streak','0'),('target_first_ticks','999'),('accepted','0')):
        altered=[dict(r) for r in rows];altered[0][field]=value
        with path.open('w',newline='') as f:
            w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(altered)
        assert analyze(p).returncode==1
    high=run(0,background='2800000');assert high.returncode==0,high.stderr
    assert analyze(high).returncode==0
    assert 'ADAPTED_BACKGROUND khz=2800000' in high.stderr
    invalid=run(0,background='4200000');assert invalid.returncode==2
    # Complete and no-sample cases remain available for wrapper integration.
    fixture_dir=base/'fixtures';fixture_dir.mkdir()
    import shutil
    for key,p in fixtures.items():
        strategy,reverse=key;shutil.copytree(p.directory,fixture_dir/(f'{strategy}-'+('reverse' if reverse else 'forward')))
    compare=runpy.run_path(str(root/'analyze_median_comparison.py'))['compare']
    for reverse in (False,True):
        p=run(0,'wait-5ms',reverse,post=True)
        assert p.returncode==0 and analyze(p).returncode==0,p.stderr
        compare(p.directory,4000,100,int(p.start),int(p.target))
        assert [r['count'] for r in parse(p.directory/'median-summary.csv')[:4]]==['100','100','99','99']
        shutil.copytree(p.directory,fixture_dir/('dual-'+('reverse' if reverse else 'forward')))
    post_analysis=runpy.run_path(str(root/'analyze_post.py'))['analyze']
    for case in (13,2):
        p=run(case,'wait-5ms',True,post=True)
        assert p.returncode==0 and analyze(p).returncode==2,p.stderr
        compare(p.directory,4000,100,int(p.start),int(p.target))
        post_analysis(p.directory)
        results=parse(p.directory/'post-trials.csv')
        assert len(results)==100
        if case==13:
            assert all(400 < float(r['first_hit_after_us']) < float(r['confirmed_after_us']) < 800 for r in results)
        else:
            assert all(not r['first_hit_after_us'] and not r['confirmed_after_us'] for r in results)
        with (p.directory/'post.csv').open('a') as out:out.write('extra\n')
        try:post_analysis(p.directory)
        except ValueError:pass
        else:raise AssertionError('extra row accepted')
    p=run(12,median=True)
    assert p.returncode==0 and analyze(p).returncode==2
    compare(p.directory,4000,100,int(p.start),int(p.target))
    assert [r['count'] for r in parse(p.directory/'median-summary.csv')[:4]]==['0','100','0','99']
    no_samples=run(2);assert analyze(no_samples).returncode==2
    shutil.copytree(no_samples.directory,fixture_dir/'no-samples')
    # A delayed change in ADD timing, with independent fake PMU reads.
    plot=runpy.run_path(str(root/'plot_results.py'))
    subprocess.run(['bash',str(root/'plot_results.sh'),str(no_samples.directory)],check=True,timeout=60)
    assert 'No accepted trials' in (no_samples.directory/'latency.svg').read_text()
    for start,target,direction in [('2800000','1500000','forward'),('1500000','2800000','reverse')]:
        directory=fixture_dir/('trace-30ms-'+direction)
        directory.mkdir()
        proc=subprocess.run([str(binary),'trace-30ms',start,target,'amd-acpi','1500000,2800000,4200000','0-15','4200',str(directory/'trace-calibration.csv')],
            env=dict(os.environ,ADAPTED_TEST_CASE='14',TEST_BACKGROUND='1500000'),
            capture_output=True,text=True,timeout=10,check=True)
        assert 'TEST_REQUESTS=24' in proc.stderr and 'TRACE_COMPLETE trials=10' in proc.stderr
        raw=directory/'probe.csv'
        raw.write_text(proc.stdout)
        assert 'thread_ns' not in proc.stdout and 'cycles' not in proc.stdout
        (directory/'settings.txt').write_text('method=amd_trace_v3\nstrategy=trace-30ms\ntrials=10\n'
            'levels_khz=1500000,2800000,4200000\ntrace_us=30000\ntsc_ticks_per_ns=4.2\n'
            f'start_khz={start}\ntarget_khz={target}\n')
        blocks=plot['read_trace'](directory)
        assert abs(blocks[5]['estimated_mhz']-int(start)/1000)<.001
        calibration=directory/'trace-calibration.csv'
        original=calibration.read_text()
        rows=list(csv.reader(original.splitlines()))
        rows[1][4]='nan'
        with calibration.open('w') as stream:csv.writer(stream).writerows(rows)
        try:plot['read_trace'](directory)
        except ValueError:pass
        else:raise AssertionError('invalid PMU reference accepted')
        calibration.write_text(original)
        for trial in range(10):
            run=[r for r in blocks if r['trial']==trial]
            assert run[0]['block']==-5 and run[4]['end_us']<=-2
            assert run[5]['write_us']==3 and 0<=run[5]['begin_us']<5
            assert run[-2]['end_us']<30000<=run[-1]['end_us']
            assert run[0]['median_ticks']==run[5]['median_ticks']!=run[-1]['median_ticks']
        for bad in ('\n'.join(proc.stdout.splitlines()[:-1]),proc.stdout.replace('\n0,0,','\n0,1,',1)):
            raw.write_text(bad)
            try:plot['read_trace'](directory)
            except ValueError:pass
            else:raise AssertionError('bad trace accepted')
        raw.write_text(proc.stdout)
        grid=fixture_dir/('grid-latency-'+direction)
        grid.mkdir()
        proc=subprocess.run([str(binary),'grid-latency',start,target,str(grid/'grid-control.csv')],
            env=dict(os.environ,ADAPTED_TEST_CASE='15',TEST_BACKGROUND='1500000'),
            capture_output=True,text=True,timeout=10,check=True)
        assert 'TEST_REQUESTS=22' in proc.stderr
        (grid/'probe.csv').write_text(proc.stdout)
    # A full direction acquires and analyzes 100 trials.
    test_env=dict(os.environ,ADAPTED_TEST_CASE='16',TEST_BACKGROUND='1500000')
    full=base/'full';full.mkdir()
    (full/'settings.txt').write_text('strategy=grid-sweep\nstart_khz=1500000\ntarget_khz=4200000\nbatch=0\ntrials=100\n')
    with (full/'probe.csv').open('w') as raw:
        p=subprocess.run([str(binary),'grid-sweep','1500000','4200000',str(full/'grid-control.csv'),'0'],
                         env=test_env,stdout=raw,stderr=subprocess.PIPE,text=True,timeout=15,check=True)
    assert 'TEST_REQUESTS=202' in p.stderr and 'duration_us=40000' in p.stderr
    sweep=runpy.run_path(str(root/'grid_sweep.py'))
    assert sweep['analyze_batch'](full)==100
    rows=parse(full/'grid-trials.csv')
    assert rows[0]['trial']=='0' and rows[-1]['trial']=='99'
    assert all(27000<float(r['arrival_us'])<27200 for r in rows)
    for freq,batch in [('4100000','0'),('4200000','1'),('1500000','0')]:
        assert subprocess.run([str(binary),'grid-sweep','1500000',freq,str(full/'blocked'),batch],
                              env=test_env,timeout=3).returncode==2
    # Integration uses this module's temporary fixture directory below.
    runpy.run_path(str(root/'tests/adapted_wrapper_test.py'))['check'](root,fixture_dir,base/'wrapper')

print('PASS: actual adapted pilot: both strategies/directions, acceptance/rejection, delayed return, guard noise, timeouts, raw write failures and analyzer integrity')

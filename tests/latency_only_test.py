"""Exercise the real online detector with deterministic fake requests and time."""
import csv
import io
import os
import subprocess
from pathlib import Path

FAKE = r"""
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <math.h>
#include <time.h>
#include <sched.h>
#include <assert.h>
#define BLOCK_N 100
#define FTALAT_WALL_SECONDS 210
static void alarm(unsigned seconds){assert(seconds==10U*FTALAT_WALL_SECONDS);}
static unsigned cpu,khz,requests,count;
static uint64_t clock_ns;
static const char *scenario;
static void ftalat_abort(const char *msg){fprintf(stderr,"%s\n",msg);exit(1);}
static void ftalat_port_init(unsigned c){assert(c==2);scenario=getenv("CASE");if(!scenario)scenario="ok";}
static void pinCPU(unsigned c){assert(c==2);}
static int openFreqSetterFiles(void){return 0;}
static void closeFreqSetterFiles(void){}
static void verify_environment(void){}
static void active_us(unsigned us){
    if(requests>2)assert(us>=5000 && us<6000);
    clock_ns+=us*1000ULL;
}
static uint64_t cycles_read(void){
    unsigned offset=!strcmp(scenario,"plus75")?75000:!strcmp(scenario,"plus76")?76000:0;
    return clock_ns*(khz+offset)/1000000*(!strcmp(scenario,"pmubad")?2:1);
}
static uint64_t now_ns(clockid_t id){assert(id==CLOCK_MONOTONIC_RAW || id==CLOCK_THREAD_CPUTIME_ID);return clock_ns;}
static uint64_t request_frequency(unsigned f){requests++;khz=f;count=0;return clock_ns+=2000;}
static unsigned long loop(void){
    unsigned j=count%100,b=count++/100;
    clock_ns+=500;
    if(!strncmp(scenario,"example",7)){
        unsigned long center=khz==1500000?2200:1120;
        if(requests<=2){
            /* Ten invalid blocks, ten outside the band and eighty hits.
             * Exactly ten discarded samples still leave a valid block. */
            if(b<10U+(!strcmp(scenario,"example89")))return j<11?10000:center;
            if(b<20U+(!strcmp(scenario,"example79")))return center+200;
            return j<10?10000:center;
        }
        if(khz==3000000 && (count<=7 || (count>=128 && count<=147)))return 2200;
        return center;
    }
    if(!strcmp(scenario,"generic"))return 3600000000UL/khz+j%2;
    if(!strcmp(scenario,"milan"))return 3294000000UL/khz+j%2;
    if(!strcmp(scenario,"milan24"))return 3078000000UL/khz+j%2;
    if(!strcmp(scenario,"genoa"))return 3240000000UL/khz+j%2;
    if(!strcmp(scenario,"turin"))return (108000000UL/khz+j%2)*42;
    unsigned long d=khz==1500000?3024:khz==2800000?1596:1092;
    if(!strcmp(scenario,"slow") && khz==1500000)d=3528;
    if(!strcmp(scenario,"zero_cal") && requests<=2)return 0;
    if(!strcmp(scenario,"zero_trial") && requests>2)return 0;
    if(!strcmp(scenario,"constant"))return d;
    if(!strcmp(scenario,"irregular"))d+=1+j%3;
    if(!strcmp(scenario,"flat"))return 1596+j%2*42;
    if(requests>2){
        if(khz==1500000) {
            if(!strcmp(scenario,"return_timeout"))return 2268;
            if(!strcmp(scenario,"return_validation") && b==1)return 2268;
            if(!strcmp(scenario,"baseline") && b==2)return 2268;
        } else {
            if(!strcmp(scenario,"timeout") || (b<20 && !(b==4 && j<20)))return 2268;
            if(!strcmp(scenario,"validation") && b==21)return 2268;
            if(!strcmp(scenario,"gap") && b==20 && j==50)clock_ns+=300000;
            if(!strcmp(scenario,"noisy") && b==20 && j<11)return 10080;
            if(!strcmp(scenario,"four") && b==21 && j<20)return 2268;
        }
    } else if(!j)return 10080;
    return d+42*(j%5==0);
}
"""


def build_and_check(root, base):
    source = (root/'latency_only.c').read_text().replace('#include "settling_probe.c"', FAKE)
    binary = base/'build/latency_only'
    subprocess.run(['gcc', '-std=gnu11', '-O2', '-Wall', '-Wextra', '-Werror',
                    '-I'+str(root), '-x', 'c', '-', '-o', str(binary), '-lm'], input=source, text=True, check=True)

    def run(case, target='4200000'):
        mode='latency-only' if case=='ok' else 'latency-only-pilot'
        return subprocess.run([str(binary), mode, '1500000', target,
                               'amd-acpi', '1500000,2800000,4200000', '4199.99', '0-15'],
                              text=True, capture_output=True, env=dict(os.environ, CASE=case), timeout=8)

    assert run('plus75').returncode==0
    assert 'fixed PMU frequency mismatch' in run('plus76').stderr
    for case, expected in [('ok', 1010), ('irregular', 1010), ('constant', 10), ('noisy', 1015.5), ('gap', 1335.5), ('four',1010),
                           ('return_timeout', None), ('return_validation', None),
                           ('baseline', None), ('timeout', None), ('validation', None)]:
        proc = run(case)
        assert proc.returncode == 0, proc.stderr
        rows = list(csv.DictReader(io.StringIO(proc.stdout)))
        n=10000 if case=='ok' else 10
        assert len(rows)==n and len(proc.stdout)<160*n+256
        assert [int(row['trial']) for row in rows] == list(range(n))
        for r in rows:
            if expected:
                assert float(r['confirmed_us'])==expected+40 and float(r['end_us'])==expected+90
                assert float(r['return_end_us'])==100 and int(r['jitter_us']) in range(1000)
                assert int(r['validation_hits'])==(4 if case=='four' else 5)
                assert r['accepted']=='1' and float(r['arrival_us']) == expected, (case, r)
            else:
                assert r['accepted']=='0' and r['arrival_us']=='' and r['reason']==case
    assert run('flat').returncode
    for case in ('zero_cal','zero_trial'):
        proc=run(case)
        assert proc.returncode and 'zero TSC delta' in proc.stderr
    slow=run('slow')
    assert slow.returncode and 'inconsistent fixed ADD durations' in slow.stderr, slow.stderr
    assert slow.stderr.count('LATENCY_FIXED ')==2 and 'LATENCY_CONTROL' not in slow.stderr
    assert run('ok', '4100000').returncode == run('ok', '1500000').returncode == 2

    # Reproduce the runbook example at 0.5 us per sample.
    def example(case):
        return subprocess.run([str(binary),'latency-only-pilot','1500000','3000000','amd-acpi',
                               '1500000,2200000,3000000','3000','0-15'],text=True,capture_output=True,
                              env=dict(os.environ,CASE=case),timeout=8)
    demo=example('example')
    assert demo.returncode==0 and demo.stderr.count('usable=90 hits=80')==2,demo.stderr
    assert 'center=1120.000000 low=1102.580645 high=1138.620690' in demo.stderr
    for row in csv.DictReader(io.StringIO(demo.stdout)):
        assert [float(row[k]) for k in ('arrival_us','confirmed_us','end_us')]==[13.5,53.5,103.5]
        assert row['validation_hits']=='4'
    for case,error in [('example89','invalid latency controls'),('example79','unstable latency controls')]:
        failed=example(case)
        assert failed.returncode and error in failed.stderr,failed.stderr

    def amd(levels='800000,2400000',online='0-127',case='generic',rate='3000',profile='amd-acpi'):
        return subprocess.run([str(binary),'latency-only-pilot','800000','2400000',profile,
                               levels,rate,online],text=True,capture_output=True,
                              env=dict(os.environ,CASE=case),timeout=8)
    assert amd(rate='99').returncode == amd(rate='10001').returncode == 2
    assert amd(profile='epyc9175f').returncode==2
    assert amd(levels='800000,1600000,2400000',online='0-47',rate='4222').returncode==0
    # At 800 MHz the 5% cap still limits the error to 40 MHz.
    assert 'fixed PMU frequency mismatch' in amd(case='plus75').stderr
    assert amd().returncode==0 and amd().stderr.count('LATENCY_PMU ')==2
    for bad in ('800000','800000,2400000,','800000,950000,2400000','800000,2000000'):
        assert amd(levels=bad).returncode==2
    assert amd(online='0-1').returncode==2 and amd(case='pmubad').returncode==1
    print('PASS: moving means, first-window timestamp, return, jitter, gaps, timeouts and PMU gates')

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
static unsigned cpu,khz,requests,count;
static uint64_t clock_ns;
static const char *scenario;
static void ftalat_abort(const char *msg){fprintf(stderr,"%s\n",msg);exit(1);}
static void ftalat_port_init(unsigned c){assert(c==2);scenario=getenv("CASE");if(!scenario)scenario="ok";}
static void pinCPU(unsigned c){assert(c==2);}
static int openFreqSetterFiles(void){return 0;}
static void closeFreqSetterFiles(void){}
static void verify_environment(void){}
static void active_us(unsigned us){clock_ns+=us*1000ULL;}
static uint64_t now_ns(clockid_t id){assert(id==CLOCK_MONOTONIC_RAW);return clock_ns;}
static uint64_t request_frequency(unsigned f){requests++;khz=f;count=0;return clock_ns+=2000;}
static unsigned long loop(void){
    unsigned j=count%100,b=count++/100;
    clock_ns+=500;
    if(!strcmp(scenario,"milan"))return 3294000000UL/khz+j%2;
    if(!strcmp(scenario,"milan24"))return 3078000000UL/khz+j%2;
    if(!strcmp(scenario,"genoa"))return 3240000000UL/khz+j%2;
    if(!strcmp(scenario,"turin"))return (108000000UL/khz+j%2)*42;
    unsigned long d=khz==1500000?3024:khz==2800000?1596:1092;
    if(!strcmp(scenario,"slow") && khz==1500000)d=3528;
    if(!strcmp(scenario,"badq"))return d+1;
    if(!strcmp(scenario,"flat"))return 1596+j%2*42;
    if(requests>2){
        if(requests%2 && !strcmp(scenario,"baseline"))return 2268;
        if(!(requests%2)){
            if(!strcmp(scenario,"timeout") || (b<20 && b!=4))return 2268;
            if(!strcmp(scenario,"validation") && (b==24 || b==25))return 2268;
            if(!strcmp(scenario,"gap") && b==21 && !j)clock_ns+=300000;
            if(!strcmp(scenario,"noisy") && b==20 && j<11)return 10080;
        }
    }
    if(!j)return 10080;
    return d+42*(j%5==0);
}
"""


def build_and_check(root, base):
    source = (root/'latency_only.c').read_text().replace('#include "settling_probe.c"', FAKE)
    binary = base/'build/latency_only'
    subprocess.run(['gcc', '-std=gnu11', '-O2', '-Wall', '-Wextra', '-Werror',
                    '-x', 'c', '-', '-o', str(binary)], input=source, text=True, check=True)

    def run(case, target='4200000'):
        return subprocess.run([str(binary), 'latency-only', '1500000', target,
                               'epyc9175f', '1500000,2800000,4200000', '4199.99'],
                              text=True, capture_output=True, env=dict(os.environ, CASE=case), timeout=8)

    for case, expected in [('ok', 1050), ('noisy', 1100), ('gap', 1450),
                           ('baseline', None), ('timeout', None), ('validation', None)]:
        proc = run(case)
        assert proc.returncode == 0, proc.stderr
        rows = list(csv.DictReader(io.StringIO(proc.stdout)))
        assert len(rows) == 1000 and len(proc.stdout) < 50000
        assert [int(row['trial']) for row in rows] == list(range(1000))
        for r in rows:
            if expected:
                assert r['accepted']=='1' and float(r['arrival_us']) == expected, (case, r)
            else:
                assert r['accepted']=='0' and r['arrival_us']=='' and r['reason']==case
    assert run('badq').returncode and run('flat').returncode
    def turin(*extra, rate='4200', top='4100000', case='turin'):
        return subprocess.run([str(binary),'latency-only-pilot','1600000',top,
                               'epyc9175f','1600000,2700000,'+top,rate,*extra],
                              text=True,capture_output=True,env=dict(os.environ,CASE=case),timeout=8)
    assert turin(rate='4179').returncode == turin(rate='4221').returncode == 0
    assert turin('smt').returncode == turin(rate='4222').returncode == turin(top='4201000').returncode == 2
    assert 'unexpected TSC quantum' in turin(case='badq').stderr
    def fixed(proc):
        rows = [dict(kv.split('=', 1) for kv in line.split()[1:])
                for line in proc.stderr.splitlines() if line.startswith('LATENCY_FIXED ')]
        return {int(r['khz']): float(r['ratio']) for r in rows}
    ok = fixed(run('ok'))
    assert set(ok) == {1500000, 4200000} and all(abs(v - 1) < .03 for v in ok.values()), ok
    # A rejected endpoint is still logged, and the other endpoint is measured before stopping.
    slow = run('slow')
    ratios = fixed(slow)
    assert slow.returncode and 'implausible fixed ADD duration' in slow.stderr, slow.stderr
    assert set(ratios) == {1500000, 4200000} and abs(ratios[1500000] - 3528/3024) < .03, ratios
    assert abs(ratios[4200000] - 1) < .03 and 'LATENCY_CONTROL' not in slow.stderr, slow.stderr
    assert run('ok', '4100000').returncode == run('ok', '1500000').returncode == 2
    # SMT on is accepted only as an explicit final argument for EPYC 7443P.
    def milan24(*extra, profile='epyc7443p'):
        return subprocess.run([str(binary), 'latency-only-pilot', '1500000', '2850000', profile,
                               '1500000,2200000,2850000', '2849.9', *extra],
                              text=True, capture_output=True, env=dict(os.environ, CASE='milan24'), timeout=8)
    assert milan24().returncode == milan24('smt').returncode == 0
    assert milan24('nosmt').returncode == milan24('smt', 'smt').returncode == 2
    assert milan24('smt', profile='epyc7373x').returncode == 2
    # EPYC 9124: three ACPI levels up to its 3.0 GHz base and TSC, no SMT option.
    def genoa(*extra, levels='1500000,2200000,3000000', target='3000000', tsc='2999.9', profile='epyc9124'):
        return subprocess.run([str(binary), 'latency-only-pilot', '1500000', target, profile,
                               levels, tsc, *extra],
                              text=True, capture_output=True, env=dict(os.environ, CASE='genoa'), timeout=8)
    assert genoa().returncode == 0
    assert genoa('smt').returncode == genoa(tsc='3080').returncode == 2
    assert genoa(levels='1500000,2200000,3050000', target='3050000').returncode == 2
    assert genoa(levels='1500000,2200000,3050000', target='3050000', tsc='3049.9',
                 profile='epyc7373x').returncode == 0

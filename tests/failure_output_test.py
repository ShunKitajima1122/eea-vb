#!/usr/bin/env python3
# Run actual runTest/report code with fake frequency, workload, clocks, and timestamp macros.
from pathlib import Path
import subprocess
import tempfile
root=Path(__file__).resolve().parents[1]
source=(root/'patched/main.c').read_text().split('int main(int argc, char** argv)',1)[0]
source=source.replace('#include "loop.h"','static unsigned long loop(void);')
source=source.replace('#include "rdtsc.h"',r'''
static unsigned long long fake_tsc=1000;
#define sync_rdtsc1(v) do {(v)=fake_tsc;fake_tsc+=1000;}while(0)
#define sync_rdtsc2(v) sync_rdtsc1(v)
#define warmup_cpuid() do {}while(0)
#define sync() ((void)0)
''')
stubs=r'''
static unsigned frequency,start_requests;
static int fail_return;
unsigned long long getusec(void){static unsigned long long t;return ++t;}
unsigned long long ftalat_monotonic_us(void){return getusec();}
void setFreq(unsigned cpu,unsigned khz){assert(cpu==2);frequency=khz;if(khz==2800000)start_requests++;}
void waitCurFreq(unsigned cpu,unsigned khz){assert(cpu==2 && khz==frequency);}
static unsigned long loop(void){return frequency==1500000?200:fail_return && start_requests>=3?56:100;}
void ftalat_failure_snapshot(const char *phase,unsigned cpu){fprintf(stderr,"FAKE_DIAGNOSTIC phase=%s cpu=%u\n",phase,cpu);}
void ftalat_abort(const char *message){fprintf(stderr,"FAKE_ABORT %s\n",message);exit(42);}
int main(int argc,char **argv){(void)argv;fail_return=argc>1;runTest(2800000,1500000,2);return 0;}
'''
with tempfile.TemporaryDirectory(prefix='ftalat-failure-output-') as td:
 f=Path(td)/'simulation.c';binary=Path(td)/'simulation'
 f.write_text('#define _GNU_SOURCE\n#include <assert.h>\n'+source+stubs)
 subprocess.run(['gcc','-std=gnu11','-fgnu89-inline','-O1','-ffunction-sections','-Wl,--gc-sections','-Wall','-Wextra','-Werror',
                 '-DNB_REPORT_TIMES=3','-DNB_WAIT_US=0','-I'+str(root/'patched'),str(f),str(root/'patched/ConfInterval.c'),'-o',str(binary),'-lm','-pthread'],check=True)
 def rows(text):
  lines=text.splitlines();index=lines.index('time-long\tabs. time\ttime-short');return [list(map(int,line.split())) for line in lines[index+1:]]
 success=subprocess.run([str(binary)],text=True,capture_output=True)
 assert success.returncode==0,success.stderr
 assert len(rows(success.stdout))==3 and all(r[0]>0 and r[2]>0 for r in rows(success.stdout))
 failure=subprocess.run([str(binary),'fail'],text=True,capture_output=True)
 assert failure.returncode==42,failure.stderr
 data=rows(failure.stdout)
 assert len(data)==2 and data[0][0]>0 and data[0][2]>0 and data[1][0]==data[1][2]==0
 assert '# INCOMPLETE return_failed_trial=1 attempted_rows=2 planned_rows=3' in failure.stdout
 assert 'RETURN_FAILED trial=1' in failure.stderr and 'FAKE_DIAGNOSTIC phase=return-failed cpu=2' in failure.stderr
 print('PASS: actual runTest: complete output; failed return keeps prior trial, invalidates current row and calls diagnostics')

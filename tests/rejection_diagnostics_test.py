#!/usr/bin/env python3
"""Actual runTest: independent rejection causes, unchanged raw output, buffered trace."""
import csv
import io
import subprocess
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
source = (root/'patched/main.c').read_text().split('int main(int argc, char** argv)', 1)[0]
source = source.replace('#include "loop.h"', 'static unsigned long loop(void);')
source = source.replace('#include "rdtsc.h"', r'''
static unsigned long long fake_tsc=1000;
#define sync_rdtsc1(v) do {(v)=fake_tsc;fake_tsc+=1000;}while(0)
#define sync_rdtsc2(v) sync_rdtsc1(v)
#define warmup_cpuid() do {}while(0)
#define sync() ((void)0)
''')
stubs = r'''
static unsigned frequency,requests,calls,mode;
unsigned long long getusec(void){static unsigned long long t;return ++t;}
unsigned long long ftalat_monotonic_us(void){return getusec();}
void setFreq(unsigned cpu,unsigned khz){assert(cpu==2);frequency=khz;requests++;calls=0;}
void waitCurFreq(unsigned cpu,unsigned khz){assert(cpu==2 && khz==frequency);}
static unsigned long loop(void){
 calls++;
 if(requests<=2)return frequency==1500000?200:100;
 if(frequency==1500000){
  if(mode==7 && calls>=2)return 70001; /* Exercise lossless wide-block storage. */
  if(mode==6 && calls>=2 && calls<=7)return 300;
  if(mode==4)return 220; /* Detection limit and target CI mismatch. */
  return calls>1 && (mode==1 || mode==3)?220:200;
 }
 if(mode==5)return 150; /* Fatal return limit. */
 return calls>1 && (mode==2 || mode==3)?104:100;
}
void ftalat_failure_snapshot(const char *phase,unsigned cpu){(void)phase;(void)cpu;}
void ftalat_abort(const char *message){(void)message;exit(42);}
int main(int argc,char **argv){assert(argc==2);mode=(unsigned)atoi(argv[1]);
#if FTALAT_COMPARE_MEDIAN
prefault_comparison(comparison_blocks, sizeof(comparison_blocks), 4096);
assert(atexit(report_validation)==0 && atexit(report_calibration)==0);
#endif
runTest(2800000,1500000,2);return 0;}
'''


def trace(stderr):
    lines=[]
    for line in stderr.splitlines():
        if line.startswith('TRIAL_DIAGNOSTICS,') or line.startswith('TRIAL_DIAGNOSTIC,'):
            lines.append(line.split(',',1)[1])
    return list(csv.DictReader(io.StringIO('\n'.join(lines))))


with tempfile.TemporaryDirectory(prefix='ftalat-rejection-') as td:
    base=Path(td)
    src=base/'test.c'
    src.write_text('#define _GNU_SOURCE\n#include <assert.h>\n'+source+stubs)

    def build(name, enabled, count=3, compare=0):
        binary=base/name
        subprocess.run(['gcc','-std=gnu11','-fgnu89-inline','-O1','-ffunction-sections','-Wl,--gc-sections',
            '-Wall','-Wextra','-Werror',f'-DNB_REPORT_TIMES={count}',f'-DFTALAT_TRIAL_DIAGNOSTICS={enabled}',
            f'-DFTALAT_COMPARE_MEDIAN={compare}',f'-DFTALAT_CAL_SAMPLES={compare}',
            '-DNB_WAIT_US=0','-I'+str(root/'patched'),str(src),str(root/'patched/ConfInterval.c'),
            '-o',str(binary),'-lm','-pthread'],check=True)
        return binary

    normal, diagnostic=build('normal',0),build('diagnostic',1)
    for mode, mask in ((0,0),(1,2),(2,4),(3,6),(4,3),(5,8)):
        before=subprocess.run([str(normal),str(mode)],capture_output=True,text=True,timeout=10)
        after=subprocess.run([str(diagnostic),str(mode)],capture_output=True,text=True,timeout=10)
        assert before.returncode==after.returncode==(42 if mode==5 else 0)
        assert before.stdout==after.stdout, (mode,'Diagnostics changed raw output or acceptance')
        assert 'TRIAL_DIAGNOSTIC' not in before.stderr
        rows=trace(after.stderr)
        assert len(rows)==(1 if mode==5 else 3)
        assert all(int(r['reason_mask'])==mask and int(r['accepted'])==int(mask==0) for r in rows), rows
        assert all(None not in r and len(r)==23 and r['cal_target_low']==r['cal_target_high']=='200'
                   and r['cal_start_low']==r['cal_start_high']=='100' for r in rows)
        assert all(int(r['long_ticks'])>0 and int(r['short_ticks'])>0 for r in rows)
        if mode==5:
            assert rows[0]['start_checked']=='0'
        else:
            assert all(r['target_checked']==r['start_checked']=='1' for r in rows)
        assert f'accepted={3 if mode==0 else 0} ' in after.stderr
    dual=build('dual',1,compare=1)
    for mode, expected_median in ((0, 3), (4, 0), (6, 3), (7, 0)):
        result=subprocess.run([str(dual),str(mode)],capture_output=True,text=True,check=True,timeout=10)
        plain=subprocess.run([str(normal),str(mode)],capture_output=True,text=True,check=True,timeout=10)
        assert '\n'.join(x for x in result.stdout.splitlines()
                         if not x.startswith(('# CALIBRATION_SAMPLE,','# VALIDATION_TRIAL,'))) == plain.stdout.rstrip()
        with (base/'trial-diagnostics.csv').open('w', newline='') as f:
            rows=trace(result.stderr)
            writer=csv.DictWriter(f,fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        (base/'raw.txt').write_text(result.stdout)
        subprocess.run(['python3',str(root/'analyze_median_comparison.py'),str(base),
                        '2500','3','2800000','1500000'],check=True)
        with (base/'median-summary.csv').open() as f:
            counts={r['group']:int(r['count']) for r in csv.DictReader(f)}
        assert counts['median_raw']==expected_median and counts['author_raw']==(3 if mode==0 else 0), counts
        assert counts['median_shift_minus_1']==max(0,expected_median-1)
        assert counts['median_only']==(3 if mode==6 else 0)
        if mode==7:
            with (base/'median-comparison.csv').open() as f:
                assert all(float(r['target_median_ticks'])==70001 for r in csv.DictReader(f))
    bounded=build('bounded',1,300)
    result=subprocess.run([str(bounded),'0'],capture_output=True,text=True,timeout=10)
    assert result.returncode==0 and len(trace(result.stderr))==256
    assert 'attempted=300 accepted=300' in result.stderr and 'trace_rows=256' in result.stderr
    full=build('full',1,100000,compare=1)
    with (base/'raw.txt').open('w') as f:
        result=subprocess.run([str(full),'0'],stdout=f,stderr=subprocess.PIPE,
                              text=True,check=True,timeout=30)
    assert len(trace(result.stderr))==256
    assert 'attempted=100000 accepted=100000' in result.stderr
    subprocess.run(['python3',str(root/'analyze_median_comparison.py'),str(base),
                    '2500','100000','2800000','1500000'],check=True,timeout=30)
    with (base/'median-summary.csv').open() as f:
        counts={r['group']:int(r['count']) for r in csv.DictReader(f)}
    assert counts['author_raw']==counts['median_raw']==100000
    assert counts['author_shift_minus_1']==counts['median_shift_minus_1']==99999
print('PASS: actual rejection diagnostics: target/start CI, both, detection/return limits; identical raw acceptance with trace off/on; bounded 256-row prefix')

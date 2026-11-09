#!/usr/bin/env python3
"""Exercise real acquisition/analysis with fake clocks and counters, no sysfs writes."""
import csv
import io
import os
from pathlib import Path
import runpy
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
analyze = runpy.run_path(str(root/'analyze_frequency_response.py'))['analyze']
source = (root/'frequency_response.c').read_text()
def replace_between(text, begin, end, replacement):
    a = text.index(begin);b = text.index(end, a)
    return text[:a]+replacement+'\n'+text[b:]

fake = r'''
#define _GNU_SOURCE
#define FREQUENCY_RESPONSE_TESTING
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
static uint64_t fake_ns=1000000000ULL,change_at;
static long double fake_aperf;
static unsigned fake_khz=1500000,next_khz,test_requests;
static int is_case(const char *s){const char *c=getenv("RESPONSE_TEST_CASE");return c && !strcmp(c,s);}
static void advance(uint64_t to){
 if(change_at && change_at<=to){
  fake_aperf+=(long double)(change_at-fake_ns)*fake_khz/1000000;
  fake_ns=change_at;fake_khz=next_khz;change_at=0;
 }
 fake_aperf+=(long double)(to-fake_ns)*fake_khz/1000000;fake_ns=to;
}
static uint64_t counter(unsigned selector){advance(fake_ns+100);return is_case("frozen") || (is_case("post-frozen") && test_requests>=4 && !(test_requests%2))?0:(selector?(uint64_t)fake_aperf:fake_ns*42/10);}
'''
source = replace_between(source, 'static uint64_t clock_ns(', '#ifndef FREQUENCY_RESPONSE_TESTING',
                         'static uint64_t clock_ns(clockid_t id){(void)id;advance(fake_ns+100);return fake_ns;}')
source = replace_between(source, 'static void busy_until(', 'static unsigned number(',
                         'static void busy_until(uint64_t deadline){if(deadline>fake_ns)advance(deadline);}')
source = replace_between(source, 'static void environment(', 'static void request(',
                         'static void environment(void){(void)topology;(void)requested;(void)word;}')
source = replace_between(source, 'static void request(', 'static void dump(', r'''
static void request(unsigned khz){
 test_requests++;requested=khz;
 if(test_requests>=4 && !(test_requests%2)){
  if(is_case("never"))return;
  next_khz=khz;change_at=fake_ns+12000000ULL;
 }else{change_at=0;fake_khz=is_case("bad-start") && test_requests>=3?2800000:khz;}
}
''')
source = replace_between(source, 'static void capability(', 'int main(',
                         'static void capability(void){fputs("RDPRU_CHECK pass=1 fake=1\\n",stderr);}')
source = source.replace('if(sched_setaffinity(0,sizeof(mask),&mask))fail("pin CPU2");', '(void)mask;')
source = replace_between(source, '    char fdpath[256];', '    unsigned pre_n=', '    /* Test has no delegated descriptors. */')
source = source.replace('free(records);records=NULL;return 0;', 'fprintf(stderr,"TEST_REQUESTS=%u\\n",test_requests);free(records);records=NULL;return 0;')

with tempfile.TemporaryDirectory(prefix='frequency-response-') as temporary:
    base = Path(temporary);src = base/'probe.c';binary = base/'probe'
    src.write_text(fake+source)
    subprocess.run(['gcc', '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', str(src), '-o', str(binary)], check=True)
    def acquire(start, target, case='', window=100):
        folder = base/f'{start}-{target}-{case or "normal"}-{window}';folder.mkdir()
        result = subprocess.run([str(binary), str(start), str(target), str(window), '2', '50', 'online', 'frequency-response-v1'],
                                env=dict(os.environ, RESPONSE_TEST_CASE=case), capture_output=True, text=True, timeout=10)
        (folder/'windows.csv').write_text(result.stdout)
        if case == 'frozen':
            assert result.returncode != 0 and 'no trials started' in result.stderr
            assert 'FREQUENCY_RESPONSE_COMPLETE' not in result.stderr
            return folder
        assert result.returncode == 0, result.stderr
        assert 'TEST_REQUESTS=6' in result.stderr and 'FREQUENCY_RESPONSE_COMPLETE trials=2 ' in result.stderr
        summary = analyze(folder, start, target, window, 2, 50, 2, 1000)
        with (folder/'response-trials.csv').open() as stream:
            trials = list(csv.DictReader(stream))
        if case == 'post-frozen':
            assert summary[0]['post_quality_unusable'] == 2 and summary[0]['not_observed_in_window'] == 0
            assert summary[0]['usable_trials'] == 0
        elif case == 'never' and start != target:
            assert summary[0]['observed'] == 0 and summary[0]['not_observed_in_window'] == 2
        elif case == 'bad-start':
            assert all(row['baseline_ok'] == '0' for row in trials)
            assert summary[0]['baseline_unusable'] == 2 and summary[0]['observed'] == 0
        else:
            assert summary[0]['observed'] == summary[1]['observed'] == 2
            for row in trials:
                first = float(row['first_window_end_us'])
                assert (window <= first <= window+2) if start == target else (12000 <= first <= 12000+window*2)
                assert float(row['sustained_confirmation_us']) >= first+900
                assert row['baseline_ok'] == '1'
        return folder
    fixtures = {}
    for a, b in ((1500000, 1500000), (2800000, 2800000), (2800000, 1500000), (1500000, 2800000)):
        fixtures[(a, b)] = acquire(a, b)
    acquire(1500000, 2800000, window=50)
    acquire(1500000, 2800000, 'never')
    acquire(1500000, 2800000, 'bad-start')
    acquire(1500000, 2800000, 'frozen')
    acquire(1500000, 2800000, 'post-frozen')
    folder = fixtures[(1500000, 2800000)]
    original = (folder/'windows.csv').read_text()
    for bad in ('\n'.join(original.splitlines()[:-1])+'\n', original.replace('baseline,0,1500000,1,', 'baseline,0,1500000,0,', 1)):
        (folder/'windows.csv').write_text(bad)
        try:
            analyze(folder, 1500000, 2800000, 100, 2, 50, 2, 1000)
            raise AssertionError('corrupt/missing window accepted')
        except ValueError:
            assert (folder/'analysis-status.txt').read_text().startswith('state=failed')
    (folder/'windows.csv').write_text(original)
    # Sequential read skew, frozen/reset counters and CPU preemption are kept
    # as invalid windows instead of being mistaken for a frequency arrival.
    module = runpy.run_path(str(root/'analyze_frequency_response.py'))
    row = {k: v if k == 'phase' else int(v) for k, v in next(csv.DictReader(io.StringIO(original))).items()}
    for changes, reason in (({'b_aperf': row['a_aperf']}, 'counter_zero'),
                            ({'b_mperf': row['a_mperf']-1}, 'counter_zero'),
                            ({'b_thread_ns': row['a_thread_ns']}, 'thread_cpu'),
                            ({'a_after_ns': row['a_before_ns']+200000}, 'counter_read')):
        changed = dict(row, **changes)
        e = module['estimate'](changed, 1000)
        assert not e['valid'] and reason in e['invalid_reason']
    runpy.run_path(str(root/'tests/frequency_response_wrapper_test.py'))['check'](root, fixtures, base/'wrapper')
print('PASS: actual response acquisition phases, delayed up/down, same-frequency controls, start-state exclusion, censored observations, frozen calibration and analyzer corruption/quality rejection')

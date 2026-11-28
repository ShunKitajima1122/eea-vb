#!/usr/bin/env python3
"""Exercise fixed acquisition and the actual runner CSV path without root or hardware."""
import csv
from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
source = (root / 'patched/main.c').read_text().split('void runTest(', 1)[0]
source = source.replace('#include "loop.h"', 'static unsigned long loop(void);')
stubs = r"""
static unsigned requests, calls;
void setFreq(unsigned cpu, unsigned khz) {
    assert(cpu == 2 && khz == 1500000 && ++requests == 1);
}
void waitCurFreq(unsigned cpu, unsigned khz) {
    assert(cpu == 2 && khz == 1500000 && requests == 1);
}
static unsigned long loop(void) { return ++calls <= 10100 ? 2056 : 2200; }
void ftalat_abort(const char *message) { fprintf(stderr, "%s\n", message); exit(2); }
int main(void) {
    int pipes[2];
    const uint64_t counts[] = {10, 100000};
    assert(pipe(pipes) == 0);
    assert(write(pipes[1], counts, sizeof(counts)) == (ssize_t)sizeof(counts));
    close(pipes[1]);
    assert(dup2(pipes[0], 4) == 4);
    if (pipes[0] != 4) close(pipes[0]);
    run_fixed_control(1500000, 2);
    assert(requests == 1 && calls == 10200);
    return 0;
}
"""
runner = (root / 'run_ftalat.sh').read_text()
function = 'run_pair(){' + runner.split('run_pair(){', 1)[1].split('\nif ((ALL));then', 1)[0]
prefix = r"""
set -Eeuo pipefail
ROOT=$1
OUT=$ROOT/out-$2
mkdir "$OUT"
CPU=2 SCOPE=all RT=0 SAMPLES=2 HELPER=unused ticks=2500 BOOST_OFF_ALL=0
BACKGROUND=1500000 CAL_SAMPLES=0 TRIAL_DIAG=0 FIXED_CONTROL=1 FIXED_TIMESTAMPS=$2
die(){ echo "ERROR: $*" >&2; exit 1; }
sudo(){
 cat "$ROOT/source-$FIXED_TIMESTAMPS"
 echo 'HELPER_RESTORATION errors=0 child_status=0' >&2
}
"""

with tempfile.TemporaryDirectory(prefix='ftalat-fixed-control-') as temporary:
    base = Path(temporary)
    src = base / 'test.c'
    src.write_text('#include <assert.h>\n' + source + stubs)
    script = base / 'test.sh'
    script.write_text(prefix + function + '\nrun_pair 2800000 1500000\n')
    for timed in (0, 1):
        exe = base / 'test'
        subprocess.run(['gcc', '-std=gnu11', '-O2', '-DNB_REPORT_TIMES=2',
                        '-DFTALAT_FIXED_CONTROL=1', f'-DFTALAT_FIXED_TIMESTAMPS={timed}',
                        '-I', str(root / 'patched'), str(src),
                        str(root / 'patched/ConfInterval.c'), '-lm', '-o', str(exe)], check=True)
        with (base / f'source-{timed}').open('w') as output:
            subprocess.run([str(exe)], stdout=output, check=True)
        subprocess.run(['bash', str(script), str(base), str(timed)], check=True)
        pair = base / f'out-{timed}/2800000-to-1500000'
        assert 'latency_validated=0' in (pair / 'diagnostic-status.txt').read_text()
        assert not (pair / 'summary.csv').exists()
        with (pair / 'fixed-blocks.csv').open() as stream:
            assert [row['ci_overlap'] for row in csv.DictReader(stream)] == ['1', '0']
        with (pair / 'fixed-samples.csv').open() as stream:
            rows = list(csv.DictReader(stream))
        assert len(rows) == 10200
        assert rows[9999]['phase'] == 'calibration'
        assert rows[10000]['phase'] == 'validation'
        if timed:
            clocks = [int(row['tsc_after']) for row in rows]
            assert all(b > a for a, b in zip(clocks, clocks[1:]))
        else:
            assert all(not row['tsc_after'] for row in rows)
print('PASS: fixed request once, calibration/validation, timestamp modes and diagnostic CSVs')

#!/usr/bin/env python3
# Exercise actual run_pair failure handling with fake sudo and a fake read-only snapshot script.
from pathlib import Path
import subprocess
import tempfile
root=Path(__file__).resolve().parents[1]
runner=(root/'run_ftalat.sh').read_text();function='run_pair(){'+runner.split('run_pair(){',1)[1].split('\nif ((ALL));then',1)[0]
with tempfile.TemporaryDirectory(prefix='ftalat-partial-runner-') as td:
 base=Path(td);(base/'results').mkdir()
 for file in ('plot_results.sh','plot_results.py'):(base/file).write_bytes((root/file).read_bytes())
 subprocess.run(['bash',str(base/'plot_results.sh'),'--check'],check=True,timeout=90)
 (base/'analyze_ftalat.sh').write_text((root/'analyze_ftalat.sh').read_text())
 (base/'production_cpu_preflight.sh').write_text('while (($#));do if [[ $1 == --out ]];then mkdir -- "$2";fi;shift;done\n')
 prefix=r'''
set -Eeuo pipefail
ROOT=$1
OUT=$ROOT/results
CPU=2 SCOPE=core RT=0 SAMPLES=100 HELPER=unused ticks=2500 BOOST_OFF_ALL=0 BACKGROUND='' TRIAL_DIAG=0 CAL_SAMPLES=1 FIXED_CONTROL=0 FIXED_TIMESTAMPS=0 COMPARE_MEDIAN=0
cat_mode=$2
die(){ echo "ERROR: $*" >&2;exit 1; }
sudo(){
 printf '%s\n' "$@" > "$OUT/helper-args.txt"
 if [[ $cat_mode == rows ]];then
  printf 'time-long\tabs. time\ttime-short\n2500 0 2500\n5000 10000 5000\n0 10000 0\n'
 elif [[ $cat_mode == zeros ]];then
  printf 'time-long\tabs. time\ttime-short\n0 0 0\n0 0 0\n0 0 0\n'
  echo 'TRIAL_DIAGNOSTICS,trial,accepted,reason_mask' >&2
  printf 'TRIAL_DIAGNOSTIC,0,0,4\nTRIAL_DIAGNOSTIC,1,0,4\nTRIAL_DIAGNOSTIC,2,0,4\n' >&2
  printf '# CALIBRATION_SAMPLE,target,1500000,0,2054\n# CALIBRATION_SAMPLE,start,2800000,0,1101\n'
  echo 'HELPER_RESTORATION errors=0 child_status=0' >&2
  return 0
 else printf '# No transition rows\n';fi
 echo 'HELPER_RESTORATION errors=0 child_status=7' >&2
 return 7
}
'''
 script=base/'test.sh';script.write_text(prefix+function+'\nrun_pair 2800000 1500000\n')
 proc=subprocess.run(['bash',str(script),str(base),'rows'],capture_output=True,text=True)
 assert proc.returncode==1,(proc.stdout,proc.stderr)
 pair=base/'results/2800000-to-1500000'
 assert 'state=failed' in (pair/'measurement-status.txt').read_text()
 assert (base/'results/after-failure').is_dir()
 assert 'author_shift_minus_1,3,1,' in (pair/'partial-analysis/summary.csv').read_text()
 assert 'diagnostic only' in proc.stderr
 (base/'results-background').mkdir()
 with_background=prefix.replace('OUT=$ROOT/results', 'OUT=$ROOT/results-background').replace(
  "BOOST_OFF_ALL=0 BACKGROUND=''", 'BOOST_OFF_ALL=1 BACKGROUND=1500000').replace('SCOPE=core', 'SCOPE=all')
 script.write_text(with_background+function+'\nrun_pair 2800000 1500000\n')
 proc=subprocess.run(['bash',str(script),str(base),'rows'],capture_output=True,text=True)
 assert proc.returncode==1
 arguments=(base/'results-background/helper-args.txt').read_text()
 assert '--scope\nall\n' in arguments and '--background-khz\n1500000\n' in arguments and '--boost-off-all\n' in arguments
 (base/'results-zeros').mkdir()
 zeros=prefix.replace('OUT=$ROOT/results', 'OUT=$ROOT/results-zeros').replace('TRIAL_DIAG=0', 'TRIAL_DIAG=1')
 script.write_text(zeros+function+'\nrun_pair 2800000 1500000\n')
 proc=subprocess.run(['bash',str(script),str(base),'zeros'],capture_output=True,text=True)
 assert proc.returncode==1
 pair=base/'results-zeros/2800000-to-1500000'
 status=(pair/'measurement-status.txt').read_text()
 assert 'state=failed' in status and 'child_status=0' in status and 'failure_phase=analysis' in status
 assert (base/'results-zeros/after-analysis-failure').is_dir()
 assert (pair/'trial-diagnostics.csv').read_text().splitlines()==['trial,accepted,reason_mask','0,0,4','1,0,4','2,0,4']
 assert 'No accepted trials' in (pair/'latency.svg').read_text()
 assert 'raw_valid,3,0,' in (pair/'summary.csv').read_text()
 assert (pair/'calibration-samples.csv').read_text().splitlines()==[
  'phase,requested_khz,sample_index,ticks','target,1500000,0,2054','start,2800000,0,1101']
 print('PASS: actual runner: partial failure and all-zero analysis failure remain failures; rejection CSV exported and source data retained')

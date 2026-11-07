#!/usr/bin/env python3
# Actual wrapper with fake sysfs/sudo/runner; never performs a real privileged operation.
from pathlib import Path
import os,subprocess,tempfile,time,signal
root=Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory(prefix='ftalat-boost-compare-') as td:
 base=Path(td);fake=base/'sys';policy=fake/'cpufreq/policy2';policy.mkdir(parents=True)
 (fake/'cpu2').mkdir();(fake/'cpu2/cpufreq').symlink_to(policy)
 attrs={'boost':'1','scaling_driver':'acpi-cpufreq','related_cpus':'2','affected_cpus':'2','freqdomain_cpus':'2'}
 for k,v in attrs.items():(policy/k).write_text(v+'\n')
 (fake/'cpufreq/boost').write_text('1\n')
 bindir=base/'bin';bindir.mkdir()
 sudo=bindir/'sudo';sudo.write_text('#!/usr/bin/env bash\nif [[ $1 == -v ]];then exit 0;fi\n[[ $1 == -n ]] && shift\n[[ $1 == -- ]] && shift\nexec "$@"\n');sudo.chmod(0o755)
 wrapper=base/'compare.sh';wrapper.write_text((root/'compare_cpu2_boost_off.sh').read_text().replace('/sys/devices/system/cpu',str(fake)))
 (base/'run_ftalat.sh').write_text(r'''
[[ $(cat "$TEST_BOOST") == 0 ]] || exit 99
if [[ $TEST_MODE == hold ]];then
 sleep 60 & sleeper=$!
 trap 'kill "$sleeper" 2>/dev/null || :;wait "$sleeper" 2>/dev/null || :;exit 143' TERM INT HUP
 wait "$sleeper"
else exit "$TEST_RC";fi
''')
 env=dict(os.environ,PATH=str(bindir)+':'+os.environ['PATH'],TEST_BOOST=str(policy/'boost'))
 for rc in [0,42]:
  dest=base/f'result-{rc}'
  proc=subprocess.run(['bash',str(wrapper),str(dest)],env=dict(env,TEST_MODE='exit',TEST_RC=str(rc)),text=True,capture_output=True,timeout=5)
  assert proc.returncode==rc,(proc.returncode,proc.stderr)
  assert (policy/'boost').read_text().strip()=='1' and (fake/'cpufreq/boost').read_text().strip()=='1'
  assert (dest/'boost-during.txt').read_text().strip()=='0' and (dest/'boost-after.txt').read_text().strip()=='1'
  assert 'BOOST_RESTORATION errors=0' in proc.stderr
 dest=base/'result-term'
 proc=subprocess.Popen(['bash',str(wrapper),str(dest)],env=dict(env,TEST_MODE='hold',TEST_RC='0'),text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
 for _ in range(100):
  if (dest/'boost-during.txt').exists():break
  time.sleep(.01)
 else:raise AssertionError('comparison did not start')
 proc.send_signal(signal.SIGTERM);out,err=proc.communicate(timeout=5)
 assert proc.returncode==143,(out,err)
 assert (policy/'boost').read_text().strip()=='1' and 'BOOST_RESTORATION errors=0' in err
 (policy/'related_cpus').write_text('2 3\n')
 proc=subprocess.run(['bash',str(wrapper),str(base/'wide')],env=dict(env,TEST_MODE='exit',TEST_RC='0'),text=True,capture_output=True,timeout=5)
 assert proc.returncode!=0 and 'refusing a wider scope' in proc.stderr
 assert (policy/'boost').read_text().strip()=='1'
 print('PASS: CPU2-only Boost comparison: normal/failure/TERM restoration, global boost unchanged, wider policy rejected (all fake APIs)')

#!/usr/bin/env python3
"""Actual wrapper with fake sudo/helper/monitor and sysfs; no privileged operations."""
import csv
import hashlib
import io
import os
import subprocess
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory(prefix='global-boost-wrapper-') as td:
    base = Path(td)
    fake = base / 'sys'
    policy = fake / 'cpufreq/policy2'
    policy.mkdir(parents=True)
    (fake / 'cpu2/topology').mkdir(parents=True)
    (fake / 'cpu2/cpufreq').symlink_to(policy)
    for name in ('related_cpus', 'affected_cpus', 'freqdomain_cpus'):
        (policy / name).write_text('2\n')
    (fake / 'cpu2/topology/thread_siblings_list').write_text('2\n')
    cpuinfo = base / 'cpuinfo'
    cpuinfo.write_text('processor : 2\nvendor_id : AuthenticAMD\ncpu family : 26\nmodel : 2\nmodel name : AMD EPYC 9175F 16-Core Processor\n')
    (base/'cpu_identity.py').write_text((root/'cpu_identity.py').read_text().replace('/proc/cpuinfo',str(base/'cpuinfo')))
    helper = base / 'helper'
    helper.write_text('''#!/usr/bin/env bash
if [[ $1 == --version ]];then echo ftalat-privsep-3-background;exit;fi
[[ " $* " == *' --boost-off-all '* && " $* " == *' --scope all '* && " $* " == *" --background-khz ${TEST_BACKGROUND:-1500000} "* ]] || exit 91
echo 'BOOST_RESTORATION errors=0' >&2
echo 'HELPER_RESTORATION errors=0 child_status=0' >&2
while [[ $1 != -- ]];do shift;done
shift
# A /proc PID-bound FD stands in for a task-bound perf FD: exec preserves its
# owner PID, whereas timeout -> fork -> Python would measure the wrong process.
exec 4< /proc/$$/stat
exec "$@"
''')
    helper.chmod(0o755)
    (base / 'build').mkdir()
    (base / 'build/ftalat_cpufreq_helper').write_bytes(helper.read_bytes())
    bindir = base / 'bin'
    bindir.mkdir()
    (bindir / 'sudo').write_text('''#!/usr/bin/env bash
[[ $1 == -v ]] && exit 0
[[ $1 == -n ]] && shift
[[ $1 == -- ]] && shift
exec "$@"
''')
    (bindir / 'sudo').chmod(0o755)
    (base / 'run_ftalat.sh').write_text('''#!/usr/bin/env bash
[[ $1 == --build-only ]] && exit 0
[[ " $* " == *' --boost-off-all '* && " $* " == *' --scope all '* && " $* " == *" --background-khz ${TEST_BACKGROUND:-1500000} "* ]] || exit 92
printf '%s\n' "$*" >> "$TEST_BASE/measurement-command.txt"
''')
    (base / 'production_cpu_preflight.sh').write_text('while (($#));do if [[ $1 == --out ]];then mkdir "$2";break;fi;shift;done\n')
    (base / 'global_boost_probe.py').write_text('''import os,sys
from pathlib import Path
assert sys.argv[-1] == os.environ.get('TEST_BACKGROUND', '1500000')
owner=int(os.readlink('/proc/self/fd/4').split('/')[2])
assert owner==os.getpid(), 'Delegated task counter belongs to a different process'
print((Path(__file__).parent/'fixture-static.csv').read_text(),end='')
print('STATIC_CHECK pass=1; task-bound FD owner PID matches workload PID',file=sys.stderr)
''')
    (base / 'check_global_boost_msr.py').write_bytes((root / 'check_global_boost_msr.py').read_bytes())
    data = io.StringIO()
    writer = csv.writer(data)
    writer.writerow(('monotonic_ns', 'governor', 'requested_khz', 'policy_boost', 'cpb_dis_bit25', 'mperf_delta', 'nominal_based_khz', 'pstate_command', 'pstate_status_code'))
    steady = io.StringIO()
    sw = csv.writer(steady)
    sw.writerow(('stage', 'window', 'requested_khz', 'accepted', 'window_start_ns', 'window_end_ns', 'background_ok'))
    for i, target in enumerate((2800000, 1500000, 2800000)):
        expected = 1 if target == 2800000 else 2
        for j in range(40):
            writer.writerow((i * 4_000_000_000 + j * 100_000_000, 'userspace', target, 0, 1, 420000000, target, expected, expected))
        for j in range(10):
            start = i * 4_000_000_000 + 1_000_000_000 + j * 300_000_000
            sw.writerow((i + 1, j, target, 1, start, start + 300_000_000, 1))
    (base / 'fixture.csv').write_text(data.getvalue())
    (base / 'fixture-static.csv').write_text(steady.getvalue())
    (base / 'monitor_cpu2_control_state.sh').write_text('echo READ_ONLY_MONITOR_READY >&2\ncat "$TEST_BASE/fixture.csv"\n')
    digest = hashlib.sha256((base / 'global_boost_probe.py').read_bytes()).hexdigest()
    (base / 'SHA256SUMS').write_text(digest + '  global_boost_probe.py\n')
    source = (root / 'experiment_background_low.sh').read_text()
    source = source.replace('/sys/devices/system/cpu', str(fake)).replace('/usr/local/libexec/ftalat-cpufreq-helper', str(helper))
    source = source.replace('/proc/cpuinfo', str(cpuinfo)).replace('/dev/cpu/2/msr', '/dev/null')
    # Delay background redirection itself to reproduce the missing readiness-log race.
    launch = 'bash "$ROOT/monitor_cpu2_control_state.sh" 20 > "$OUT/msr.csv" 2> "$OUT/msr-monitor.log" &'
    assert launch in source
    source = source.replace(launch, '( sleep 0.15; ' + launch[:-1] + ') &')
    wrapper = base / 'experiment_global_boost_off.sh'
    wrapper.write_text(source)
    env = dict(os.environ, PATH=str(bindir) + ':' + os.environ['PATH'], TEST_BASE=str(base))

    def run(*args):
        return subprocess.run(['bash', str(wrapper), *map(str, args)], env=env, capture_output=True, text=True, timeout=15)

    checkdir = base / 'check'
    proc = run('--check', checkdir)
    assert proc.returncode == 0, (proc.stdout, proc.stderr)
    assert 'No such file or directory' not in proc.stderr, proc.stderr
    assert (checkdir / 'exit-status.txt').read_text().strip() == '0'
    proc = run('--measure', checkdir, base / 'measurement')
    assert proc.returncode == 0, (proc.stdout, proc.stderr)
    calls = (base / 'measurement-command.txt').read_text().splitlines()
    assert len(calls) == 2 and '--from-khz 2800000 --to-khz 1500000' in calls[0] and '--from-khz 1500000 --to-khz 2800000' in calls[1]
    assert all('--scope all' in s and '--background-khz 1500000' in s for s in calls)
    assert all('--trial-diagnostics' not in s for s in calls)
    (base / 'measurement-command.txt').unlink()
    proc = run('--diagnose', checkdir, base / 'diagnosis')
    assert proc.returncode == 0, (proc.stdout, proc.stderr)
    calls = (base / 'measurement-command.txt').read_text().splitlines()
    assert len(calls) == 1 and '--trial-diagnostics' in calls[0] and '--from-khz 2800000 --to-khz 1500000' in calls[0]
    (base / 'measurement-command.txt').unlink()
    (checkdir / 'exit-status.txt').write_text('1\n')
    assert run('--measure', checkdir, base / 'refused-failure').returncode != 0
    assert not (base / 'measurement-command.txt').exists()
    (checkdir / 'exit-status.txt').write_text('0\n')
    original_identity = (checkdir / 'identity.txt').read_text()
    (checkdir / 'identity.txt').write_text('old boot or different source\n')
    assert run('--measure', checkdir, base / 'refused-stale').returncode != 0
    assert not (base / 'measurement-command.txt').exists()
    (checkdir / 'identity.txt').write_text(original_identity)
    (checkdir / 'conditions.txt').write_text('protocol=old-core-only\n')
    assert run('--measure', checkdir, base / 'refused-old-protocol').returncode != 0
    assert not (base / 'measurement-command.txt').exists()
    # Both check and measure must forward the selected background, and reject a mismatched gate.
    env['TEST_BACKGROUND']='2800000'
    highcheck=base/'high-check'
    proc=run('--background-khz','2800000','--check',highcheck)
    assert proc.returncode==0,(proc.stdout,proc.stderr)
    assert 'background_khz=2800000' in (highcheck/'conditions.txt').read_text()
    assert run('--measure',highcheck,base/'wrong-background').returncode!=0
    proc=run('--background-khz','2800000','--measure',highcheck,base/'high-measure')
    assert proc.returncode==0,(proc.stdout,proc.stderr)
    assert all('--background-khz 2800000' in line for line in (base/'measurement-command.txt').read_text().splitlines())
    env.pop('TEST_BACKGROUND')
    # Negative control: restore the v5 timeout wrapper and prove the PID check fails.
    direct = '-- /usr/bin/python3 -I -B \\\n'
    assert direct in source
    wrapper.write_text(source.replace(direct, '-- /usr/bin/timeout 25s /usr/bin/python3 -I -B \\\n'))
    proc = run('--check', base / 'old-timeout-regression')
    assert proc.returncode != 0
    assert 'Delegated task counter belongs to a different process' in (base / 'old-timeout-regression/helper.log').read_text()
print('PASS: actual background-low wrapper: all-policy/background options, both directed pilots, task-FD identity, old/failed/stale gate rejection')

#!/usr/bin/env python3
"""Wrapper integration driven by actual fake-C output from adapted_test.py."""
import hashlib
import runpy
import csv
import xml.etree.ElementTree as ET
import os
import subprocess
from pathlib import Path


def check(root, fixtures, base):
    base.mkdir();sysroot=base/'sys';policy=sysroot/'cpufreq/policy2';policy.mkdir(parents=True)
    (sysroot/'cpu2/topology').mkdir(parents=True);(sysroot/'cpu2/cpufreq').symlink_to(policy)
    for name in ('related_cpus','affected_cpus','freqdomain_cpus'):(policy/name).write_text('2\n')
    (sysroot/'cpu2/topology/thread_siblings_list').write_text('2\n')
    for i in range(16):
        cpu=sysroot/f'cpu{i}'
        p=sysroot/f'cpufreq/policy{i}'
        if i!=2:
            p.mkdir()
            (cpu/'topology').mkdir(parents=True)
            (cpu/'cpufreq').symlink_to(p)
            (cpu/'topology/thread_siblings_list').write_text(str(i))
            for key in ('related_cpus','affected_cpus','freqdomain_cpus'):
                (p/key).write_text(str(i))
        (cpu/'topology/physical_package_id').write_text('0')
        (cpu/'topology/core_id').write_text(str(i))
        (p/'boost').write_text('1')
        for key,value in dict(scaling_available_frequencies='4200000 2800000 1500000',
                              scaling_min_freq='1500000',scaling_max_freq='4200000',
                              scaling_driver='acpi-cpufreq',scaling_available_governors='userspace').items():
            (p/key).write_text(value)
    (sysroot/'cpufreq/boost').write_text('1')
    (sysroot/'online').write_text('0-15\n')
    (base/'cpuinfo').write_text('processor : 2\nvendor_id : AuthenticAMD\ncpu family : 26\nmodel : 2\nmodel name : AMD EPYC 9175F 16-Core Processor\nflags : lm constant_tsc nonstop_tsc rdtscp msr\n')
    (base/'cpu_identity.py').write_text((root/'cpu_identity.py').read_text().replace('/proc/cpuinfo',str(base/'cpuinfo')))
    (base/'boot_id').write_text('fake-boot\n');(base/'build').mkdir();(base/'bin').mkdir()
    def executable(path,text):path.write_text(text);path.chmod(0o755)
    (base/'budget').write_text('950000\n')
    (base/'period').write_text('1000000\n')
    helper=base/'helper'
    executable(helper,'''#!/usr/bin/env bash
[[ $1 == --version ]] && { echo ftalat-privsep-3-background;exit; }
[[ " $* " == *' --scope all '* && " $* " == *" --background-khz ${TEST_BACKGROUND:-1500000} "* && " $* " == *' --boost-off-all '* ]] || exit 91
if [[ " $* " == *' --cycles-times '* || " $* " == *' --no-cycles '* ]];then
 online=$(cat "$TEST_BASE/sys/online")
 echo "HELPER pid=1 caller_uid=1000 scope=all policies=$((${online#*-}+1)) recovery=test" >&2
fi
rt=${TEST_RT:-0}
[[ " $* " == *" --rt-priority $rt "* ]] || exit 92
echo "SCHEDULING requested_rt_priority=$rt" >&2
fd=4
if [[ " $* " == *' --no-cycles '* ]];then fd=none;fi
echo "MEASUREMENT uid=1000 euid=1000 cpu=2 scheduler=$((rt>0)) priority=${OBSERVED_RT:-$rt} fd_frequency=3 fd_cycles=$fd" >&2
echo called >> "$TEST_BASE/called"
while [[ $1 != -- ]];do shift;done
shift
printf '%s\n' "${*:2}" >> "$TEST_BASE/child-args"
"$@";rc=$?
echo "BOOST_RESTORATION errors=${TEST_RESTORE_FAIL:-0}" >&2
echo "HELPER_RESTORATION errors=${TEST_POLICY_FAIL:-0} child_status=$rc" >&2
exit "$rc"
''')
    (base/'build/ftalat_cpufreq_helper').write_bytes(helper.read_bytes())
    executable(base/'bin/sudo','''#!/usr/bin/env bash
[[ $1 == -v ]] && exit 0
[[ $1 == -n ]] && shift
[[ $1 == -- ]] && shift
exec "$@"
''')
    executable(base/'bin/stat','#!/usr/bin/env bash\n[[ $2 == %u ]] && { echo 0;exit; }\necho "${TEST_PERMISSIONS:-755}"\n')
    executable(base/'bin/objdump','#!/usr/bin/env bash\necho fake-disassembly\n')
    (base/'run_ftalat.sh').write_text('[[ $1 == --build-only ]]\n')
    (base/'build_adapted_ftalat.sh').write_text('exit 0\n')
    (base/'production_cpu_preflight.sh').write_text('while (($#));do if [[ $1 == --out ]];then mkdir "$2";touch "$2/cpufreq.txt";break;fi;shift;done\n')
    executable(base/'build/tsc_calibrate','#!/usr/bin/env bash\necho sample,elapsed_ns,tsc_ticks,ticks_per_us\necho tsc_ticks_per_us=${TEST_RATE:-4200} >&2\n')
    executable(base/'build/adapted_ftalat','''#!/usr/bin/env bash
[[ ${TEST_CHILD_FAIL:-0} == 0 ]] || exit 1
if [[ $1 == trace-30ms* ]];then
 export ADAPTED_TEST_CASE=${TEST_TRACE_CASE:-17}
 exec "$TEST_BASE/../pilot" "$@"
fi
if [[ $1 == grid-sweep* ]];then
 export ADAPTED_TEST_CASE=16 TEST_BACKGROUND=1500000
 exec "$TEST_BASE/../pilot" "$@"
fi
direction=forward;[[ $2 != 1500000 ]] || direction=reverse
source_dir="$TEST_FIXTURES/$1-$direction"
if [[ $1 == grid-latency ]];then
 [[ $# == 4 ]] || exit 94
 cp "$source_dir/grid-control.csv" "$4" || exit 95
 cat "$source_dir/probe.csv"
 echo "TRACE_COMPLETE trials=10 start_khz=$2 target_khz=$3 duration_us=20000" >&2
 exit 0
fi
[[ $7 == ${TEST_BACKGROUND:-1500000} ]] || exit 93
if [[ ${8:-} == --compare-median ]];then source_dir="$TEST_FIXTURES/dual-$direction";fi
if [[ ${TEST_NO_SAMPLES:-0} == 1 && $1 == iqr-stable && $direction == forward ]];then source_dir="$TEST_FIXTURES/no-samples";fi
cat "$source_dir/probe.csv"
cp "$source_dir/calibration-samples.csv" "$4"
cp "$source_dir/raw.txt" "$5"
cp "$source_dir/trials.csv" "$6"
if [[ -n ${9:-} ]];then cp "$source_dir/post.csv" "$9";fi
[[ ${TEST_CORRUPT:-0} == 0 ]] || printf 'broken\n' > "$6"
echo "ADAPTED_MODE version=9 strategy=$1 start_khz=$2 target_khz=$3 trials=100 paper_equivalent=0" >&2
echo "ADAPTED_COMPLETE trials=100 strategy=$1 paper_equivalent=0 probe_rows=566" >&2
''')
    for name in ('amd_step.sh','amd_acpi.h','amd_calibration.h','adapted_ftalat.c','settling_probe.c','METHODS-ja.md','analyze_adapted.py','summarize_settling.py','analyze_median_comparison.py','analyze_post.py','plot_results.sh','plot_results.py','grid_latency.py','EPYC9175F-GRID-ja.md','grid_sweep.py','EPYC9175F-SWEEP-ja.md','latency_only.c','EPYC-LATENCY-ja.md'):
        (base/name).write_bytes((root/name).read_bytes())
    (base/'EPYC-30MS-ja.md').write_bytes((root/'EPYC-30MS-ja.md').read_bytes())
    (base/'voltage_trace.py').write_text((root/'voltage_trace.py').read_text().replace('/sys/class/hwmon',str(base/'hwmon')))
    (base/'SHA256SUMS').write_text(hashlib.sha256((base/'adapted_ftalat.c').read_bytes()).hexdigest()+'  adapted_ftalat.c\n')
    text=(root/'experiment_adapted.sh').read_text().replace('/sys/devices/system/cpu',str(sysroot)).replace('/proc/cpuinfo',str(base/'cpuinfo'))
    text=text.replace('/proc/sys/kernel/random/boot_id',str(base/'boot_id')).replace('/usr/local/libexec/ftalat-cpufreq-helper',str(helper))
    text=text.replace('for directory in / /usr /usr/local /usr/local/libexec;do','for directory in "$ROOT";do')
    text=text.replace('/proc/sys/kernel/sched_rt_runtime_us',str(base/'budget'))
    text=text.replace('/proc/sys/kernel/sched_rt_period_us',str(base/'period'))
    text=text.replace('a=os.sched_getaffinity(0)','a={0,2}')
    text=text.replace('/dev/cpu/$i/msr','/dev/null')
    wrapper=base/'experiment_adapted.sh';wrapper.write_text(text)
    checkdir=base/'check';checkdir.mkdir()
    identity=subprocess.check_output(['uname','-r'],text=True)+'fake-boot\n'
    identity+=subprocess.check_output(['sha256sum',str(helper),str(base/'SHA256SUMS')],text=True)
    (checkdir/'identity.txt').write_text(identity)
    (checkdir/'conditions.txt').write_text('protocol=background-low-v1\ncpu=2\nscope=all\nbackground_khz=1500000\nsequence=2800000,1500000,2800000\nboost=off\nrt_priority=0\n')
    (checkdir/'exit-status.txt').write_text('0\n')
    (checkdir/'helper.log').write_text('STATIC_CHECK pass=1; test\nBOOST_RESTORATION errors=0\nHELPER_RESTORATION errors=0 child_status=0\n')
    (checkdir/'msr-check.txt').write_text('MSR_STATIC_CHECK pass=1 reference_khz=4200000\n')
    env=dict(os.environ,PATH=str(base/'bin')+':'+os.environ['PATH'],TEST_BASE=str(base),TEST_FIXTURES=str(fixtures),EPYC_VOLTAGE='auto')
    def run(name,mode='--compare',**extra):
        return subprocess.run(['bash',str(wrapper),mode,str(checkdir),str(base/name)],env=dict(env,**extra),capture_output=True,text=True,timeout=30)
    def dual(name,rt,observed):
        return subprocess.run(['bash',str(wrapper),'--rt-priority',rt,'--compare-median','--wait-5ms',str(checkdir),str(base/name)],
            env=dict(env,TEST_RT=rt,OBSERVED_RT=observed),capture_output=True,text=True,timeout=30)
    for sub in ('before','after'):
        (checkdir/sub).mkdir()
        (checkdir/sub/'cpufreq.txt').touch()
    (checkdir/'after/cpufreq.txt').write_text('unrestored')
    p=run('reject-check','--trace-30ms')
    assert p.returncode and not (base/'called').exists()
    (checkdir/'after/cpufreq.txt').write_text('')
    def check_amd(*args):
        return subprocess.run(['bash',str(wrapper),*map(str,args)],
                              env=env,capture_output=True,text=True,timeout=60)
    def cpu_tag():
        return subprocess.check_output(['python3','-I','-B',str(base/'cpu_identity.py'),
                                        'amd-acpi','2','--slug'],text=True).strip()
    static=base/'static'
    table=policy/'scaling_available_frequencies'
    table.write_text('2800000 1500000')
    assert 'directions=2' in check_amd('--trace-30ms-check').stdout
    blocked=check_amd('--trace-30ms-pilot',static)
    assert blocked.returncode and not static.exists()
    assert 'Step 2 (pilot) FAILED' in blocked.stderr and 'Next action:' in blocked.stderr
    assert check_amd('--trace-30ms',checkdir,base/'forbidden').returncode
    table.write_text('4200000 1500000')
    assert 'directions=2' in check_amd('--trace-30ms-check').stdout
    table.write_text('4200000 2800000 1500000')
    p=check_amd('--trace-30ms-check')
    assert p.returncode==0 and not (base/'called').exists(),(p.stdout,p.stderr)
    assert p.stderr.rstrip().endswith('Step 1 (preparation) PASSED')
    assert run('bad-clock','--grid-latency',TEST_RATE='4000').returncode
    assert not (base/'called').exists()
    (policy/'scaling_max_freq').write_text('2800000')
    assert run('limit','--grid-sweep-pilot').returncode and not (base/'called').exists()
    (policy/'scaling_max_freq').write_text('4200000')
    pilot=base/'sweep-pilot'
    p=subprocess.run(['bash',str(wrapper),'--grid-sweep-pilot',str(checkdir),str(pilot)],
                     env=env,capture_output=True,text=True,timeout=120)
    assert p.returncode==0,(p.stderr,p.stdout)
    with (pilot/'difference-summary.csv').open() as f:
        rows=list(csv.DictReader(f))
        assert len(rows)==6 and all(r['accepted']=='10' for r in rows)
    ET.parse(pilot/'difference-latency.svg')
    for stem in ('trace-frequency','trace-execution','trace-ticks','trace-cycles','grid-latency','grid-histogram'):
        ET.parse(pilot/'4200-to-1500'/(stem+'.svg'))
    def full_run(name):
        return subprocess.run(['bash',str(wrapper),'--grid-sweep',str(checkdir),str(base/name),str(pilot)],
                              env=dict(env,TEST_RESTORE_FAIL='1'),capture_output=True,text=True,timeout=30)
    assert full_run('failed-restore').returncode
    assert 'trials_per_condition=100' in (base/'failed-restore/settings.txt').read_text().splitlines()
    assert len((base/'failed-restore/plan.txt').read_text().splitlines())==6
    assert (base/'called').read_text().count('called')==7
    (pilot/'difference-summary.csv').write_text('bad\n')
    assert full_run('missing-data').returncode and (base/'called').read_text().count('called')==7
    p=run('grid','--grid-latency')
    assert p.returncode==0,(p.stderr,p.stdout)
    for d in ('forward','reverse'):
        folder=base/'grid/grid-latency'/d
        for stem in ('grid-latency','grid-latency-lag','trace-frequency','trace-cycles','trace-ticks'):
            ET.parse(folder/(stem+'.svg'))
        with (folder/'grid-trials.csv').open() as stream:
            trials=list(csv.DictReader(stream))
        assert len(trials)==10 and all(t['accepted']=='1' and 11900<float(t['arrival_us'])<12200
            and float(t['confirmed_us'])<float(t['validation_end_us']) for t in trials)
        with (folder/'trace-blocks.csv').open() as stream:
            first=next(csv.DictReader(stream))
            assert float(first['execution_ns'])==float(first['mean_ticks'])/4.2
    cpuinfo=(base/'cpuinfo').read_text()
    (base/'cpuinfo').write_text(cpuinfo.replace('model : 2','model : 3'))
    assert run('bad-model','--grid-latency').returncode and not (base/'bad-model').exists()
    (base/'cpuinfo').write_text(cpuinfo)
    def test_trace(run_trace,levels,tag,count):
        pilot=base/(tag+'-trace-pilot')
        for mode,n,dest,prior in [('trace-30ms-pilot',2,pilot,[]),('trace-30ms',10,base/(tag+'-trace-main'),[pilot])]:
            result=run_trace('--'+mode,*prior,dest)
            assert result.returncode==0,(result.stdout,result.stderr)
            assert (dest/'EPYC-30MS-ja.md').exists()
            settings=(dest/'settings.txt').read_text().splitlines()
            assert {'method=amd_trace_v3','warmup_us=40000','scope=all','boost=off',
                    f'online_cpus=0-{count-1}','smt=on' if count in (32,48) else 'smt=off'} <= set(settings)
            assert {p.name for p in (dest/mode).iterdir()}=={f'{a}-to-{b}' for a in levels for b in levels if a!=b}
            for d in (dest/mode).iterdir():
                start,target=map(int,d.name.split('-to-'))
                log=(d/'helper.log').read_text()
                assert 'uid=nonroot euid=nonroot' in log and 'uid=1000' not in log
                assert log.count('GRID_WAIT trial=')==n and f'TEST_REQUESTS={2*n+4}' in log
                assert log.count('TRACE_CHECK khz=')==2 and (d/'tick-model.csv').is_file()
                assert (d/'trace-30ms.png').is_file()
                assert (d/'trace-latency-ticks.png').stat().st_size>0
                assert 'unavailable' in (d/'voltage-status.json').read_text()
                with (d/'trace-trials.csv').open() as f:
                    rows=list(csv.DictReader(f))
                assert len(rows)==n and all(r['quality_ok']=='1' for r in rows)
                assert all(0<=float(r['first_us'])<5 and float(r['last_us'])>=30000 for r in rows)
                with (d/'trace-blocks.csv').open() as f:
                    blocks=list(csv.DictReader(f))
                assert not {'ticks_gcd','ticks_1638','ticks_1680'} & blocks[0].keys()
                assert {'mean_ticks','median_ticks','latency_ticks'} <= blocks[0].keys()
                rate=float(next(v.split('=')[1] for v in settings if v.startswith('tsc_ticks_per_ns=')))
                assert abs(float(blocks[0]['execution_ns'])*rate-float(blocks[0]['mean_ticks']))<1e-6
                assert blocks[-1]['valid']=='0'
                with (d/'trace-100us.csv').open() as f:
                    bins=list(csv.DictReader(f))
                assert len(bins)==300 and abs(float(bins[0]['estimated_mhz'])/target-1)<.05
                title=''.join(ET.parse(d/'trace-frequency.svg').getroot().itertext())
                assert 'Estimated frequency (MHz)' in title and 'Time from request write completion (ms)' in title
                assert f'{start} → {target} MHz' in title and f'n = {n}' in title
                assert (d/'trace-frequency.png').stat().st_size>0
        print('PASS: shared EPYC 30 ms pilot and main',tag)
        return pilot
    # Policy 15 removes all three old defaults. CPU2 alone has more choices.
    for i in range(16):
        table=sysroot/f'cpufreq/policy{i}/scaling_available_frequencies'
        table.write_text('4201000 4100000 2700000 2200000 1600000' +
                         (' 4200000 2800000 1500000' if i!=15 else ''))
    for mode in ('--trace-30ms-check','--latency-only-check'):
        result=check_amd(mode)
        assert result.returncode==0 and 'levels_khz=1600000,2700000,4100000 background_khz=1600000' in result.stdout
    common=table.read_text()
    table.write_text('4100000 1600000')
    assert all('directions=2' in check_amd(mode).stdout for mode in ('--trace-30ms-check','--latency-only-check'))
    table.write_text('1600000')
    assert check_amd('--trace-30ms-check').returncode and check_amd('--latency-only-check').returncode
    table.write_text(common)
    def run9175(*args):
        return subprocess.run(['bash',str(wrapper),'--allow-global',*map(str,args)],
            env=dict(env,TEST_BACKGROUND='1600000',TEST_TRACE_CASE='20',TEST_RATE='3900'),capture_output=True,text=True,timeout=180)
    pilot9175=test_trace(run9175,(1600,2700,4100),'9175',16)
    assert 'tsc_ticks_per_ns=3.900000000' in (pilot9175/'settings.txt').read_text()
    for table in sysroot.glob('cpufreq/policy*/scaling_available_frequencies'):
        table.write_text('4200000 2800000 1500000')
    assert run9175('--trace-30ms',pilot9175,base/'changed-table').returncode
    p=subprocess.run(['bash',str(wrapper),'--rt-priority','99','--trace-30ms',str(checkdir),str(base/'bad-rt')],
                     env=env,capture_output=True,text=True)
    assert p.returncode and not (base/'bad-rt').exists()
    for rt in ('0','99'):
        name='dual-'+rt
        p=dual(name,rt,rt);assert p.returncode==0,p.stderr
        graph=ET.parse(base/name/'wait-5ms/reverse/latency.svg')
        assert '99 / 100 accepted' in ''.join(graph.getroot().itertext())
        assert (base/name/'wait-5ms/reverse/latency.png').read_bytes().startswith(b'\x89PNG\r\n\x1a\n')
        assert ('rt_priority='+rt) in (base/name/'conditions.txt').read_text()
        assert 'rt_priority=0' in (base/name/'check-conditions.txt').read_text()
        assert 'median_shift_minus_1,100,99,' in (base/name/'wait-5ms/reverse/median-summary.csv').read_text()
    for rt in ('0','99'):
        post=base/('post'+rt)
        p=subprocess.run(['bash',str(wrapper),'--rt-priority',rt,'--post-5ms','--wait-5ms',str(checkdir),str(post)],
                         env=env,capture_output=True,text=True,timeout=30)
        if rt=='0':
            assert p.returncode==0 and p.stdout.count('confirmed=100/100')==2,(p.stdout,p.stderr)
        else:assert p.returncode!=0 and not post.exists()
    assert dual('mismatch','99','0').returncode==1
    assert not (base/'mismatch/wait-5ms/reverse').exists()
    assert dual('bad-rt','100','100').returncode==2
    for budget in ('-1','0','1000000'):
        (base/'budget').write_text(budget)
        assert dual('unsafe-budget','99','99').returncode==1 and not (base/'unsafe-budget').exists()
    p=run('complete');assert p.returncode==0,p.stderr
    assert len((base/'complete/comparison.csv').read_text().splitlines())==5
    assert 'state=complete' in (base/'complete/comparison-status.txt').read_text()
    p=run('no-samples',TEST_NO_SAMPLES='1');assert p.returncode==2,(p.stdout,p.stderr)
    assert len((base/'no-samples/comparison.csv').read_text().splitlines())==5
    ET.parse(base/'no-samples/iqr-stable/forward/latency.svg')
    assert 'state=no_samples' in (base/'no-samples/comparison-status.txt').read_text()
    for name,extra in (('restore-failed',{'TEST_RESTORE_FAIL':'1'}),('child-failed',{'TEST_CHILD_FAIL':'1'}),('corrupt',{'TEST_CORRUPT':'1'})):
        calls=(base/'called').read_text().count('called')
        p=run(name,**extra);assert p.returncode!=0
        assert 'state=failed' in (base/name/'comparison-status.txt').read_text()
        assert (base/'called').read_text().count('called')==calls+1
    called=(base/'called').read_text()
    (checkdir/'conditions.txt').write_text((checkdir/'conditions.txt').read_text().replace('background_khz=1500000','background_khz=2800000'))
    high=base/'high-background'
    p=subprocess.run(['bash',str(wrapper),'--background-khz','2800000','--compare',str(checkdir),str(high)],
                     env=dict(env,TEST_BACKGROUND='2800000'),capture_output=True,text=True,timeout=30)
    assert p.returncode==0,(p.stdout,p.stderr)
    assert 'background_khz=2800000' in (high/'conditions.txt').read_text()
    assert run('wrong-background').returncode!=0
    (checkdir/'conditions.txt').write_text((checkdir/'conditions.txt').read_text().replace('background_khz=2800000','background_khz=1500000'))
    called=(base/'called').read_text()
    (checkdir/'identity.txt').write_text('stale\n')
    assert run('stale').returncode!=0 and (base/'called').read_text()==called
    (checkdir/'identity.txt').write_text(identity)
    assert run('unsafe',TEST_PERMISSIONS='777').returncode!=0 and (base/'called').read_text()==called
    print('PASS: v9 wrapper four-condition comparison, continues only complete/no-sample restored runs, rejects stale/unsafe/corrupt/child/restoration failures')

    runpy.run_path(str(root/'tests/latency_only_test.py'))['build_and_check'](root, base)
    def latency(*args, **flags):
        return subprocess.run(['bash', str(wrapper), *map(str,args)], env=dict(env,**flags),
                              capture_output=True,text=True,timeout=120)
    short=base/'short'
    called=(base/'called').read_text()
    def check_latency_output(folder,profile,levels):
        assert (folder/'EPYC-LATENCY-ja.md').read_bytes()==(root/'EPYC-LATENCY-ja.md').read_bytes()
        for path in [folder/'identity.txt',folder/'settings.txt',*folder.glob('*-to-*/batch-0/settings.txt')]:
            fields=path.read_text().splitlines()
            assert 'cpu_profile='+profile in fields and 'levels_khz='+levels in fields
            assert not any(line.startswith(('expected_q=', 'quantum=')) for line in fields)
        assert 'band_reference_mhz=100' in (folder/'settings.txt').read_text().splitlines()
        for log in folder.glob('*-to-*/batch-0/helper.log'):
            assert 'LATENCY_TSC' not in log.read_text()
            assert log.read_text().count('LATENCY_PMU ')==2 and 'fd_cycles=4' in log.read_text()
        for path in folder.glob('*-to-*/grid-histogram.svg'):
            assert 'accepted' in ''.join(ET.parse(path).getroot().itertext())
    for old in ('--epyc9175f','--epyc7373x','--epyc7443p','--epyc9124','--amd-acpi'):
        for mode in ('--latency-only-check','--trace-30ms-check'):
            p=latency(old,mode)
            assert p.returncode and 'CPU selection is automatic' in p.stderr
    for mode in ('--latency-only','--trace-30ms'):
        for command in [(mode+'-pilot',short),(mode,short,base/'blocked')]:
            p=latency(*command)
            assert p.returncode and '--allow-global' in p.stderr
        assert latency('--allow-global',mode,'',short).returncode
        assert latency('--allow-global',mode+'-pilot',short,short).returncode
        assert not short.exists()
    assert 'amd-acpi: levels_khz=1500000,2800000,4200000' in latency('--latency-only-check').stdout
    for table in sysroot.glob('cpufreq/policy*/scaling_available_frequencies'):
        table.write_text('4201000 4100000 2700000 2200000 1600000')
    def latency9175(*args,**flags):
        return latency('--allow-global',*args,CASE='turin',TEST_BACKGROUND='1600000',**flags)
    assert latency9175('--latency-only-check').returncode==0
    assert latency9175('--latency-only',pilot,base/'wrong-pilot').returncode
    assert (base/'called').read_text()==called
    p=latency9175('--latency-only-pilot',short)
    assert p.returncode==0,(p.stdout,p.stderr)
    assert p.stderr.rstrip().endswith('Step 2 (pilot) PASSED')
    assert len(list(short.rglob('latency.csv')))==6
    assert not list(short.rglob('probe.csv')) and not list(short.rglob('trace-*.png'))
    ET.parse(short/'difference-latency.svg')
    p=latency9175('--latency-only',short,base/'short-full')
    assert p.returncode==0,(p.stdout,p.stderr)
    with (base/'short-full/difference-summary.csv').open() as stream:
        rows=list(csv.DictReader(stream))
    assert len(rows)==6 and all(r['attempted']==r['accepted']=='10000' for r in rows)
    assert 'direction_limit_s=2100' in (base/'short-full/settings.txt').read_text()
    assert 'sweep_budget_s=12960' in (base/'short-full/settings.txt').read_text()
    for folder,n in [(short,10),(base/'short-full',10000)]:
        check_latency_output(folder,'amd-acpi','1600000,2700000,4100000')
        assert f'trials_per_condition={n}' in (folder/'settings.txt').read_text().splitlines()
        paths=list(folder.glob('*-to-*/batch-0/latency.csv'))
        assert len(paths)==6
        for path in paths:
            assert len(path.read_text().splitlines())==n+1
            ET.parse(path.parent.parent/'grid-histogram.svg')
    called=(base/'called').read_text().count('called')
    failure=latency9175('--latency-only',short,base/'bad-restore',TEST_RESTORE_FAIL='1')
    assert failure.returncode and 'Step 3 (main measurement) FAILED' in failure.stderr
    assert 'Next action:' in failure.stderr and 'PASSED' not in failure.stderr
    assert (base/'called').read_text().count('called')==called+1
    raw=short/'1600-to-4100/batch-0/latency.csv'
    original=raw.read_bytes()
    raw.write_text('truncated')
    assert latency9175('--latency-only',short,base/'truncated').returncode
    raw.write_bytes(original)
    assert (base/'called').read_text().count('called')==called+1
    print('PASS: latency-only pilot, main, plots and restoration stop')

    # Exercise the same shell, detector and plotter with an independent ACPI table.
    def milan(*args, **flags):
        return latency(*args,TEST_BACKGROUND='1600000',CASE='milan',**flags)
    def latency7373(*args,**flags):
        return milan('--allow-global',*args,**flags)
    # Neither the CPU brand nor the signature may influence either plan.
    for mode in ('--latency-only-check','--trace-30ms-check'):
        (base/'cpuinfo').write_text(cpuinfo)
        expected=latency(mode)
        assert expected.returncode==0,expected.stderr
        for brand in ('7443P','Unknown'):
            (base/'cpuinfo').write_text(cpuinfo.replace('model : 2','model : 3').replace('9175F',brand))
            p=latency(mode)
            assert p.returncode==0 and p.stdout.splitlines()[1:]==expected.stdout.splitlines()[1:],p.stderr
    (base/'cpuinfo').write_text('processor : 2\nvendor_id : AuthenticAMD\ncpu family : 25\nmodel : 1\nmodel name : AMD EPYC 7373X 16-Core Processor\nflags : lm constant_tsc nonstop_tsc rdtscp msr\n')
    (sysroot/'cpufreq/boost').write_text('1')
    for i in range(16):
        topo=sysroot/f'cpu{i}/topology'
        (topo/'physical_package_id').write_text('0')
        (topo/'core_id').write_text(str(i))
        p=sysroot/f'cpufreq/policy{i}'
        (p/'boost').write_text('1')
        (p/'scaling_available_frequencies').write_text('3051000 3050000 2450000 1600000')
    for table in sysroot.glob('cpufreq/policy*/scaling_available_frequencies'):
        table.write_text('3050000 2400000 1500000')
    guide=milan('--latency-only-check')
    assert guide.returncode==0 and '1500000,2400000,3050000' in guide.stdout
    for table in sysroot.glob('cpufreq/policy*/scaling_available_frequencies'):
        table.write_text('3051000 3050000 2450000 1600000')
    assert 'amd-acpi: levels_khz=' in latency('--latency-only-check').stdout
    assert milan('--grid-sweep-pilot').returncode
    for attr,bad in [('physical_package_id','-1'),('thread_siblings_list','7,15'),('core_id','-1')]:
        file=topo/attr
        original=file.read_text()
        file.write_text(bad)
        assert milan('--latency-only-check').returncode
        file.write_text(original)
    p=milan('--latency-only-check')
    assert p.returncode==0 and '1600000,2450000,3050000' in p.stdout,(p.stdout,p.stderr)
    called=(base/'called').read_text()
    assert latency7373('--latency-only-check').returncode==0
    assert latency7373('--latency-only-pilot',base/'bad-rate',TEST_RATE='10001').returncode
    assert latency7373('--latency-only',short,base/'foreign',TEST_RATE='3050').returncode
    assert (base/'called').read_text()==called
    assert 'background_khz=1600000 scope=all' in milan('--trace-30ms-check').stdout
    assert 'amd-acpi: levels_khz=' in latency('--trace-30ms-check').stdout
    assert milan('--trace-30ms-pilot',base/'forbidden').returncode
    assert milan('--match-latency','--trace-30ms-check').returncode
    for attr, bad in [('related_cpus','2 3'), ('scaling_max_freq','1700000'),
                      ('scaling_available_frequencies','1600000')]:
        path=policy/attr
        original=path.read_text()
        path.write_text(bad)
        assert milan('--trace-30ms-check').returncode
        path.write_text(original)
    def matched(*args,**flags):
        return latency7373(*args,TEST_RATE='3049.8',**flags)
    assert latency7373('--trace-30ms-pilot',base/'trace-bad-clock',TEST_RATE='10001').returncode
    assert matched('--trace-30ms',base/'no-pilot').returncode
    assert matched('--trace-30ms',pilot9175,base/'wrong-pilot').returncode
    assert (base/'called').read_text()==called
    for failure in ('TEST_POLICY_FAIL','TEST_RESTORE_FAIL'):
        calls=(base/'called').read_text()
        bad=matched('--trace-30ms-pilot',base/failure,**{failure:'1'})
        assert bad.returncode and (base/'called').read_text()==calls+'called\n',(bad.stdout,bad.stderr)
    check=test_trace(matched,(1600,2450,3050),'7373',16)
    # Corrupt 11 samples per block in just one trial. One lost block is tolerated;
    # losses spanning more than the unobserved-time limit fail the pilot.
    plots=runpy.run_path(str(root/'plot_results.py'))
    folder=check/'trace-30ms-pilot/1600-to-2450'
    probe=folder/'probe.csv'
    with probe.open() as f:
        rows=list(csv.reader(f))
    lost=[r for r in rows[1:] if r[0]=='1' and int(r[1])>=1]
    lost[0][6:17]=['999999']*11
    with probe.open('w') as f:
        csv.writer(f).writerows(rows)
    plots['validate_trace'](folder)
    for r in lost:
        r[6:17]=['999999']*11
        if (int(r[5])-int(lost[0][4]))/1000>plots['MAX_UNOBSERVED_US']:break
    else:
        raise AssertionError('fake trace too short to exceed the unobserved-time limit')
    with probe.open('w') as f:
        csv.writer(f).writerows(rows)
    calls=(base/'called').read_text()
    result=matched('--trace-30ms',check,base/'bad-gap')
    assert result.returncode and 'failed matched pilot' in result.stderr and (base/'called').read_text()==calls
    assert 'gap>250us' in result.stderr and 'unobserved_begin_us' in result.stderr
    print('PASS: matched 7373X pilot and main, all six traces, restoration and pilot isolation')
    pilot=base/'milan-pilot'
    full=base/'milan-full'
    p=latency7373('--latency-only-pilot',pilot,TEST_RATE='3049.8')
    assert not p.returncode,(p.stdout,p.stderr)
    assert 'background_khz=1600000' in (pilot/'settings.txt').read_text()
    assert 'tsc_ticks_per_ns=3.049800000' in (pilot/'settings.txt').read_text()
    called=(base/'called').read_text()
    tables=list(sysroot.glob('cpufreq/policy*/scaling_available_frequencies'))
    for table in tables:table.write_text('3050000 2500000 1600000')
    assert latency7373('--latency-only',pilot,base/'wrong-levels',TEST_RATE='3050').returncode
    assert (base/'called').read_text()==called
    for table in tables:table.write_text('3050000 2450000 1600000')
    p=latency7373('--latency-only',pilot,full,TEST_RATE='3050')
    assert not p.returncode,(p.stdout,p.stderr)
    with (full/'difference-summary.csv').open() as stream:
        rows=list(csv.DictReader(stream))
    assert len(rows)==6 and all(row['accepted']=='10000' for row in rows)
    assert {float(row['steps']) for row in rows}=={6,8.5,14.5}
    assert len(list(full.glob('*-to-*/grid-histogram.png')))==6
    for folder in (pilot,full):
        check_latency_output(folder,'amd-acpi','1600000,2450000,3050000')
    print('PASS: 7373X CPU and topology gates, dynamic levels, pilot and 60000 latency trials')

    # EPYC 9124 (Zen 4) uses the same path with a 3.0 GHz base and its own ACPI table.
    def genoa(*args, **flags):
        return latency('--allow-global',*args,**dict(dict(TEST_RATE='2999.9',CASE='genoa',
                       TEST_BACKGROUND='1500000',TEST_TRACE_CASE='21'),**flags))
    cpuinfo7373=(base/'cpuinfo').read_text()
    (base/'cpuinfo').write_text(cpuinfo7373.replace('model : 1\n','model : 17\n').replace('7373X','9124'))
    for table in tables:table.write_text('3713151 3000000 2200000 1500000')
    assert 'amd-acpi: levels_khz=' in latency('--latency-only-check').stdout
    p=genoa('--latency-only-check')
    assert p.returncode==0 and 'levels_khz=1500000,2200000,3000000' in p.stdout,(p.stdout,p.stderr)
    assert 'background_khz=1500000 scope=all' in genoa('--trace-30ms-check').stdout
    called=(base/'called').read_text()
    assert genoa('--latency-only-pilot',base/'genoa-bad-rate',TEST_RATE='10001').returncode
    assert (base/'called').read_text()==called
    pilot=base/'genoa-pilot'
    p=genoa('--latency-only-pilot',pilot)
    assert not p.returncode,(p.stdout,p.stderr)
    check_latency_output(pilot,'amd-acpi','1500000,2200000,3000000')
    assert 'tsc_ticks_per_ns=2.999900000' in (pilot/'settings.txt').read_text()
    assert len(list(pilot.glob('*-to-*/batch-0/latency.csv')))==6
    full=base/'genoa-full'
    p=genoa('--latency-only',pilot,full)
    assert not p.returncode,(p.stdout,p.stderr)
    check_latency_output(full,'amd-acpi','1500000,2200000,3000000')
    with (full/'difference-summary.csv').open() as stream:
        rows=list(csv.DictReader(stream))
    assert len(rows)==6 and all(r['attempted']==r['accepted']=='10000' for r in rows)
    assert latency('--trace-30ms-pilot',base/'no-global').returncode
    trace=test_trace(genoa,(1500,2200,3000),'9124',16)
    called=(base/'called').read_text()
    for dest,mode,settings in [(trace,'--trace-30ms','trace-30ms-pilot/1500-to-2200/settings.txt'),
                               (pilot,'--latency-only','1500-to-2200/batch-0/settings.txt')]:
        path=dest/settings
        path.write_text(path.read_text().replace('amd-acpi','unrelated'))
        assert genoa(mode,dest,base/('mixed'+mode)).returncode
        assert called==(base/'called').read_text()
        assert str(base) not in (dest/'identity.txt').read_text()
        assert 'fake-boot' not in (dest/'identity.txt').read_text()
    (base/'cpuinfo').write_text(cpuinfo7373)
    for table in tables:table.write_text('3050000 2450000 1600000')
    print('PASS: 9124 CPU gate, ACPI levels, TSC, 60000 latency trials and mixed pilot rejection')

    def p24(*args, **flags):
        return latency(*args,**dict(dict(TEST_RATE='2849.9',CASE='milan24',
                       TEST_BACKGROUND='1500000',TEST_TRACE_CASE='19'),**flags))
    (base/'cpuinfo').write_text((base/'cpuinfo').read_text().replace('7373X 16','7443P 24'))
    assert p24('--trace-30ms-check').returncode==0
    assert cpu_tag()=='epyc7443p'
    (sysroot/'online').write_text('0-23')
    import shutil
    for i in range(16,24):
        p=sysroot/f'cpufreq/policy{i}'
        shutil.copytree(policy,p)
        cpu=sysroot/f'cpu{i}'
        (cpu/'topology').mkdir(parents=True)
        (cpu/'cpufreq').symlink_to(p)
        (cpu/'topology/physical_package_id').write_text('0')
        for attr in ('thread_siblings_list','core_id'):
            (cpu/'topology'/attr).write_text(str(i))
        for attr in ('related_cpus','affected_cpus','freqdomain_cpus'):
            (p/attr).write_text(str(i))
    for path in sysroot.glob('cpufreq/policy*/scaling_available_frequencies'):
        path.write_text('2851000 2850000 2200000 1500000')
    # nosmt on EPYC 7443P: ACPI _PSD still lists the offline SMT sibling.
    for i in range(24):
        (sysroot/f'cpufreq/policy{i}/freqdomain_cpus').write_text(f'{i} {i+24}\n')
        (sysroot/f'cpu{i+24}').mkdir()
        (sysroot/f'cpu{i+24}/online').write_text('0\n')
    sibling=sysroot/'cpu26/online'
    sibling.write_text('1\n')
    assert p24('--latency-only-check').returncode
    assert p24('--trace-30ms-check').returncode
    sibling.write_text('0\n')
    (sysroot/'cpu24/online').write_text('1\n')
    assert p24('--latency-only-check').returncode
    (sysroot/'cpu24/online').write_text('0\n')
    assert 'amd-acpi: levels_khz=1500000,2200000,2850000' in p24('--latency-only-check').stdout
    (p/'related_cpus').write_text('22 23')
    assert p24('--latency-only-check').returncode
    (p/'related_cpus').write_text('23')
    assert '1500000,2200000,2850000' in p24('--trace-30ms-check').stdout
    assert p24('--trace-30ms-check',EPYC_VOLTAGE='required').returncode
    assert p24('--trace-30ms-pilot',base/'unexpected').returncode
    calls=(base/'called').read_text()
    assert p24('--allow-global','--latency-only',pilot,base/'foreign24').returncode
    assert p24('--allow-global','--trace-30ms-pilot',base/'wrong-rate24',TEST_RATE='10001').returncode
    assert calls==(base/'called').read_text()
    def run7443(*args):
        return p24('--allow-global',*args)
    trace24=test_trace(run7443,(1500,2200,2850),'7443',24)
    pilot=base/'pilot24'
    for dest,cmd in [(pilot,['--latency-only-pilot']), (base/'full24',['--latency-only',pilot])]:
        result=p24('--allow-global',*cmd,dest)
        assert result.returncode==0,(result.stdout,result.stderr)
        check_latency_output(dest,'amd-acpi','1500000,2200000,2850000')
        with (dest/'difference-summary.csv').open() as stream:
            rows=list(csv.DictReader(stream))
        assert len(rows)==6 and all(int(row['accepted'])==(10 if dest==pilot else 10000) for row in rows)
    print('PASS: EPYC 7443P 24 policies and six latency pairs')

    # EPYC 7443P with SMT on: CPUs 0-47, sibling of CPU n is n+24, one policy per CPU.
    for i in range(48):
        c=i%24
        cpu=sysroot/f'cpu{i}'
        p=sysroot/f'cpufreq/policy{i}'
        if i>=24:
            shutil.copytree(sysroot/'cpufreq/policy23',p)
            (cpu/'topology').mkdir(parents=True)
            (cpu/'cpufreq').symlink_to(p)
            (cpu/'topology/physical_package_id').write_text('0')
            (cpu/'topology/core_id').write_text(str(c))
            for attr in ('related_cpus','affected_cpus'):
                (p/attr).write_text(str(i))
            (cpu/'online').write_text('1\n')
        (cpu/'topology/thread_siblings_list').write_text(f'{c},{c+24}\n')
        (p/'freqdomain_cpus').write_text(f'{c} {c+24}\n')
    (sysroot/'online').write_text('0-47')
    smt=p24('--allow-global','--latency-only-check')
    assert smt.returncode==0,(smt.stdout,smt.stderr)
    assert 'SMT=on online=0-47 policies=48 CPU2_sibling=CPU26 sibling_request_khz=1500000' in smt.stdout
    assert 'Requires all 48 policies' in smt.stdout and '1500000,2200000,2850000' in smt.stdout
    trace=p24('--trace-30ms-check')
    assert trace.returncode==0 and 'SMT=on' in trace.stdout,(trace.stdout,trace.stderr)
    calls=(base/'called').read_text()
    assert p24('--trace-30ms-pilot',base/'smt-trace').returncode
    assert run7443('--trace-30ms',trace24,base/'wrong-smt').returncode
    # A pilot recorded with nosmt cannot be continued with SMT on.
    assert p24('--allow-global','--latency-only',pilot,base/'smt-from-nosmt').returncode
    assert calls==(base/'called').read_text()
    for path,bad in [(sysroot/'cpu26/topology/thread_siblings_list','26\n'),
                     (sysroot/'cpufreq/policy26/related_cpus','2 26\n'),
                     (sysroot/'cpufreq/policy2/freqdomain_cpus','2 26 27\n'),
                     (sysroot/'online','0-46')]:
        original=path.read_text()
        path.write_text(bad)
        assert p24('--allow-global','--latency-only-check').returncode,path
        assert p24('--trace-30ms-check').returncode,path
        path.write_text(original)
    test_trace(run7443,(1500,2200,2850),'7443-smt',48)
    pilot48=base/'pilot48'
    args_before=len((base/'child-args').read_text().splitlines())
    for dest,cmd in [(pilot48,['--latency-only-pilot']), (base/'full48',['--latency-only',pilot48])]:
        result=p24('--allow-global',*cmd,dest)
        assert result.returncode==0,(result.stdout,result.stderr)
        check_latency_output(dest,'amd-acpi','1500000,2200000,2850000')
        for path in (dest/'identity.txt',dest/'settings.txt'):
            fields=path.read_text().splitlines()
            assert 'online_cpus=0-47' in fields and 'smt=on' in fields,path
        with (dest/'difference-summary.csv').open() as stream:
            rows=list(csv.DictReader(stream))
        assert len(rows)==6 and all(int(row['accepted'])==(10 if dest==pilot48 else 10000) for row in rows)
    child=(base/'child-args').read_text().splitlines()[args_before:]
    assert len(child)==12 and all(line.endswith(' amd-acpi 1500000,2200000,2850000 2849.9 0-47') for line in child),child
    assert all('smt=off' in (folder/'identity.txt').read_text() for folder in (pilot,base/'full24'))
    print('PASS: EPYC 7443P with SMT on: 48 policies, CPU26 sibling at background, six 30 ms traces, no nosmt pilot reuse')

    # Unlisted AMD, shared socket-independent table, SMT not numbered +24.
    info='processor : 2\nvendor_id : AuthenticAMD\ncpu family : 23\nmodel : 49\nmodel name : AMD EPYC 7502 32-Core Processor\nflags : lm constant_tsc nonstop_tsc rdtscp msr\n'
    (base/'cpuinfo').write_text(info)
    for i in range(48):
        topo=sysroot/f'cpu{i}/topology'
        (topo/'physical_package_id').write_text(str(i//24))
        (topo/'core_id').write_text(str((i%24)//2))
        (topo/'thread_siblings_list').write_text(f'{i//2*2}-{i//2*2+1}')
        p=sysroot/f'cpufreq/policy{i}'
        (p/'freqdomain_cpus').write_text(f'{i//2*2} {i//2*2+1}')
        (p/'scaling_min_freq').write_text('1500000')
        (p/'scaling_max_freq').write_text('3000000')
        (p/'scaling_available_frequencies').write_text('2501000 2500000 2200000 1500000')
    def generic(*args,**flags):
        return latency('--allow-global',*args,CASE='generic',TEST_RATE='3000',
                       TEST_BACKGROUND='1500000',**flags)
    def check_generic():
        return latency('--latency-only-check')
    assert cpu_tag()=='epyc7502'
    guide=check_generic()
    assert guide.returncode==0 and 'amd-acpi: levels_khz=1500000,2200000,2500000' in guide.stdout, (guide.stdout,guide.stderr)
    assert 'sockets=2' in guide.stdout and 'CPU2_sibling=CPU3' in guide.stdout
    for bad in (info.replace('AuthenticAMD','GenuineIntel'),info.replace('rdtscp','')):
        (base/'cpuinfo').write_text(bad)
        assert check_generic().returncode
    (base/'cpuinfo').write_text(info)
    for attr,bad in [('scaling_driver','amd-pstate'),('affected_cpus','2 3'),
                     ('freqdomain_cpus','1 2'),('scaling_min_freq','2400000')]:
        path=policy/attr
        original=path.read_text()
        path.write_text(bad)
        assert check_generic().returncode
        path.write_text(original)
    (policy/'scaling_available_frequencies').write_text('2501000 2500000 1500000')
    assert 'directions=2' in check_generic().stdout
    assert not latency('--trace-30ms-check').returncode
    assert latency('--latency-only-pilot',base/'blocked').returncode
    assert latency('--trace-30ms-pilot',base/'blocked').returncode
    test_trace(generic,[1500,2500],'amd',48)
    pilot=base/'generic-pilot'
    for dest,cmd in [(pilot,['--latency-only-pilot']), (base/'generic-full',['--latency-only',pilot])]:
        result=generic(*cmd,dest)
        assert result.returncode==0,(result.stdout,result.stderr)
        check_latency_output(dest,'amd-acpi','1500000,2500000')
        assert 'method=latency_only_v2' in (dest/'settings.txt').read_text()
        with (dest/'difference-summary.csv').open() as stream:
            rows=list(csv.DictReader(stream))
        n='10' if dest==pilot else '10000'
        assert len(rows)==2 and all(r['attempted']==r['accepted']==n for r in rows)
        if dest!=pilot:
            assert 'direction_limit_s=2100' in (dest/'settings.txt').read_text()
            assert 'sweep_budget_s=4320' in (dest/'settings.txt').read_text()
        assert len((dest/'difference-fit.csv').read_text().splitlines())==1
    for key in ('window_samples','required_hits'):
        path=pilot/'settings.txt'
        original=path.read_text()
        path.write_text(original.replace(key+'=',key+'=9'))
        assert generic('--latency-only',pilot,base/('wrong-'+key)).returncode
        path.write_text(original)
    (policy/'scaling_available_frequencies').write_text('2501000 2500000 2200000 1500000')
    assert generic('--latency-only',pilot,base/'wrong-generic').returncode
    print('PASS: generic AMD ACPI two/three levels, two sockets, SMT, pilot/main and incompatible pilot')

    # Change the recorded brand while reusing 32 fixture policies.
    for i in range(32,48):
        (sysroot/f'cpufreq/policy{i}').rename(sysroot/f'unused{i}')
    (sysroot/'online').write_text('0-31')
    def layout(adjacent):
        for i in range(32):
            topo=sysroot/f'cpu{i}/topology'
            group=f'{i//2*2}-{i//2*2+1}' if adjacent else f'{i%16},{i%16+16}'
            (topo/'physical_package_id').write_text('0')
            (topo/'core_id').write_text(str(i//2 if adjacent else i%16))
            (topo/'thread_siblings_list').write_text(group)
            (sysroot/f'cpufreq/policy{i}/freqdomain_cpus').write_text(group)
    for model,family,signature,high in [('9175F',26,2,4200),('7373X',25,1,3050),('9124',25,17,3000)]:
        layout(model!='7373X')
        (base/'cpuinfo').write_text(f'processor : 2\nvendor_id : AuthenticAMD\ncpu family : {family}\n'
                                    f'model : {signature}\nmodel name : AMD EPYC {model} 16-Core Processor\nflags : lm constant_tsc nonstop_tsc rdtscp msr\n')
        for p in sysroot.glob('cpufreq/policy*'):
            (p/'scaling_max_freq').write_text(str(high*1000))
            (p/'scaling_available_frequencies').write_text(f'{high*1000} 2200000 1500000')
        assert cpu_tag()=='epyc'+model.lower()
        for mode in ('--latency-only-check','--trace-30ms-check'):
            result=latency(mode)
            assert 'amd-acpi: levels_khz=' in result.stdout,result.stderr
            sibling=18 if model=='7373X' else 3
            assert result.returncode==0 and f'policies=32 CPU2_sibling=CPU{sibling} ' in result.stdout,result.stderr
    # Only the two sibling threads in the affinity mask: no controller available.
    original=wrapper.read_text()
    wrapper.write_text(original.replace('a={0,2}','a={2,3}'))
    assert 'control CPU' in genoa('--latency-only-check').stderr
    wrapper.write_text(original)
    for path,bad in [('cpu3/topology/thread_siblings_list','3'),('cpu3/topology/core_id','8'),
                     ('cpufreq/policy3/related_cpus','2 3'),('cpufreq/policy2/freqdomain_cpus','2 3 4')]:
        attr=sysroot/path
        good=attr.read_text()
        attr.write_text(bad)
        assert genoa('--trace-30ms-check').returncode
        attr.write_text(good)
    pilot=base/'genoa-smt'
    result=genoa('--latency-only-pilot',pilot)
    assert result.returncode==0,result.stderr
    trace=test_trace(genoa,(1500,2200,3000),'genoa-smt',32)
    for folder in (pilot,trace):
        assert 'cpu2_sibling=3' in (folder/'identity.txt').read_text().splitlines()
        assert 'cpu2_sibling=3' in (folder/'settings.txt').read_text().splitlines()
    layout(False)
    calls=(base/'called').read_text()
    assert genoa('--latency-only',pilot,base/'changed-siblings').returncode
    assert genoa('--trace-30ms',trace,base/'changed-trace-siblings').returncode
    assert calls==(base/'called').read_text()
    print('PASS: 32-policy EPYC profiles, sibling numbering, affinity, domain and mismatched pilot checks')

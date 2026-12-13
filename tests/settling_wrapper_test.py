#!/usr/bin/env python3
"""Actual v8 wrapper with fake sudo/helper/sysfs: no settings or privileges."""
import csv
import hashlib
import io
import os
import subprocess
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory(prefix="settling-wrapper-") as td:
    base = Path(td)
    sysroot = base / "sys"
    policy = sysroot / "cpufreq/policy2"
    policy.mkdir(parents=True)
    (sysroot / "cpu2/topology").mkdir(parents=True)
    (sysroot / "cpu2/cpufreq").symlink_to(policy)
    for name in ("related_cpus", "affected_cpus", "freqdomain_cpus"):
        (policy / name).write_text("2\n")
    (sysroot / "cpu2/topology/thread_siblings_list").write_text("2\n")
    (base / "cpuinfo").write_text("processor : 2\nvendor_id : AuthenticAMD\ncpu family : 26\nmodel : 2\nmodel name : AMD EPYC 9175F 16-Core Processor\n")
    (base/'cpu_identity.py').write_text((root/'cpu_identity.py').read_text().replace('/proc/cpuinfo',str(base/'cpuinfo')))
    (base / "boot_id").write_text("fake-boot\n")
    (base / "build").mkdir()
    def executable(path, text):
        path.write_text(text);path.chmod(0o755)
    helper = base / "helper"
    executable(helper, '''#!/usr/bin/env bash
[[ $1 == --version ]] && { echo ftalat-privsep-3-background;exit; }
[[ " $* " == *' --scope all '* && " $* " == *' --background-khz 1500000 '* && " $* " == *' --boost-off-all '* ]] || exit 91
echo "called" >> "$TEST_BASE/called"
echo "BOOST_RESTORATION errors=${TEST_RESTORE_FAIL:-0}" >&2
echo 'HELPER_RESTORATION errors=0 child_status=0' >&2
while [[ $1 != -- ]];do shift;done
shift
exec "$@"
''')
    (base / "build/ftalat_cpufreq_helper").write_bytes(helper.read_bytes())
    bindir = base / "bin"
    bindir.mkdir()
    executable(bindir / "sudo", '''#!/usr/bin/env bash
[[ $1 == -v ]] && exit 0
[[ $1 == -n ]] && shift
[[ $1 == -- ]] && shift
exec "$@"
''')
    executable(bindir / "stat", '''#!/usr/bin/env bash
[[ $2 == %u ]] && { echo 0;exit; }
echo "${TEST_PERMISSIONS:-755}"
''')
    executable(bindir / "objdump", '#!/usr/bin/env bash\necho fake-disassembly\n')
    (base / "run_ftalat.sh").write_text('[[ $1 == --build-only ]]\n')
    (base / "build_settling_probe.sh").write_text('exit 0\n')
    (base / "production_cpu_preflight.sh").write_text('while (($#));do if [[ $1 == --out ]];then mkdir "$2";break;fi;shift;done\n')
    executable(base / "build/tsc_calibrate", '#!/usr/bin/env bash\necho sample,elapsed_ns,tsc_ticks,ticks_per_us\necho tsc_ticks_per_us=4200 >&2\n')
    executable(base / "build/settling_probe", '''#!/usr/bin/env bash
echo "mode=$1" >&2
[[ ${TEST_CHILD_FAIL:-0} == 0 ]] || exit 1
cat "$TEST_BASE/fixture-$1.csv"
[[ ${TEST_RAW_FAIL:-0} == 0 ]] && cp "$TEST_BASE/fixture-raw.csv" "$2"
echo "PROBE_MODE version=8 mode=$1 diagnostic_only=1 latency_validated=0 trials=10" >&2
count=356;[[ $1 != control ]] || count=266;[[ $1 != settling ]] || count=294
echo "PROBE_COMPLETE diagnostic_only=1 latency_validated=0 rows=$count" >&2
''')
    (base / "settling_probe.c").write_bytes((root / "settling_probe.c").read_bytes())
    (base / "METHODS-ja.md").write_text("test methods\n")
    (base / "summarize_settling.py").write_bytes((root / "summarize_settling.py").read_bytes())
    (base / "SHA256SUMS").write_text(hashlib.sha256((base / "settling_probe.c").read_bytes()).hexdigest()+"  settling_probe.c\n")
    header = "kind,trial,requested_khz,checkpoint_us,request_done_ns,detection_ns,block_start_ns,block_end_ns,sample_count,first_ticks,mean_ticks,sd_ticks,ci_low,ci_high,ref_low,ref_high,ci_overlap,detection_retries,wall_ns,thread_cpu_ns,cycles,thread_cpu_fraction,thread_cpu_khz,cycles_valid".split(",")
    def row(writer, kind, khz, n, trial=-1, offset=-1):
        r = dict.fromkeys(header, "0")
        mean = 100 if khz == 2800000 else 200
        compared = kind in ('control','baseline','target-validation','return-validation','return-checkpoint')
        r.update(kind=kind, trial=trial, requested_khz=khz, checkpoint_us=offset, sample_count=n,
                 first_ticks=mean, mean_ticks=mean, ci_low=mean, ci_high=mean,
                 ref_low=mean if compared else 0, ref_high=mean if compared else 0,
                 ci_overlap=1 if compared else -1,
                 block_start_ns=20000000, block_end_ns=25000000, wall_ns=5000000, thread_cpu_ns=5000000,
                 cycles=khz*5, cycles_valid=1, thread_cpu_fraction=1, thread_cpu_khz=khz)
        writer.writerow(r)
    for mode in ('all','control','settling'):
        out = io.StringIO();writer = csv.DictWriter(out, fieldnames=header);writer.writeheader()
        for khz in (2800000,1500000):
            row(writer,'startup-reference',khz,10000)
            for i in range(100):row(writer,'calibration-block',khz,100,i)
            row(writer,'reference',khz,10000)
        if mode != 'settling':
            for khz in (2800000,1500000):
                for i in range(30):row(writer,'control',khz,100,i)
                row(writer,'control-frequency',khz,0)
        if mode != 'control':
            for trial in range(10):
                row(writer,'baseline',2800000,100,trial)
                row(writer,'target-validation',1500000,100,trial)
                row(writer,'return-validation',2800000,100,trial,0)
                for offset in (100,500,1000,5000,10000):row(writer,'return-checkpoint',2800000,100,trial,offset)
                row(writer,'return-frequency',2800000,0,trial)
        (base / f'fixture-{mode}.csv').write_text(out.getvalue())
    out=io.StringIO();writer=csv.writer(out)
    writer.writerow(('reference_kind','requested_khz','sample_index','block_index','ticks'))
    for kind in ('startup-reference','reference'):
        for khz in (2800000,1500000):
            for i in range(10000):writer.writerow((kind,khz,i,-1 if kind=='startup-reference' else i//100,100 if khz==2800000 else 200))
    (base/'fixture-raw.csv').write_text(out.getvalue())
    source = (root / "experiment_settling.sh").read_text()
    source = source.replace('/sys/devices/system/cpu', str(sysroot)).replace('/proc/cpuinfo', str(base / "cpuinfo"))
    source = source.replace('/proc/sys/kernel/random/boot_id', str(base / "boot_id"))
    source = source.replace('/usr/local/libexec/ftalat-cpufreq-helper', str(helper))
    source = source.replace('for directory in / /usr /usr/local /usr/local/libexec;do', 'for directory in "$ROOT";do')
    wrapper = base / "experiment_settling.sh";wrapper.write_text(source)
    check = base / "check";check.mkdir()
    identity = subprocess.check_output(["uname", "-r"], text=True)+"fake-boot\n"
    identity += subprocess.check_output(["sha256sum", str(helper), str(base / "SHA256SUMS")], text=True)
    (check / "identity.txt").write_text(identity)
    (check / "conditions.txt").write_text("protocol=background-low-v1\ncpu=2\nscope=all\nbackground_khz=1500000\nsequence=2800000,1500000,2800000\nboost=off\nrt_priority=0\n")
    (check / "exit-status.txt").write_text("0\n")
    (check / "helper.log").write_text("STATIC_CHECK pass=1; test\nBOOST_RESTORATION errors=0\nHELPER_RESTORATION errors=0 child_status=0\n")
    (check / "msr-check.txt").write_text("MSR_STATIC_CHECK pass=1 reference_khz=4200000\n")
    env = dict(os.environ, PATH=str(bindir)+":"+os.environ["PATH"], TEST_BASE=str(base))
    def run(name, mode="--control", **extra):
        return subprocess.run(["bash", str(wrapper), mode, str(check), str(base/name)],
                              env=dict(env, **extra), capture_output=True, text=True, timeout=20)
    for mode in ("--control", "--settling", "--run"):
        p = run(mode[2:], mode)
        assert p.returncode == 0, p.stderr
        expected_mode = {"--control":"control", "--settling":"settling", "--run":"all"}[mode]
        assert f"mode={expected_mode}" in p.stderr
        assert (base/mode[2:]/"diagnostic-status.txt").read_text() == "state=diagnostic_complete\ndiagnostic_only=1\nlatency_validated=0\n"
    for name, extra in (("restore-failed", {"TEST_RESTORE_FAIL":"1"}), ("child-failed", {"TEST_CHILD_FAIL":"1"}), ('raw-failed',{'TEST_RAW_FAIL':'1'})):
        p = run(name, **extra)
        assert p.returncode != 0 and "state=failed" in (base/name/"diagnostic-status.txt").read_text()
    called = (base / "called").read_text()
    (check / "identity.txt").write_text("stale\n")
    assert run("stale").returncode != 0 and (base/"called").read_text() == called
    (check / "identity.txt").write_text(identity)
    (check / "exit-status.txt").write_text("1\n")
    assert run("failed-check").returncode != 0 and (base/"called").read_text() == called
    (check / "exit-status.txt").write_text("0\n")
    assert run("unsafe", TEST_PERMISSIONS="777").returncode != 0 and (base/"called").read_text() == called
print("PASS: actual v8 wrapper requires matching check/mode/complete raw calibration; rejects unsafe helper, child/restoration failures; never marks latency valid")

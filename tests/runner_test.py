#!/usr/bin/env python3
"""Test runner preflight and helper setup without privileges or system changes."""
from pathlib import Path
import re
import subprocess
import tempfile
root = Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory(prefix="ftalat-runner-") as td:
    base = Path(td)
    policy = base / "policy"
    policy.mkdir()
    runner = (root / "run_ftalat.sh").read_text()
    runner = runner.replace('POLICY=$(readlink -f "/sys/devices/system/cpu/cpu$CPU/cpufreq")', f"POLICY='{policy}'")
    start = runner.index('python3 -I -B "$ROOT/cpu_identity.py" x86 "$CPU"\ntrusted_path\n[[ -x $HELPER')
    runner = runner[:start] + 'printf "PREFLIGHT_OK from=%s to=%s entries=%s\\n" "$FROM" "$TO" "${#FREQS[@]}"\n'
    script = base / "runner.sh"
    script.write_text(runner)
    attrs = {"scaling_available_governors": "userspace schedutil", "scaling_setspeed": "1000000",
             "scaling_min_freq": "1000000", "scaling_max_freq": "4200000"}
    for name, value in attrs.items(): (policy / name).write_text(value)
    def case(args, ok, fragment):
        proc = subprocess.run(["bash", str(script), "--run", "--cpu", "0", *args], text=True, capture_output=True)
        assert (proc.returncode == 0) == ok, (args, proc.returncode, proc.stdout, proc.stderr)
        assert fragment in proc.stdout + proc.stderr, (args, proc.stdout, proc.stderr)
    case([], False, "No discrete frequency table")
    case(["--from-khz", "1000000", "--to-khz", "2200000"], True, "PREFLIGHT_OK")
    case(["--from-khz", "999999", "--to-khz", "2200000"], False, "outside current policy bounds")
    case(["--all"], False, "--all needs a discrete")
    (policy / "scaling_available_frequencies").write_text("4200000 2200000 1000000")
    case([], True, "from=1000000 to=4200000 entries=3")
    case(["--all"], True, "entries=3")
    case(["--scope", "all", "--background-khz", "1500000"], True, "entries=3")
    case(["--background-khz", "1500000"], False, "requires --scope all")
    case(["--scope", "all", "--background-khz", "0"], False, "positive frequency")
    case(["--from-khz", "2100000", "--to-khz", "2200000"], False, "not in the available table")
    (policy / "scaling_available_governors").write_text("performance powersave")
    case([], False, "userspace governor unavailable")
print("PASS: actual runner preflight: table/range/explicit pair/bounds/unsupported mode")

with tempfile.TemporaryDirectory(prefix="ftalat-helper-") as td:
    base = Path(td)
    (base/'build').mkdir()
    built = base/'build/ftalat_cpufreq_helper'
    built.write_bytes(b'new helper')
    helper = base/'installed'
    script = base/'runner.sh'
    runner = (root/'run_ftalat.sh').read_text()
    runner = runner.replace('/usr/local/libexec/ftalat-cpufreq-helper',str(helper))
    runner = runner.replace('/run/vb-cpufreq-',td+'/vb-cpufreq-')
    # Substitute only the build, trusted directory, ownership and sudo boundary.
    runner = runner[:runner.index('build(){')] + r'''
build(){ :; }
trusted_path(){ :; }
stat(){
 case $2 in
  %u) echo 0;;
  %u:%g:%a) echo 0:0:755;;
  *) command stat "$@";;
 esac
}
sudo(){
 echo called >> "$ROOT/calls"
 if [[ $1 == -v && -f $ROOT/start-job ]];then touch "$ROOT/vb-cpufreq-2.state";fi
 [[ $1 != -v ]] || return 0
 [[ $1 == -- && $2 == /usr/bin/install && ${!#} == "$ROOT/installed" ]] || exit 91
 shift 2
 [[ $1 == -D && $2 == -o && $3 == root && $4 == -g && $5 == root ]] || exit 92
 shift 5
 /usr/bin/install -D "$@"
 if [[ -f $ROOT/corrupt ]];then echo corrupt > "$ROOT/installed";fi
}
''' + runner[runner.index('check_helper_idle(){'):]
    script.write_text(runner)
    calls = base/'calls'
    (base/'tests').mkdir()
    check = base/'tests/test.sh'
    def setup(ok=True):
        p = subprocess.run(['bash',str(script),'--self-test','--install-helper'],text=True,capture_output=True,timeout=5)
        assert (p.returncode==0)==ok, (p.stdout,p.stderr)
        return p.stdout
    check.write_text('exit 3\n')
    setup(False)
    assert not calls.exists() and not helper.exists()
    check.write_text('exit 0\n')
    (base/'start-job').touch()
    setup(False)
    assert calls.read_text()=='called\n' and not helper.exists()
    (base/'start-job').unlink()
    (base/'vb-cpufreq-2.state').unlink()
    assert '未設置' in setup() and helper.read_bytes()==built.read_bytes()
    calls.unlink()
    assert '一致しました' in setup() and not calls.exists()
    helper.write_bytes(b'old helper')
    pending = base/'vb-cpufreq-2.state'
    pending.touch()
    setup(False)
    assert not calls.exists() and helper.read_bytes()==b'old helper'
    pending.unlink()
    messages=setup()
    assert '一致しません' in messages and 'インストール後' in messages
    backup,=(base/'build').glob('helper-backup.*')
    assert helper.read_bytes()==built.read_bytes() and (backup/'ftalat-cpufreq-helper').read_bytes()==b'old helper'
    subprocess.run(['sha256sum','--quiet','-c','SHA256SUMS'],cwd=backup,check=True)
    (base/'corrupt').touch()
    built.write_bytes(b'other')
    setup(False)
    calls.unlink()
    helper.unlink()
    helper.symlink_to(built)
    setup(False)
    assert not calls.exists()
print("PASS: helper match, missing, update with backup, recovery, verification and symlink gates")

# Exercise the two runbooks' naming snippets, without running their measurements.
for mode in ('latency','20ms'):
    doc=(root/f'EPYC-{mode.upper()}-ja.md').read_text()
    line,=[s for s in doc.splitlines() if s.startswith('OUT=$(mktemp')]
    tag=doc[doc.index('cpu_tag='):doc.index('mkdir -p',doc.index('cpu_tag='))]
    assert 'bash run_ftalat.sh --self-test --install-helper' in doc
    assert 'runner=' not in doc and 'runner[' not in doc
    action='latency-only' if mode=='latency' else 'trace-20ms'
    commands=[s.strip() for s in doc.splitlines() if s.strip().startswith('bash experiment_adapted.sh ')]
    assert len(commands)==3 and commands[0]==f'bash experiment_adapted.sh --{action}-check'
    for command,suffix in zip(commands[1:],('-pilot','')):
        assert command.startswith(f'bash experiment_adapted.sh --allow-global --{action}{suffix} ')
    for brand,family,model,cpu in [('EPYC 9175F',26,2,'epyc9175f'),('EPYC 7373X',25,1,'epyc7373x'),
                                   ('EPYC 7443P',25,1,'epyc7443p'),('EPYC 9124',25,17,'epyc9124'),
                                   ('Ryzen 9 7950X',25,97,'ryzen97950x')]:
        with tempfile.TemporaryDirectory(prefix='test results ') as folder:
            base=Path(folder)
            cores=24 if cpu=='epyc7443p' else 16
            (base/'cpuinfo').write_text(f'processor : 2\nvendor_id : AuthenticAMD\ncpu family : {family}\n'
                f'model : {model}\nmodel name : AMD {brand} {cores}-Core Processor\n'
                'flags : lm constant_tsc nonstop_tsc rdtscp msr\n')
            (base/'cpu_identity.py').write_text((root/'cpu_identity.py').read_text().replace('/proc/cpuinfo','cpuinfo'))
            cmd='set -eu\nRESULTS_DIR="$1"\n'+tag+line+'\nprintf "%s" "$OUT"'
            out=Path(subprocess.check_output(['bash','-c',cmd,'bash',folder],text=True,cwd=folder))
            assert out.is_dir() and out.parent==Path(folder)
            assert re.fullmatch(cpu+'-'+mode+r'\.[a-zA-Z0-9]{8}',out.name)
print("PASS: CPU-specific result directories for both EPYC runbooks")

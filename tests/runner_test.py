#!/usr/bin/env python3
"""Test actual runner preflight with fake sysfs; never invoke sudo/build."""
from pathlib import Path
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

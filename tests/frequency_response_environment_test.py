#!/usr/bin/env python3
"""Exercise the new probe's actual sysfs validator, without hardware writes."""
from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
source = (root/'frequency_response.c').read_text()
functions = source[source.index('static int word('):source.index('static void request(')]
with tempfile.TemporaryDirectory(prefix='response-environment-') as temporary:
    base = Path(temporary);sysroot = base/'cpu';policies = sysroot/'cpufreq';policies.mkdir(parents=True)
    (sysroot/'online').write_text('0-15\n');(policies/'boost').write_text('0\n')
    for cpu in range(16):
        p = policies/f'policy{cpu}';p.mkdir()
        for attr, value in {'affected_cpus': str(cpu), 'scaling_governor': 'userspace',
                            'scaling_setspeed': '2800000' if cpu == 2 else '1500000', 'boost': '0'}.items():
            (p/attr).write_text(value+'\n')
    unit = '''#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static unsigned requested=2800000, background_khz=1500000;
static const char *topology;
static int sched_getcpu(void){return 2;}
static void fail(const char *s){fprintf(stderr,"%s\\n",s);exit(2);}
'''+functions.replace('/sys/devices/system/cpu', str(sysroot))+'''
int main(int argc,char **argv){if(argc!=2)return 3;topology=argv[1];environment();return 0;}
'''
    src = base/'test.c';src.write_text(unit);binary = base/'validator'
    subprocess.run(['gcc', '-std=c11', '-Wall', '-Wextra', '-Werror', str(src), '-o', str(binary)], check=True)
    def check(top, valid):
        result = subprocess.run([str(binary), top], capture_output=True, text=True)
        assert result.returncode == (0 if valid else 2), result.stderr
    check('0-15', True)
    (sysroot/'online').write_text('0,2\n')
    for cpu in range(1,16):
        if cpu != 2:
            p = policies/f'policy{cpu}'
            for attr in p.iterdir():
                attr.unlink()
            (p/'affected_cpus').mkdir()  # A read on this would fail; never read inactive policies.
    check('0,2', True)
    check('0-15', False)
    for attr, bad, original in [('scaling_governor', 'schedutil', 'userspace'),
                                ('scaling_setspeed', '1500000', '2800000'),
                                ('boost', '1', '0'), ('affected_cpus', '', '2')]:
        p = policies/f'policy2/{attr}';p.write_text(bad+'\n');check('0,2', False);p.write_text(original+'\n')
    (policies/'boost').write_text('1\n');check('0,2', False)
print('PASS: actual response environment validator requires active CPU/policy/Boost and skips unreadable inactive policies')

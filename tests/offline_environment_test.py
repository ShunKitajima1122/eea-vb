#!/usr/bin/env python3
"""Actual environment validator against temporary sysfs files; no CPU changes."""
from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
source = (root/'settling_probe.c').read_text()
functions = source[source.index('static int read_word('):source.index('static void finish_reference(')]

with tempfile.TemporaryDirectory(prefix='offline-environment-') as temporary:
    base = Path(temporary)
    sysroot = base/'cpu'
    policies = sysroot/'cpufreq'
    policies.mkdir(parents=True)
    def write(path, value):
        path.write_text(value)
    write(sysroot/'online', '0-15\n')
    write(policies/'boost', '0\n')
    for cpu in range(16):
        policy = policies/f'policy{cpu}'
        policy.mkdir()
        for attr, value in {'affected_cpus': str(cpu), 'scaling_governor': 'userspace',
                            'scaling_setspeed': '2800000' if cpu == 2 else '1500000', 'boost': '0'}.items():
            write(policy/attr, value+'\n')
    unit = r'''
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <glob.h>
#include "amd_acpi.h"
static unsigned cpu=2,requested=2800000;
static const char *expected_online;
#define FTALAT_ONLINE_EXPECTED expected_online
#define FTALAT_BACKGROUND_REQUEST 1500000U
static void ftalat_abort(const char *s){fprintf(stderr,"%s\n",s);exit(2);}
static int sched_getcpu(void){return 2;}
'''+functions.replace('/sys/devices/system/cpu', str(sysroot))+r'''
int main(int argc,char **argv){
    if(argc!=2)return 3;
    expected_online=argv[1];
    if(!strcmp(argv[1],"0-31"))expected_online=epyc_online(0,"smt");
    if(!strcmp(argv[1],"0-47"))expected_online=epyc_online(1,"smt");
    if(!expected_online || strcmp(argv[1],expected_online))return 4;
    verify_environment();
    return 0;
}
'''
    src = base/'validator.c'
    src.write_text(unit)
    binary = base/'validator'
    subprocess.run(['gcc', '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', '-I'+str(root),
                    str(src), '-o', str(binary)], check=True)
    def check(expected, error=None):
        result = subprocess.run([str(binary), expected], capture_output=True, text=True)
        assert result.returncode == (2 if error else 0), result.stderr
        if error:
            assert error in result.stderr, result.stderr
    check('0-15')
    for attr,bad in [('scaling_setspeed','1500000'),('scaling_governor','schedutil'),('boost','1')]:
        path=policies/'policy2'/attr
        old=path.read_text()
        write(path,bad)
        check('0-15','governor/request/Boost changed')
        write(path,old)
    write(sysroot/'online', '0,2\n')
    # Reproduce an offline affected_cpus attribute returning EOF. The old code
    # aborted before calibration; the validator must never read inactive attrs.
    for cpu in range(1,16):
        if cpu == 2:
            continue
        policy = policies/f'policy{cpu}'
        write(policy/'affected_cpus', '')
        for attr in ('scaling_governor', 'scaling_setspeed', 'boost'):
            (policy/attr).unlink()
    check('0,2')
    # Both absent attributes and read errors on inactive policies are allowed.
    (policies/'policy1/affected_cpus').unlink()
    (policies/'policy3/affected_cpus').unlink()
    (policies/'policy3/affected_cpus').mkdir()
    check('0,2')
    # The kernel may omit inactive policy directories entirely.
    for cpu in range(1,16):
        if cpu == 2:
            continue
        attr = policies/f'policy{cpu}/affected_cpus'
        if attr.is_dir():
            attr.rmdir()
        else:
            attr.unlink(missing_ok=True)
        (policies/f'policy{cpu}').rmdir()
    check('0,2')
    check('0-15', 'online topology changed')
    write(policies/'policy2/affected_cpus', '')
    check('0,2', 'active policy CPU membership changed')
    write(policies/'policy2/affected_cpus', '2 3\n')
    check('0,2', 'active policy CPU membership changed')
    write(policies/'policy2/affected_cpus', '2\n')
    (policies/'policy2/scaling_governor').unlink()
    check('0,2', 'governor/request/Boost changed')
    write(policies/'policy2/scaling_governor', 'userspace\n')
    write(policies/'policy0/scaling_setspeed', '2800000\n')
    check('0,2', 'governor/request/Boost changed')
    write(policies/'policy0/scaling_setspeed', '1500000\n')
    write(policies/'boost', '1\n')
    check('0,2', 'global Boost changed')
    write(policies/'boost', '0\n')
    (policies/'policy2').rename(policies/'hidden-target')
    check('0,2', 'active experimental policy missing')
    (policies/'hidden-target').rename(policies/'policy2')
    write(sysroot/'online', '0-15\n')
    check('0-15', 'active experimental policy missing')
    write(sysroot/'online','0-23\n')
    for cpu in range(1,24):
        if cpu==2:
            continue
        policy=policies/f'policy{cpu}'
        policy.mkdir()
        for attr in ('scaling_governor','scaling_setspeed','boost'):
            write(policy/attr,(policies/'policy0'/attr).read_text())
        write(policy/'affected_cpus',str(cpu)+'\n')
    check('0-23')
    write(policy/'affected_cpus','22 23\n')
    check('0-23','active policy CPU membership changed')
    policy.rename(policies/'hidden-policy23')
    check('0-23','active experimental policy missing')
    policy=policies/'hidden-policy23'
    policy.rename(policies/'policy23')
    write(policies/'policy23'/'affected_cpus','23\n')
    # Check both SMT sizes and background requests for different sibling layouts.
    write(sysroot/'online','0-31\n')
    check('0-31','active experimental policy missing')
    for cpu in range(24,48):
        if cpu==32:
            check('0-31')
            check('0-15','online topology changed')
            for sibling in (3,18):
                speed=policies/f'policy{sibling}/scaling_setspeed'
                write(speed,'2800000\n')
                check('0-31','diagnostic policy governor/request/Boost changed')
                write(speed,'1500000\n')
            write(sysroot/'online','0-47\n')
            check('0-47','active experimental policy missing')
        policy=policies/f'policy{cpu}'
        policy.mkdir()
        for attr in ('scaling_governor','scaling_setspeed','boost'):
            write(policy/attr,(policies/'policy0'/attr).read_text())
        write(policy/'affected_cpus',str(cpu)+'\n')
    check('0-47')
    check('0-23','online topology changed')
    write(policies/'policy26'/'scaling_setspeed','2800000\n')
    check('0-47','diagnostic policy governor/request/Boost changed')
    write(policies/'policy26'/'scaling_setspeed','1500000\n')
    policies.joinpath('policy47').rename(policies/'hidden-policy47')
    check('0-47','active experimental policy missing')

    # Generic AMD: the online validator must work beyond the old uint64 mask.
    policies.joinpath('hidden-policy47').rename(policies/'policy47')
    for cpu in range(48,128):
        policy=policies/f'policy{cpu}'
        policy.mkdir()
        for attr in ('scaling_governor','scaling_setspeed','boost'):
            write(policy/attr,(policies/'policy0'/attr).read_text())
        write(policy/'affected_cpus',str(cpu)+'\n')
    write(sysroot/'online','0-127\n')
    check('0-127')
    write(policies/'policy127/affected_cpus','126 127\n')
    check('0-127','active policy CPU membership changed')

print('PASS: actual offline environment validator skips EOF/unreadable/absent inactive policies; active policies, topology and Boost remain required')

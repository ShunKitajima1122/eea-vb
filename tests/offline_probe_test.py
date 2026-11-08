#!/usr/bin/env python3
"""Actual offline/fixed probe with existing fake-clock fixture, no CPU writes."""
import csv
import os
from pathlib import Path
import runpy
import subprocess
import tempfile

root=Path(__file__).resolve().parents[1]
# Reuse only the fixture DEFINITIONS, not the other module's test execution.
definitions=(root/'tests/adapted_test.py').read_text().split("with tempfile.TemporaryDirectory(prefix='adapted-v9-')",1)[0]
namespace={'__file__':str(root/'tests/adapted_test.py')}
exec(compile(definitions,'adapted_fixture','exec'),namespace)
core=namespace['core']
core=core.replace('for(;i<n;i++)samples[i]=loop();', 'for(;i<n;i++)samples[i]=loop()+((test_case==11 && have_first)?20:0);')
source=(root/'offline_probe.c').read_text().replace('#include "adapted_ftalat.c"',
        (root/'adapted_ftalat.c').read_text().replace('#include "settling_probe.c"',core))
source='#define _GNU_SOURCE\n#include <assert.h>\n#include <sys/resource.h>\n#include <signal.h>\nstatic const char *strategy;\n'+source
analyze=runpy.run_path(str(root/'analyze_adapted.py'))['analyze']
with tempfile.TemporaryDirectory(prefix='offline-probe-') as td:
    base=Path(td);src=base/'test.c';src.write_text(source);binary=base/'probe'
    subprocess.run(['gcc','-std=gnu11','-fgnu89-inline','-O2','-Wall','-Wextra','-Werror','-Wno-unused-function',
                    '-I'+str(root),str(src),str(root/'patched/ConfInterval.c'),'-lm','-o',str(binary)],check=True)
    def trial(mode,topology,strategy,case=0):
        folder=base/f'{mode}-{topology}-{strategy}-{case}';folder.mkdir()
        command=[str(binary),mode,topology,strategy,str(folder/'calibration-samples.csv'),str(folder/'raw.txt'),str(folder/'trials.csv'),'offline-probe-v1']
        p=subprocess.run(command,env=dict(os.environ,ADAPTED_TEST_CASE=str(case),TEST_BACKGROUND='1500000'),capture_output=True,text=True,timeout=20)
        assert p.returncode==0,p.stderr
        (folder/'probe.csv').write_text(p.stdout)
        assert f'OFFLINE_PROBE_COMPLETE mode={mode} topology={topology} trials=100 probe_rows=566' in p.stderr
        expected=7 if mode=='fixed-path' else 207
        assert f'TEST_REQUESTS={expected}' in p.stderr,(expected,p.stderr)
        code=analyze(str(folder),'4000',strategy,'2800000' if mode=='fixed-path' else '1500000','2800000',fixed_path=mode=='fixed-path')
        assert code==(2 if case==11 else 0)
        with (folder/'trials.csv').open() as f:rows=list(csv.DictReader(f))
        assert len(rows)==100
        if case==11:assert all(r['reason_mask']=='2' for r in rows)
        return folder
    fixtures={}
    for strategy in ('wait-5ms','iqr-stable'):
        for topology in ('online','offline'):
            fixtures[('fixed-path',topology,strategy)]=trial('fixed-path',topology,strategy)
            fixtures[('transition',topology,strategy)]=trial('transition',topology,strategy)
    folder=trial('fixed-path','offline','wait-5ms',11)
    original=(folder/'calibration-samples.csv').read_bytes()
    (folder/'calibration-samples.csv').write_text('broken\n')
    try:
        analyze(str(folder),'4000','wait-5ms','2800000','2800000',fixed_path=True)
        raise AssertionError('corrupt calibration accepted')
    except ValueError:pass
    (folder/'calibration-samples.csv').write_bytes(original)
    runpy.run_path(str(root/'tests/offline_wrapper_test.py'))['check'](root,fixtures,folder,base/'wrapper')
print('PASS: same run_pilot in fixed/transition and online/offline, zero in-trial fixed writes, real analyzer rejection and corrupt calibration')

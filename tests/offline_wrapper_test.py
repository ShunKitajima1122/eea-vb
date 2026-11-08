#!/usr/bin/env python3
"""Actual user orchestrator with real C-fixture outputs, no sudo or hotplug."""
import importlib.util
import os
from pathlib import Path
import shutil
import types


def check(root, fixtures, no_samples, base):
    base.mkdir();fake=base/'source';fake.mkdir();(fake/'build').mkdir()
    for name in ('background_dependency.py','analyze_adapted.py','summarize_settling.py'):
        shutil.copy2(root/name,fake/name)
    (fake/'SHA256SUMS').write_text('test-source\n')
    helper=base/'helper';helper.write_text('helper bytes\n')
    (fake/'build/ftalat_hotplug_helper').write_bytes(helper.read_bytes())
    for name in ('offline_probe','tsc_calibrate'):(fake/'build'/name).write_text('fake binary\n')
    boot=base/'boot';boot.write_text('boot\n')
    online=base/'online';online.write_text('0-15\n')
    spec=importlib.util.spec_from_file_location('offline_wrapper',root/'offline_contrast.py')
    m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
    m.ROOT=fake;m.HELPER=helper
    m.os=types.SimpleNamespace(geteuid=lambda:1000,getpid=os.getpid)
    def path(name):
        return {'/proc/sys/kernel/random/boot_id':boot,'/sys/devices/system/cpu/online':online}.get(str(name),Path(name))
    m.Path=path
    m.trusted_helper=lambda:None
    def topology():assert online.read_text().strip()=='0-15'
    m.initial_topology=topology
    calls=[];control={'no_samples':False,'fail':None}
    def run(command,**kw):
        if command[0]=='git':return types.SimpleNamespace(returncode=0,stdout='commit\n')
        if command[:2]==['sudo','-v'] or command[0]=='sha256sum' or command[0]=='bash':
            return types.SimpleNamespace(returncode=0)
        if Path(command[0]).name=='tsc_calibrate':
            kw['stdout'].write('sample,elapsed_ns,tsc_ticks,ticks_per_us\n')
            kw['stderr'].write('tsc_ticks_per_us=4000\nrelative_spread=0\n')
            return types.SimpleNamespace(returncode=0)
        assert command[:3]==['sudo','-n','--'] and command[3]==str(helper)
        assert command[command.index('--watch-pid')+1]==str(os.getpid())
        args=command[command.index('--',4)+1:]
        _,mode,top,strategy,cal,raw,trials,marker=args
        assert marker=='offline-probe-v1'
        assert ('--offline-background' in command)==(top=='offline')
        calls.append((mode,top))
        source=no_samples if control['no_samples'] and (mode,top)==('fixed-path','offline') else fixtures[(mode,top,strategy)]
        for name,destination in [('calibration-samples.csv',cal),('raw.txt',raw),('trials.csv',trials)]:
            shutil.copyfile(source/name,destination)
        kw['stdout'].write((source/'probe.csv').read_text())
        log='BOOST_RESTORATION errors=0\nHELPER_RESTORATION errors=0 child_status=0\n'
        if top=='offline':
            log+='HOTPLUG_DURING online=0,2\nHOTPLUG_RESTORATION errors=0\n'
        log+=f'OFFLINE_PROBE_COMPLETE mode={mode} topology={top} trials=100 probe_rows=566\n'
        rc=0
        if control['fail']=='restore' and top=='offline':
            log=log.replace('HOTPLUG_RESTORATION errors=0','HOTPLUG_RESTORATION errors=1');online.write_text('0,2\n');rc=1
        if control['fail']=='child':log=log.replace('child_status=0','child_status=1');rc=1
        kw['stderr'].write(log)
        return types.SimpleNamespace(returncode=rc)
    m.subprocess=types.SimpleNamespace(run=run,check_output=lambda *a,**k:'fake-gcc\n',DEVNULL=-3,CalledProcessError=RuntimeError)
    assert m.run(base/'complete','wait-5ms',False)==0
    assert calls==m.matrix(False)
    assert len((base/'complete/contrast-summary.csv').read_text().splitlines())==13
    calls.clear();control['no_samples']=True
    assert m.run(base/'empty','wait-5ms',True)==2
    assert calls==m.matrix(True)
    assert 'state=no_samples' in (base/'empty/contrast-status.txt').read_text()
    for failure,expected in [('restore',2),('child',1)]:
        calls.clear();control['no_samples']=False;control['fail']=failure;online.write_text('0-15\n')
        try:
            m.run(base/failure,'wait-5ms',False)
            raise AssertionError('continued after failure')
        except ValueError:
            assert len(calls)==expected
            assert 'state=failed' in (base/failure/'contrast-status.txt').read_text()
    print('PASS: offline contrast actual orchestrator order, flags, fixed/transition analysis, no samples and stop after child/re-online failure')

#!/usr/bin/env python3
"""Exercise the separate unprivileged reader and exact request boundaries."""
import csv
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
from unittest import TestCase

root = Path(__file__).resolve().parents[1]
raises = TestCase().assertRaises

with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp)
    hwmon = folder/'hwmon'
    dev = hwmon/'hwmon0'
    dev.mkdir(parents=True)
    module = folder/'voltage_trace.py'
    module.write_text((root/module.name).read_text().replace('/sys/class/hwmon',str(hwmon)))
    api = runpy.run_path(str(module))
    discover, analyze = api['discover'], api['analyze']
    (dev/'name').write_text('nct6775')
    (dev/'update_interval').write_text('1000')
    input0 = dev/'in0_input'
    input0.write_text('900\n')
    (dev/'in0_label').write_text('VSoC')
    assert discover(hwmon,'auto')['state']=='unavailable'
    with raises(ValueError):
        discover(hwmon,'required')
    (dev/'in0_label').write_text('Vcore')
    (dev/'in1_label').write_text('CPU Vcore')
    (dev/'in1_input').write_text('2500')
    assert discover(hwmon,'auto')['state']=='unavailable'
    with raises(ValueError):
        discover(hwmon,str(dev/'in1_input'))
    with raises(ValueError):
        discover(hwmon,str(dev/'name'))
    source = discover(hwmon,str(input0))
    (dev/'in1_label').write_text('CPU VID')
    assert source==discover(hwmon,'required') and source['update_interval_ms']=='1000'
    assert api['sampler_cpu']({0,2,26}, 26)==0
    assert api['sampler_cpu']({1,2,7}, 7)==1
    with raises(ValueError):
        api['sampler_cpu']({2,26}, 26)
    (folder/'voltage-source.json').write_text(json.dumps(source))
    capture = [sys.executable,'-I','-B',str(module),'capture',tmp,sys.executable,'-c']
    child = ('import os,time; print(sorted(os.sched_getaffinity(0))); '
             'time.sleep(.03); print(time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW)); time.sleep(.05)')
    (folder/'settings.txt').write_text('smt=on\n')
    with raises(ValueError):
        api['capture'](folder,[])
    (folder/'settings.txt').write_text('smt=on\ncpu2_sibling=3\n')
    out = subprocess.check_output([*capture,child],text=True,timeout=10)
    affinity, zero = out.splitlines()
    assert json.loads(affinity)==sorted(os.sched_getaffinity(0))
    raw = folder/'voltage-raw.csv'
    with raw.open() as f:
        assert any(int(zero)<=int(a)<=int(b)<=int(zero)+20000000 and mv=='900' and not err
                   for a,b,mv,err in list(csv.reader(f))[1:])

    (folder/'settings.txt').write_text('method=epyc7443p_trace_v1\ncpu_profile=epyc7443p\n'
        'strategy=trace-20ms-pilot\nstart_khz=1500000\ntarget_khz=2850000\n'
        'trials=2\ntsc_ticks_per_ns=2.85\n')
    with (folder/'probe.csv').open('w') as f, raw.open('w') as v:
        probe, voltage = csv.writer(f), csv.writer(v)
        probe.writerow('trial block write_begin_ns write_done_ns begin_ns end_ns thread_ns cycles'.split()
                       +[f'ticks_{i}' for i in range(100)])
        voltage.writerow(api['RAW'])
        for trial in range(2):
            zero = (trial+1)*10**9
            for block in range(-5,200):
                start = zero+block*100000-(2000 if block<0 else 0)
                probe.writerow([trial,block,zero-1000,zero,start,start+100000,100000,
                                150000 if block<0 else 285000]+[2052 if block<0 else 1080]*100)
            for offset,mv in [(-6000000,700),(-100000,800),(-1500,750),(200000,900),
                              (19900000,950),(19999000,990),(21000000,990)]:
                voltage.writerow([zero+offset,zero+offset+2000,mv,''])
    assert len(analyze(folder,write=False))==6 and not (folder/'voltage-status.json').exists()
    subprocess.run(['bash',str(root/'plot_results.sh'),'--offline',tmp],check=True,timeout=60)
    assert 'Sensor voltage (mV)' in (folder/'trace-voltage.svg').read_text()
    assert (folder/'trace-voltage.png').stat().st_size>0
    status = json.loads((folder/'voltage-status.json').read_text())
    assert status['state']=='recorded' and status['declared_interval_us']==1000000
    assert 'sensor update interval >= 20 ms' in status['warnings']
    assert 'sparse reads or gap > 2 ms' in status['warnings']
    with (folder/'trace-voltage.csv').open() as f:
        assert [int(r['millivolts']) for r in csv.DictReader(f)]==[800,900,950]*2
    with (folder/'voltage-trials.csv').open() as f:
        for row in csv.DictReader(f):
            assert row['post_reads']==row['distinct_mv']=='2'
            assert float(row['first_us'])==201 and float(row['last_us'])==19901
    (folder/'settings.txt').write_text('method=amd_trace_v3\ntrace_us=30000\n')
    with raw.open('a') as v:
        csv.writer(v).writerows([[zero+29998000,zero+30000000,975,''],[zero+30001000,zero+30002000,976,'']])
    assert [r['millivolts'] for r in analyze(folder,write=False)]==[800,900,950,990,990]*2+[975]
    (folder/'settings.txt').write_text('method=intel_trace_v1\ntrace_us=30000\n')
    assert [r['millivolts'] for r in analyze(folder,write=False)]==[800,900,950,990,990]*2+[975]
    raw.write_text(','.join(api['RAW'])+'\n1000000100,1000000300,,OSError\n')
    with raises(ValueError):
        analyze(folder)
    status = json.loads((folder/'voltage-status.json').read_text())
    assert status['state']=='partial' and status['read_errors']==1 and status['missing_trials']==[0,1]
    raw.write_text('bogus\n')
    with raises(ValueError):
        analyze(folder)

print('PASS: CPU voltage channel, reader affinity, timing, plots and missing data')

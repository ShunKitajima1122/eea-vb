#!/usr/bin/env python3
"""Run the actual companion's phase logic with fake clocks/frequency/cycles.
No root, real PMU, CPU affinity or CPUFreq operations.
"""
import csv
import io
import os
import subprocess
import tempfile
import itertools
from pathlib import Path

root = Path(__file__).resolve().parents[1]
source = (root / "settling_probe.c").read_text()
source = source.replace('#include "patched/loop.h"', 'static unsigned long loop(void);')
a = source.index('static uint64_t now_ns(')
b = source.index('static void active_until(', a)
source = source[:a] + r'''
static uint64_t fake_ns,last_request;
static unsigned fake_khz,requests,test_case,noise_count;
static uint64_t now_ns(clockid_t id){(void)id;fake_ns+=1000;return fake_ns;}
static uint64_t cycles_read(void){return test_case==5?0:fake_ns*(fake_khz?fake_khz:2800000)/1000000;}
static unsigned long loop(void){
 fake_ns+=1000;
 if(test_case==7 && ++noise_count%1000==0)return (fake_khz==1500000?200:100)+1000;
 if(fake_khz==1500000)return test_case==3 && requests>6?250:200;
 if(test_case==4 && requests>=9)return 150;
 if(test_case==6 && requests>4)return 104;
 if(requests>2 && (test_case==2 || (test_case==1 && fake_ns-last_request<2000000)))return 104;
 return 100;
}
void setFreq(unsigned c,unsigned khz){assert(c==2);fake_khz=khz;last_request=fake_ns;requests++;}
void waitCurFreq(unsigned c,unsigned khz){assert(c==2 && khz==fake_khz);}
void ftalat_port_init(unsigned c){
 assert(c==2);test_case=(unsigned)atoi(getenv("PROBE_TEST_CASE"));
 if(test_case==8){struct rlimit limit={1024,1024};assert(!setrlimit(RLIMIT_FSIZE,&limit));signal(SIGXFSZ,SIG_IGN);}
}
void pinCPU(int c){assert(c==2);}
char openFreqSetterFiles(void){return 0;}
void closeFreqSetterFiles(void){fprintf(stderr,"TEST_REQUESTS=%u\n",requests);}
void ftalat_failure_snapshot(const char *p,unsigned c){(void)p;(void)c;}
void ftalat_abort(const char *p){fprintf(stderr,"TEST_ABORT=%s\n",p);exit(1);}
''' + source[b:]
a = source.index('static int read_word(')
b = source.index('static void finish_reference(', a)
source = source[:a] + 'static void verify_environment(void){assert(requested==fake_khz || !requests);}\n' + source[b:]
source = '#include <assert.h>\n#include <sys/resource.h>\n#include <signal.h>\n' + source

with tempfile.TemporaryDirectory(prefix="settling-probe-") as td:
    base = Path(td)
    src, binary = base / "probe.c", base / "probe"
    src.write_text(source)
    subprocess.run(["gcc", "-std=gnu11", "-O2", "-Wall", "-Wextra", "-Werror", "-I"+str(root),
                    str(src), str(root / "patched/ConfInterval.c"), "-o", str(binary), "-lm"], check=True)

    run_ids = itertools.count()
    def run(case, mode="all"):
        raw = base / f'calibration-{next(run_ids)}.csv'
        result = subprocess.run([str(binary), mode, str(raw)], env=dict(os.environ, PROBE_TEST_CASE=str(case)),
                                capture_output=True, text=True, timeout=12)
        result.raw_path = raw
        return result

    def parse(text):
        return list(csv.DictReader(line for line in text.splitlines() if not line.startswith("#")))

    fixture_raw = None
    for mode, count, requests in (("all", 356, 36), ("control", 266, 6), ("settling", 294, 34)):
        p = run(0, mode)
        assert p.returncode == 0, p.stderr
        rows = parse(p.stdout)
        assert len(rows) == count and all(len(r) == 24 and None not in r for r in rows)
        assert f"TEST_REQUESTS={requests}" in p.stderr
        assert "PROBE_COMPLETE diagnostic_only=1 latency_validated=0" in p.stderr
        csv_path = base / (mode+".csv")
        csv_path.write_text(p.stdout)
        report = subprocess.run(["python3", str(root / "summarize_settling.py"), str(csv_path), str(p.raw_path)], capture_output=True, text=True)
        assert report.returncode == 0, report.stderr
        assert "latency_validated=0" in report.stdout
        assert len(parse(p.raw_path.read_text())) == 40000
        for khz in ('1500000','2800000'):
            cal=sorted((r for r in rows if r['kind']=='calibration-block' and r['requested_khz']==khz),key=lambda r:int(r['trial']))
            assert int(cal[0]['block_start_ns'])-int(cal[0]['request_done_ns'])>=200000000
            assert all(int(b['block_start_ns'])-int(a['block_end_ns'])>=1000000 for a,b in zip(cal,cal[1:]))
        if mode == 'all':fixture_raw = p.raw_path
    fixture = base / "all.csv"
    noisy=run(7);assert noisy.returncode==0,noisy.stderr
    noisy_path=base/'noisy.csv';noisy_path.write_text(noisy.stdout)
    report=subprocess.run(['python3',str(root/'summarize_settling.py'),str(noisy_path),str(noisy.raw_path)],capture_output=True,text=True)
    assert report.returncode==0,report.stderr
    assert 'above_q3_plus_1_5iqr=10 removed_samples=0' in report.stdout
    assert sum(int(r['ticks'])>1000 for r in parse(noisy.raw_path.read_text()))==40
    for case in (1, 2, 6):
        p = run(case)
        assert p.returncode == 0, p.stderr
        rows = parse(p.stdout)
        immediate = [r for r in rows if r["kind"] == "return-validation"]
        later = [r for r in rows if r["kind"] == "return-checkpoint" and r["checkpoint_us"] == "10000"]
        controls = [r for r in rows if r["kind"] == "control" and r["requested_khz"] == "2800000"]
        assert all(r["ci_overlap"] == ("1" if case == 2 else "0") for r in immediate)
        assert all(r["ci_overlap"] == ("0" if case == 6 else "1") for r in later)
        assert all(r["ci_overlap"] == ("0" if case == 6 else "1") for r in controls)
        for r in rows:
            if r["kind"] == "return-checkpoint":
                assert int(r["block_start_ns"]) >= int(r["detection_ns"]) + int(r["checkpoint_us"]) * 1000
        path = base / f"case{case}.csv"
        path.write_text(p.stdout)
        report = subprocess.run(["python3", str(root/"summarize_settling.py"), str(path), str(p.raw_path)], capture_output=True, text=True)
        assert report.returncode == 0, report.stderr
        if case == 2:
            assert 'startup_mean=100.000000 matched_mean=104.000000' in report.stdout
            assert 'reference_CI_matching=30/30 startup_CI_matching=0/30' in report.stdout
        if case == 1:
            # v7-style shifted reference: later performance recovers to baseline
            # even though every reference comparison remains false.
            legacy = [dict(r) for r in rows if r['kind'] not in ('calibration-block','startup-reference')]
            for r in legacy:
                if r['requested_khz'] == '2800000':
                    if r['kind'] == 'reference':r.update(mean_ticks='101',ci_low='101',ci_high='101')
                    elif int(r['ci_overlap']) >= 0:
                        r['ref_low']=r['ref_high']='101'
                        r['ci_overlap']=str(int(int(r['ci_low'])<=101<=int(r['ci_high'])))
            text = io.StringIO();writer=csv.DictWriter(text,fieldnames=list(rows[0]))
            writer.writeheader();writer.writerows(legacy);old=base/'legacy.csv';old.write_text(text.getvalue())
            result=subprocess.run(['python3',str(root/'summarize_settling.py'),str(old)],capture_output=True,text=True)
            assert result.returncode==0,result.stderr
            assert 'earliest_offset_us=10000 reference_CI_matching=0/10 baseline_CI_matching=10/10' in result.stdout
    for case, kind in ((3, "target-detection-limit"), (4, "return-detection-limit")):
        p = run(case)
        assert p.returncode != 0 and "PROBE_COMPLETE" not in p.stderr
        assert parse(p.stdout)[-1]["kind"] == kind
    bad = base / "bad.csv"
    frozen = run(5)
    bad.write_text(frozen.stdout)
    assert subprocess.run(["python3", str(root/"summarize_settling.py"), str(bad), str(frozen.raw_path)], capture_output=True).returncode != 0
    failed_write=run(8)
    assert failed_write.returncode!=0 and 'calibration raw output failed' in failed_write.stderr
    assert 'PROBE_COMPLETE' not in failed_write.stderr
    existing=base/'existing.csv';existing.write_text('do not overwrite\n')
    refused=subprocess.run([str(binary),'control',str(existing)],env=dict(os.environ,PROBE_TEST_CASE='0'),capture_output=True,text=True)
    assert refused.returncode!=0 and existing.read_text()=='do not overwrite\n' and 'PROBE_COMPLETE' not in refused.stderr
    # Reject incomplete, duplicate and prematurely timed checkpoint reports.
    rows = parse(fixture.read_text())
    changes = [rows[:-1], rows + [rows[-1]], []]
    early = [dict(r) for r in rows]
    next(r for r in early if r["kind"] == "return-checkpoint")["block_start_ns"] = "0"
    changes.append(early)
    for altered in changes:
        out = io.StringIO()
        writer = csv.DictWriter(out, fieldnames=list(rows[0]))
        writer.writeheader();writer.writerows(altered)
        bad.write_text(out.getvalue())
        assert subprocess.run(["python3", str(root/"summarize_settling.py"), str(bad), str(fixture_raw)], capture_output=True).returncode != 0
    # Raw data must be complete and reproduce both aggregate and block stats.
    raw_rows = parse(fixture_raw.read_text())
    wrong_value = [dict(r) for r in raw_rows];wrong_value[0]['ticks']='999'
    wrong_block = [dict(r) for r in raw_rows];wrong_block[-1]['block_index']='0'
    for changed in (raw_rows[:-1], raw_rows+[raw_rows[0]], wrong_value, wrong_block):
        text=io.StringIO();writer=csv.DictWriter(text,fieldnames=list(raw_rows[0]))
        writer.writeheader();writer.writerows(changed);bad_raw=base/'bad-raw.csv';bad_raw.write_text(text.getvalue())
        assert subprocess.run(['python3',str(root/'summarize_settling.py'),str(fixture),str(bad_raw)],capture_output=True).returncode!=0
print("PASS: v8 shared calibration blocks/raw samples, startup bias vs drift, delayed recovery, v7 baseline-comparison regression, limits and corrupt-output rejection")

#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Simulated capture and restoration tests. No writes to CPU settings."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import analyze_intel_response as analysis
import experiment_intel_response as runner
from cpu_identity import identify


def fake_capture(path, env, n, noisy=False):
    step=env['window_us']*1000
    lo,hi=1500000,env['high']
    plan=[(a,a) for a in env['controls']]*3 + [(lo,hi),(hi,lo)]*n
    with path.open('w') as raw:
        for i,(a,b) in enumerate(plan):
            ts=list(range(21_900_000,24_000_001,step))
            print(f'R,{i},{a},{b},1000000,21990000,21995000,22000000,{len(ts)},{len(ts)-1}',file=raw)
            cycles=200000
            adds=[]
            for k,t in enumerate(ts):
                valid=int(not noisy or k%4!=0)
                print(f'P,{t},{cycles},{t},100,{t},{t},{valid}',file=raw)
                f=a if t<22_050_000 or a==b else (2000000 if t<22_100_000 else b)
                cycles+=step*f//1000000
                adds.append(f'A,{t+200},{t+1000},{3200000000//f}')
            print('\n'.join(adds[:-1]),file=raw)


class ResponseTest(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)
        self.env=dict(protocol='intel-response-v1',cpu=1,controller_cpu=0,high=2300000,
                      controls=[1500000,2000000,2100000,2300000,2050000], window_us=5,
                      policies={f'policy{i}':{} for i in range(4)},
                      background_scope='all',background_requested_khz=800000,
                      background_policies=['policy0','policy2','policy3'])

    def test_c_acquisition_and_csv(self):
        # Exercise the actual capture loop with virtual time. No helper, sysfs or PMU.
        fixture = r"""
static uint64_t virtual_time;
static struct sample virtual_pmu(void) {
    struct sample s={.wall=virtual_time,.thread=virtual_time,.cycles=virtual_time*2,
                     .cost=10,.enabled=virtual_time,.running=virtual_time,.valid=1};
    return s;
}
#define sample_counter() virtual_pmu()
#define now(x) (virtual_time+=500)
#define loop() 1632UL
#define wait_until(due) (virtual_time=(due))
#define main production_main
"""
        driver = r"""
#undef main
int main(void) {
    unsigned fixed[]={1500000,2000000,2100000,2300000,2050000};
    for (unsigned i=0;i<35;i++) {
        struct run *r=&runs[i];
        r->from=i<15?fixed[i%5]:(i%2?1500000:2300000);
        r->to=i<15?r->from:(i%2?2300000:1500000);
        r->initial=1000000;
        r->begin=21000000;
        r->done=21005000;
        atomic_store(&r->due,r->begin);
        atomic_store(&r->finish,r->done+POST);
        observe(r,5000);
        output(i);
    }
    return 0;
}
"""
        src=(ROOT/'intel_response.c').read_text().replace(
            '#include <sys/prctl.h>', '#include <sys/prctl.h>\n'+fixture)
        binary=self.path/'fixture'
        subprocess.run(['gcc','-std=c11','-O2','-pthread','-I',str(ROOT),'-x','c','-',
                        '-o',str(binary)],input=src+driver,text=True,check=True)
        out=self.path/'capture.csv'
        with out.open('w') as f:
            subprocess.run([str(binary)],stdout=f,check=True,timeout=10)
        rows=list(analysis.records(out,self.env,10))
        self.assertEqual(len(rows),35)
        _,_,_,_,p,adds=rows[0]
        t,u,f,v,ticks,na=analysis.windows(p,adds,5000)
        self.assertEqual(t[0],-205000)
        self.assertEqual(u[-1],2_000_000)
        self.assertTrue(v.all() and (ticks==1632).all() and (f==2000).all())

    def test_i5(self):
        text=('processor : 1\nvendor_id : GenuineIntel\ncpu family : 6\nmodel : 78\n'
              'model name : Intel(R) Core(TM) i5-6200U CPU @ 2.30GHz\n')
        self.assertEqual(identify(1,'intel-response',text)['model'],78)
        for cpu,profile in [(1,'intel-periodic'),(2,'intel-response')]:
            with self.assertRaises(ValueError):
                identify(cpu,profile,text)

    def test_all_background(self):
        for n in (10,100):
            cmd=runner.command(self.env,n)
            for opt,value in [('--scope','all'),('--background-khz','800000'),
                              ('--from-khz','1500000'),('--to-khz','2300000'),
                              ('--rt-priority','0')]:
                self.assertEqual(cmd[cmd.index(opt)+1],value)
            self.assertIn('--cycles-times',cmd)
        lines=['HELPER pid=1 scope=all policies=4 recovery=/tmp/example',
               'BACKGROUND requested_khz=800000 policies=3',
               *[f'POLICY id={i} baseline=800000' for i in range(4)]]
        self.assertTrue(runner.background_matches(self.env,lines))
        for i in (0,1,2,4,5):
            self.assertFalse(runner.background_matches(self.env,lines[:i]+lines[i+1:]))
        lines[-1]='POLICY id=3 baseline=1500000'
        self.assertFalse(runner.background_matches(self.env,lines))

    def test_background_limits(self):
        for i in (0,1,2,3):
            p=self.path/f'policy{i}'
            p.mkdir()
            for attr,value in [('affected_cpus',str(i)),('scaling_available_governors','userspace'),
                               ('scaling_min_freq','800000'),('scaling_max_freq','3000000')]:
                (p/attr).write_text(value)
        args=(self.path/'policy1',{1,3},'all',runner.BACKGROUND)
        check=runner.common['background_policies']
        self.assertEqual(check(*args),self.env['background_policies'])
        (self.path/'policy0/scaling_min_freq').write_text('1000000')
        with self.assertRaisesRegex(ValueError,'policy0'):
            check(*args)

    def test_requires_all_policy_permission(self):
        with patch.object(sys,'argv',['runner','--pilot',str(self.path/'pilot')]), \
             patch.object(runner.os,'geteuid',return_value=1000), \
             patch.object(runner.subprocess,'run'), patch.object(runner,'snapshot',return_value=self.env), \
             patch.object(runner,'capture') as capture, contextlib.redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(SystemExit):
                runner.main()
            self.assertIn('--allow-all-policies',err.getvalue())
            capture.assert_not_called()

    def test_parser_timing(self):
        path=self.path/'capture.csv'
        fake_capture(path,self.env,10)
        data=list(analysis.records(path,self.env,10))
        self.assertEqual(len(data),35)
        _,a,b,start,p,adds=data[15]
        self.assertEqual((a,b,start),(1500000,2300000,-5000))
        t,u,f,v,m,_=analysis.windows(p,adds,5000)
        self.assertEqual(list(f[[20,30,40]]),[1500,2000,2300])
        self.assertEqual(list(t[[20,30,40]]),[0,50000,100000])
        self.assertEqual(m[30],1600)
        self.assertTrue(v.all())
        p[4,5]-=50
        self.assertFalse(analysis.windows(p,adds,5000)[3][3])
        path.write_text('R,0\n')
        with self.assertRaises(ValueError):
            list(analysis.records(path,self.env,10))

    def test_plots_and_quality(self):
        path=self.path/'capture.csv'
        runner.save(self.path/'settings.json',dict(environment=self.env,trials=10))
        for bad in (False,True):
            fake_capture(path,self.env,10,noisy=bad)
            runner.save(self.path/'status.json',dict(restored=True,capture_sha256=runner.digest(path)))
            with contextlib.redirect_stdout(io.StringIO()):
                analysis.analyze(self.path,0)
            summary=json.loads((self.path/'summary.json').read_text())
            self.assertEqual(summary['ready'],not bad)
            self.assertTrue(summary['controls_100mhz_resolved'])
            for name in ['1500-to-2300','2300-to-1500']:
                for metric in ['frequency','ticks']:
                    for suffix in ['000','000-early','trials']:
                        self.assertTrue((self.path/name/f'{metric}-{suffix}.png').read_bytes().startswith(b'\x89PNG'))
            self.assertEqual(len(list(self.path.glob('*/frequency-000.png'))),7)

    def test_pilot_gate(self):
        for name in ['capture.csv','helper.log']:
            (self.path/name).write_text('HELPER_RESTORATION errors=0 child_status=0\n')
        runner.save(self.path/'settings.json',dict(environment=self.env,trials=10))
        runner.save(self.path/'after.json',self.env)
        runner.save(self.path/'summary.json',dict(ready=True))
        runner.save(self.path/'status.json',dict(restored=True,complete=True,
                    capture_sha256=runner.digest(self.path/'capture.csv'),
                    summary_sha256=runner.digest(self.path/'summary.json')))
        runner.verify_pilot(self.path,self.env)
        with self.assertRaises(ValueError):
            runner.verify_pilot(self.path,dict(self.env,window_us=10))
        (self.path/'capture.csv').write_text('truncated')
        with self.assertRaises(ValueError):
            runner.verify_pilot(self.path,self.env)

    def test_incomplete_restoration_stops_before_plot(self):
        env=dict(self.env,binary_sha256='x',helper_sha256='x')
        out=self.path/'failed'
        with patch.object(runner,'snapshot',return_value=dict(self.env)), \
             patch.object(runner,'digest',return_value='x'), \
             patch.object(runner.subprocess,'run',return_value=subprocess.CompletedProcess([],0)), \
             patch.object(runner,'analyze') as post:
            with self.assertRaisesRegex(ValueError,'restoration unconfirmed'):
                runner.capture(None,out,env,10)
            post.assert_not_called()
            self.assertFalse(json.loads((out/'status.json').read_text())['restored'])
            with self.assertRaises((ValueError,OSError)):
                runner.verify_pilot(out,env)


if __name__=='__main__':
    unittest.main()

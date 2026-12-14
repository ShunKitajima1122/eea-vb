#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Intel continuous TSC tests. No access to CPUFreq, PMU, or sudo."""
import contextlib
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import analyze_intel_tsc as analysis
import experiment_intel_response as runner


class IntelTscTest(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out=Path(tmp.name)
        self.grid=list(range(1500,2801,100))
        self.env=dict(protocol='intel-tsc-v1',cpu=2,high=2800000,window_us=0,
                      controls=[x*1000 for x in self.grid])

    def fixture(self):
        path=self.out/'capture.csv'
        plan=[(f,f) for f in self.grid]*3+[(1500,2800),(2800,1500)]*10
        with path.open('w') as raw:
            print('T,3300',file=raw)
            for i,(a,b) in enumerate(plan):
                done=10**16+i*100000000
                print(f'R,{i},{a*1000},{b*1000},{done-66016500},{done-16500},{done-16500},{done},1104',file=raw)
                for us in range(-206,2002,2):
                    f=a if us<20 or a==b else (2050 if us<50 else b)
                    t=done+us*3300
                    print(f'{t},{t+round(8+3500000/f)}',file=raw)
        runner.save(self.out/'settings.json',dict(environment=self.env,trials=10))
        runner.save(self.out/'status.json',dict(restored=True,capture_sha256=runner.digest(path)))
        return path

    def test_helper(self):
        for n in (10,100):
            cmd=runner.command(self.env,n)
            self.assertIn('--no-cycles',cmd)
            self.assertNotIn('--cycles-times',cmd)
            self.assertEqual(cmd[-4:],[str(runner.TSC_BINARY),'2','2800000',str(n)])
            self.assertEqual(cmd[cmd.index('--background-khz')+1],'800000')
            self.assertEqual(cmd[cmd.index('--scope')+1],'all')

    def test_pmu_gate(self):
        runner.save(self.out/'summary.json',dict(controls_100mhz_resolved=False))
        with patch.object(runner,'digest',return_value='pmu'), patch.object(runner,'verify_pilot') as verify:
            with self.assertRaisesRegex(ValueError,'not separated'):
                runner.verify_pmu(self.out,self.env)
            verify.assert_called_once_with(self.out,dict(self.env,protocol='intel-response-v1',
                window_us=10,controls=[1500000,2000000,2100000,2800000],binary_sha256='pmu'))

    def test_roundtrip(self):
        path=self.fixture()
        with contextlib.redirect_stdout(io.StringIO()):
            analysis.analyze(self.out,0)
        result=json.loads((self.out/'summary.json').read_text())
        self.assertTrue(result['ready'])
        self.assertLess(max(abs(row['held_out_mhz']-row['mhz']) for row in result['controls']),2)
        for direction in ('1500-to-2800','2800-to-1500'):
            self.assertEqual(result['directions'][direction]['quality_trials'],10)
            self.assertEqual(len(list((self.out/direction).glob('*.png'))),7)
        self.assertTrue((self.out/'calibration.png').is_file())
        with (self.out/'samples.csv').open() as f:
            row=next(line for line in f if line.startswith('42,30.000000,'))
        self.assertAlmostEqual(float(row.split(',')[-1]),2050,delta=2)
        path.write_text('T,3300\n')
        with self.assertRaisesRegex(ValueError,'changed capture'):
            analysis.analyze(self.out,0)
        with self.assertRaises(ValueError):
            analysis.read_capture(path,self.grid,10)

    def test_collapsed_controls(self):
        _,runs=analysis.read_capture(self.fixture(),self.grid,10)
        for a,b,_,_,_,t in runs:
            if a==b==2100:
                t[:]=1758
        result=analysis.calibration(self.grid,runs)
        self.assertFalse(result['controls_100mhz_resolved'])
        self.assertFalse(result['calibration_ok'])


if __name__=='__main__':
    unittest.main()

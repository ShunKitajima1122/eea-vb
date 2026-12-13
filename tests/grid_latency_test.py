#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Synthetic controls and adjacent-step cases. No access to CPU settings."""
import csv
from pathlib import Path
import runpy
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
identify = runpy.run_path(str(ROOT/'cpu_identity.py'))['identify']
grid = runpy.run_path(str(ROOT/'grid_latency.py'))


class SignatureTest(unittest.TestCase):
    def test_selected_cpu(self):
        amd = ('processor : 2\nvendor_id : AuthenticAMD\ncpu family : 26\nmodel : 2\n'
               'model name : AMD EPYC 9175F 16-Core Processor\n')
        other = amd.replace('9175F', '9175FX')
        mixed = amd.replace('processor : 2','processor : 0')+'\n'+other
        self.assertEqual(identify(2,'epyc9175f',amd)['family'],26)
        for bad in [mixed, amd.replace('AMD\n','Intel\n'), amd.replace('26','25'),
                    amd.replace('model : 2','model : 3'), amd+'\n'+amd]:
            with self.assertRaises(ValueError):
                identify(2,'epyc9175f',bad)
        for model,brand in [(158,'E-2136'),(106,'Gold 6326')]:
            intel = (f'processor : 2\nvendor_id : GenuineIntel\ncpu family : 6\nmodel : {model}\n'
                     f'model name : Intel(R) Xeon(R) {brand} CPU @ 3.30GHz\n')
            self.assertEqual(identify(2,'intel-periodic',intel)['model'],model)
            with self.assertRaises(ValueError):
                identify(2,'epyc9175f',intel)


class GridTest(unittest.TestCase):
    def setUp(self):
        self.refs = {1500000:dict(low_ticks=2982, high_ticks=3066, cycles_per_thread_us=1520),
                     2800000:dict(low_ticks=1596, high_ticks=1680, cycles_per_thread_us=2820)}
        def row(i):
            return dict(trial=0, valid=1, gap_us=2, begin_us=i*100, end_us=i*100+98,
                        median_ticks=3024 if i<0 else (1680 if i<130 else 1638),
                        cycles_per_thread_us=1520 if i<0 else (2720 if i<130 else 2820))
        self.rows = [row(i) for i in range(-5, 200)]

    def evaluate(self):
        return grid['evaluate'](self.rows, self.refs, 1500000, 2800000)

    def test_adjacent_and_timing(self):
        result = self.evaluate()
        self.assertEqual(result['tick_only_end_us'],98)
        self.assertEqual(result['arrival_us'],13098)
        self.assertEqual(result['confirmed_us'],13298)
        self.assertEqual(result['validation_end_us'],13798)
        self.assertEqual(result['accepted'],1)
        self.rows[135]['median_ticks']=1596
        self.rows[136]['median_ticks']=1680
        self.assertEqual(self.evaluate()['arrival_us'],13098)
        self.rows[136]['valid']=0
        self.assertEqual(self.evaluate()['arrival_us'],13298)
        self.rows[138]['gap_us']=101
        self.assertEqual(self.evaluate()['arrival_us'],13398)

    def test_sweep_plan_and_inverse(self):
        sweep=runpy.run_path(str(ROOT/'grid_sweep.py'))
        tasks=list(sweep['plan']('grid-sweep'))
        self.assertEqual(len(tasks),6)
        self.assertEqual(set(tasks), {(0,x,y,100) for x,y in sweep['PAIRS']})
        self.assertEqual(len(list(sweep['plan']('grid-sweep', legacy=True))),60)
        refs={k:dict(mean_center_ticks=17+4500000/(k/1000)) for k in (1500000,4200000)}
        model=grid['fit_ticks'](refs)
        self.assertAlmostEqual(grid['estimate_mhz'](17+4500000/2800,model),2800)
        self.assertEqual(grid['estimate_mhz'](10,model),'')

    def test_missing_and_rejections(self):
        for r in self.rows[135:]:
            r['cycles_per_thread_us']=2770  # exactly half a step: ambiguous
        self.assertIn('no_confirmation', self.evaluate()['reason'])
        self.assertEqual(self.evaluate()['arrival_us'],'')
        self.setUp()
        self.rows[0]['valid']=self.rows[1]['valid']=0
        self.rows[138]['valid']=self.rows[139]['valid']=0
        for r in self.rows[-12:]:
            r['valid']=0
        self.assertEqual(self.evaluate()['reason'],'baseline|tail|validation')

    def test_measured_quantum_and_corruption(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'grid-control.csv'
            for quantum in (42,21):
                with path.open('w',newline='') as stream:
                    w=csv.writer(stream)
                    w.writerow(['khz','block','wall_ns','thread_ns','cycles']+[f'ticks_{j}' for j in range(100)])
                    for freq,center in [(1500000,3024),(2800000,1596)]:
                        for i in range(100):
                            w.writerow([freq,i,50000,50000,freq//20]+[center]*99+[center+quantum])
                refs=grid['calibrate'](path)
                self.assertEqual(refs[2800000]['high_ticks'],1596+quantum)
                if quantum==42:
                    grid['calibrate'](path, strict=True)
                    # GCD 42 can be caused by large gaps without an adjacent pair.
                    spaced=Path(tmp)/'spaced.csv'
                    spaced.write_text(path.read_text().replace(',3066',',3234').replace(',1638',',1806'))
                    self.assertEqual(grid['calibrate'](spaced)[1500000]['gcd_ticks'],42)
                    with self.assertRaises(ValueError):
                        grid['calibrate'](spaced, strict=True)
                else:
                    with self.assertRaises(ValueError):
                        grid['calibrate'](path, strict=True)
                path.write_text(path.read_text().replace(',3024,',',3025,',1))
                with self.assertRaises(ValueError):
                    grid['calibrate'](path)


if __name__ == '__main__':
    unittest.main()

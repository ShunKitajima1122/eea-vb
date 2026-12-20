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
    def test_automatic_amd_selection(self):
        flags = 'flags : lm constant_tsc nonstop_tsc rdtscp msr\n'
        amd = ('processor : 2\nvendor_id : AuthenticAMD\ncpu family : 25\nmodel : 1\n'
               'model name : AMD EPYC 7373X 16-Core Processor\n')
        other = amd.replace('7373X','7373XL')
        mixed = other.replace('processor : 2','processor : 0')+'\n'+amd
        for record in (mixed, amd.replace('7373X','7443P'), other, amd.replace('25','26'),
                       amd.split('model name')[0]):
            self.assertEqual(identify(2,'amd-acpi',record+flags)['vendor'],'AuthenticAMD')
        for bad in (amd, amd.replace('AuthenticAMD','GenuineIntel')+flags, other,
                    amd+flags+'\n'+amd+flags, amd.replace('processor : 2','processor : 0')+flags):
            with self.assertRaises(ValueError):
                identify(2,'amd-acpi',bad)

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
    def test_calibrated_trace(self):
        plot = grid['plot']
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder/'settings.txt').write_text(
                'method=amd_trace_v3\ntrace_us=30000\nstrategy=trace-30ms-pilot\ntrials=2\n'
                'tsc_ticks_per_ns=3\nlevels_khz=1500000,3000000\nstart_khz=1500000\ntarget_khz=3000000\n')
            # D(f) = 40 + 3240000/f. Both checks are exactly at the 75 MHz limit.
            calibration = folder/'trace-calibration.csv'
            calibration.write_text('khz,center_ticks,check_ticks,usable,pmu_mhz,estimated_mhz,error_mhz\n'
                                   '1500000,2200,2200,90,1575,1500,75\n3000000,1120,1120,99,2925,3000,75\n')
            with (folder/'probe.csv').open('w') as stream:
                w = csv.writer(stream)
                w.writerow('trial block write_begin_ns write_done_ns begin_ns end_ns'.split()+
                           [f'ticks_{i}' for i in range(100)])
                for trial in range(2):
                    zero = (trial+1)*10**9
                    for block in range(-5,300):
                        begin = zero+block*100000-(1000 if block<0 else 0)
                        d = 2200 if block<0 else 1660 if block<280 else 1120
                        w.writerow([trial,block,zero-1000,zero,begin,begin+100000]+[d]*90+[9999]*10)
            rows = plot['read_trace'](folder)
            self.assertEqual(len(rows),610)
            self.assertAlmostEqual(rows[5]['estimated_mhz'],2000)
            self.assertEqual(rows[-1]['valid'],1)
            quality = plot['matched_quality'](rows[:305],1500,3000,30000,'estimated_mhz')
            self.assertEqual((quality['quality_ok'],quality['tail_blocks'],quality['coverage_fraction']),(1,20,1))
            plot['validate_trace'](folder)
            calibration.write_text(calibration.read_text().replace('1575,1500,75','1576,1500,76'))
            with self.assertRaisesRegex(ValueError,'cross-check failed'):
                plot['validate_trace'](folder)

    def test_trace_quality_boundaries(self):
        quality=runpy.run_path(str(ROOT/'plot_results.py'))['matched_quality']
        # Exactly 90% coverage with a 250 us gap after each group of blocks.
        run=[dict(block=-i,valid=1,cycles_per_thread_us=3150) for i in range(1,6)]
        for i in range(120):
            end=(i//15)*2500+(i%15+1)*150
            run.append(dict(block=i,valid=1,begin_us=end-150,end_us=end,cycles_per_thread_us=1425))
        result=quality(run,3000,1500)
        self.assertEqual((result['quality_ok'],result['coverage_fraction'],result['max_unobserved_us']),(1,.9,250))
        run[-1]['end_us']-=.001
        result=quality(run,3000,1500)
        self.assertEqual(result['quality_failures'],'coverage<90%;gap>250us')
        self.assertEqual((result['unobserved_begin_us'],result['unobserved_end_us']),(19749.999,20000))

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

    def test_moving_window_result(self):
        sweep=runpy.run_path(str(ROOT/'grid_sweep.py'))
        cfg=dict(cpu_profile='amd-acpi',levels_khz='800000,4900000',timeout_us='51000',
                 fixed_wait_us='5000',window_samples='20',confirmation_windows='5',
                 validation_windows='5',required_hits='4',return_timeout_us='51000',zero='write_done')
        row=dict(trial='0',accepted='1',arrival_us='45000',reason='ok',baseline_hits='5',
                 validation_hits='4',jitter_us='999',return_candidate_us='20',return_confirmed_us='80',
                 return_end_us='180',return_hits='4',candidate_us='45000',confirmed_us='45080',end_us='45180')
        validate=sweep['moving_rows']
        self.assertEqual(validate([row],ROOT,1,cfg),[row])
        for key,bad in [('confirmed_us','45000'),('arrival_us','45180'),('end_us','51001'),
                        ('return_hits','3'),('validation_hits','3'),('jitter_us','1000')]:
            with self.assertRaises(ValueError):
                validate([dict(row,**{key:bad})],ROOT,1,cfg)
        with self.assertRaises(ValueError):
            validate([row],ROOT,1,dict(cfg,window_samples='100'))

    def test_sweep_plan_and_inverse(self):
        sweep=runpy.run_path(str(ROOT/'grid_sweep.py'))
        tasks=list(sweep['plan']('grid-sweep'))
        self.assertEqual(len(tasks),6)
        self.assertEqual(set(tasks), {(0,x,y,100) for x,y in sweep['PAIRS']})
        self.assertEqual(len(list(sweep['plan']('grid-sweep', legacy=True))),60)
        for mode, legacy, n in [('latency-only', False, 10000), ('latency-only', True, 100),
                                ('latency-only-pilot', False, 10)]:
            actual = list(sweep['plan'](mode, legacy=legacy, pairs=sweep['PAIRS']))
            self.assertEqual(actual, [(b,x,y,n) for b,x,y,_ in tasks])
        for count in (100,1000,10000):
            archive = list(sweep['plan']('latency-only',recorded_trials=count,pairs=sweep['PAIRS']))
            self.assertEqual(archive, [(b,x,y,count) for b,x,y,_ in tasks])
        for mode in ('trace-30ms','trace-30ms-pilot','latency-only','latency-only-pilot'):
            with self.assertRaises(ValueError):
                list(sweep['plan'](mode))
            pairs=((800000,2500000),(2500000,800000))
            actual=list(sweep['plan'](mode,pairs=pairs))
            self.assertEqual({(a,b) for _,a,b,_ in actual},set(pairs))
            self.assertEqual(len(actual),2)
        self.assertEqual({n for *_,n in sweep['plan']('trace-30ms',pairs=pairs)},{10})
        refs={k:dict(mean_center_ticks=17+4500000/(k/1000)) for k in (1500000,4200000)}
        model=grid['fit_ticks'](refs)
        self.assertAlmostEqual(grid['estimate_mhz'](17+4500000/2800,model),2800)
        self.assertEqual(grid['estimate_mhz'](10,model),'')

    def test_model_band_midpoints(self):
        fit=dict(a_ticks=-7.0, b_tick_mhz=4566800.0)
        D=lambda f: -7.0+4566800.0/f
        for khz in (1500000, 2800000, 4200000):
            band=grid['model_band'](fit, khz)
            f=khz/1000
            self.assertAlmostEqual(band['center_ticks'], D(f))
            self.assertAlmostEqual(band['low_ticks'], (D(f)+D(f+100))/2)
            self.assertAlmostEqual(band['high_ticks'], (D(f)+D(f-100))/2)
            # Convex D: wider toward the slower neighbour.
            self.assertLess(band['w_low_ticks'], band['w_high_ticks'])
        band=grid['model_band'](fit, 4200000)
        self.assertAlmostEqual(band['w_high_ticks'], 13.26, places=2)
        # Narrower than the q=42 quantum, so a median band could not separate 4.1 GHz.
        self.assertLess(band['w_high_ticks'], grid['EXPECTED_Q']/2)
        with self.assertRaises(ValueError):
            grid['model_band'](fit, 100000)
        with self.assertRaises(ValueError):
            grid['model_band'](dict(a_ticks=0, b_tick_mhz=-1), 1500000)

    def test_mean_band_separates_adjacent_step(self):
        fit=dict(a_ticks=-7.0, b_tick_mhz=4566800.0)
        D=lambda f: -7.0+4566800.0/f
        refs={1500000:dict(low_ticks=2982, high_ticks=3066, cycles_per_thread_us=1520),
              4200000:dict(low_ticks=1050, high_ticks=1134, cycles_per_thread_us=4280)}
        bands={k:grid['model_band'](fit,k) for k in refs}
        def row(i):
            mhz=1500 if i<0 else min(4200, 1500+100*(i//10))  # 100 MHz per ms
            cycles=1520+(mhz-1500)*(4280-1520)/2700
            return dict(trial=0, valid=1, gap_us=2, begin_us=i*100, end_us=i*100+98,
                        mean_ticks=D(mhz), trimmed_mean_ticks=D(mhz), outlier_samples=0,
                        median_ticks=1092 if mhz>=4100 else D(mhz), cycles_per_thread_us=cycles)
        rows=[row(i) for i in range(-5, 400)]
        result=grid['evaluate'](rows, refs, 1500000, 4200000, 40000, bands)
        self.assertNotIn('tick_only_end_us', result)
        # The 4.1 GHz plateau starts at 26 ms. Its median 1092 is in the q band, its mean is not.
        self.assertEqual(result['band_only_end_us'], 27098)
        self.assertEqual(result['arrival_us'], 27098)
        self.assertEqual(result['accepted'], 1)
        legacy=grid['evaluate'](rows, refs, 1500000, 4200000, 40000)
        self.assertEqual(legacy['tick_only_end_us'], 26098)
        # One interruption sample: the raw mean leaves the band, the trimmed mean does not.
        for i in (1, 3):
            rows[i]['mean_ticks']+=400
            rows[i]['outlier_samples']=1
        self.assertEqual(grid['evaluate'](rows, refs, 1500000, 4200000, 40000, bands)['baseline_hits'], 5)
        # Too many interruption samples: the block is never in the band.
        for i in (1, 3):
            rows[i]['outlier_samples']=grid['MAX_OUTLIERS']+1
        result=grid['evaluate'](rows, refs, 1500000, 4200000, 40000, bands)
        self.assertEqual((result['baseline_hits'], result['reason']), (3, 'baseline'))

    def test_trimmed_mean(self):
        trimmed=grid['plot']['trimmed_mean']
        self.assertEqual(trimmed([3024]*98+[3066, 40362]), ((3024*98+3066)/99, 1))
        # A whole 100 MHz step is kept.
        self.assertEqual(trimmed([3024]*50+[3255]*50), (3139.5, 0))
        self.assertEqual(trimmed([1092]*60+[3024]*40), (1092, 40))

    def test_sweep_bands_checked_against_controls(self):
        sweep=runpy.run_path(str(ROOT/'grid_sweep.py'))
        fit=dict(a_ticks=-7.0, b_tick_mhz=4566800.0)
        D=lambda f: -7.0+4566800.0/f
        refs={1500000:dict(valid_blocks=100), 4200000:dict(valid_blocks=100)}
        means={1500000:[D(1500)]*100, 4200000:[D(4200)]*80+[D(4100)]*20}
        bands=sweep['tick_bands'](refs, fit, means)
        self.assertEqual(bands[4200000]['fixed_inside_blocks'], 80)
        means[4200000][79]=D(4100)
        with self.assertRaises(ValueError):
            sweep['tick_bands'](refs, fit, means)
        # Blocks without a trimmed mean count against the 80%.
        means[4200000]=[D(4200)]*80
        self.assertEqual(sweep['tick_bands'](refs, fit, means)[4200000]['fixed_valid_blocks'], 100)
        means[4200000].pop()
        with self.assertRaises(ValueError):
            sweep['tick_bands'](refs, fit, means)

    def test_trimmed_calibration(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'grid-control.csv'
            with path.open('w',newline='') as stream:
                w=csv.writer(stream)
                w.writerow(['khz','block','wall_ns','thread_ns','cycles']+[f'ticks_{j}' for j in range(100)])
                for freq,center in [(1500000,3024),(4200000,1092)]:
                    for i in range(100):
                        extra=[center*13] if i<30 else [center+42]
                        many=[center*13]*11 if i==99 else [center]*11
                        w.writerow([freq,i,50000,50000,freq//20]+[center]*88+many+extra)
            raw, trimmed = {}, {}
            refs=grid['calibrate'](path, (1500000,4200000), means=raw)
            refs_t=grid['calibrate'](path, (1500000,4200000), means=trimmed, trimmed=True)
            self.assertEqual(len(raw[4200000]), 100)
            self.assertEqual(len(trimmed[4200000]), 99)
            self.assertEqual(refs_t[4200000]['valid_blocks'], 100)
            self.assertAlmostEqual(refs_t[4200000]['mean_center_ticks'], 1092+42/100)
            self.assertGreater(max(raw[4200000]), 1092+100)
            self.assertLess(max(trimmed[4200000]), 1092+1)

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

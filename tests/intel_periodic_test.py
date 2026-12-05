#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
import importlib.util
from pathlib import Path
import tempfile
import unittest

script = Path(__file__).resolve().parents[1] / 'experiment_intel_periodic.py'
spec = importlib.util.spec_from_file_location('periodic', script)
periodic = importlib.util.module_from_spec(spec)
spec.loader.exec_module(periodic)


class TrackingTest(unittest.TestCase):
    def test_write_boundary_and_missing_requests(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            start, period = 1000, 2_000_000
            rows = [f'META,{start},{start + periodic.DURATION_NS},5,2000']
            for i in range(50):
                due = start + i * period
                if i == 1:
                    rows.append(f'REQUEST,{i},{due},0,0,1500000,-1')
                    continue
                khz = 1500000 if i % 2 else 2800000
                rows.append(f'REQUEST,{i},{due},{due + 500},{due + 3000},{khz},0')
            rows.extend(('WINDOW,1500,6500,14000,5000,50,50,1',
                         'WINDOW,6500,11500,14000,5000,50,50,1',
                         'WINDOW,11500,16500,7500,5000,50,50,0'))
            (out / 'capture.csv').write_text('\n'.join(rows))
            result = periodic.analyze(out, 'alternate')
            self.assertEqual(result['delivery']['missed'], 1)
            high = result['by_target_khz'][2800000]
            self.assertEqual(high['observed_in_band'], 1)
            self.assertEqual(high['unobservable'], 24)
            self.assertEqual(high['valid_us'], 5)
            self.assertEqual(high['detection_after_return_us']['median'], 7.5)

    def test_incomplete_acquisition_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'capture.csv'
            path.write_text('META,1000,100001000,5,2000\n')
            with self.assertRaisesRegex(ValueError, 'incomplete'):
                periodic.read_records(path, 'alternate')


if __name__ == '__main__':
    unittest.main()

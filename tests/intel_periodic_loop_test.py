#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest
from xml.etree import ElementTree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import analyze_intel_periodic_loop as loop
from experiment_intel_periodic import DURATION_NS, HIGH, LOW, read_records


class LoopObserverTest(unittest.TestCase):
    def test_loop_trace_stores_ns_and_ticks(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'capture.csv'
            path.write_text(f'META,1000,{1000 + DURATION_NS},0,25\nLOOP,1010,1700,1500\n')
            _, width, period, requests, samples = read_records(path, 'fixed-mid', 'loop')
            self.assertEqual((width, period, requests, samples), (0, 25, [], [(1010, 1700, 1500)]))
            with self.assertRaisesRegex(ValueError, 'invalid acquisition'):
                read_records(path, 'fixed-mid')

    def test_model_uses_fixed_overhead(self):
        offset, coefficient = loop.fit(LOW, HIGH, 50 + 3e9 / LOW, 50 + 3e9 / HIGH)
        self.assertAlmostEqual(offset, 50)
        self.assertAlmostEqual(loop.estimate(50 + 3e9 / 2_200_000, offset, coefficient), 2_200_000)
        with self.assertRaises(ValueError):
            loop.fit(LOW, HIGH, 100, 100)

    def test_short_positive_tsc_is_not_rejected_by_an_upper_frequency_limit(self):
        model = {'offset_ticks': 50, 'coefficient_ticks_khz': 3e9, 'max_span_ns': 3000}
        samples = [(11_000, 11_900, 1000), (12_000, 12_600, 50), (13_000, 13_600, 0),
                   (14_000, 14_900, 4050), (15_000, 18_100, 1000)]
        observations = loop.estimates(samples, model)
        self.assertEqual([row[-1] for row in observations],
                         ['usable', 'unmappable', 'invalid_sample', 'outside_calibration', 'invalid_sample'])
        self.assertGreater(observations[0][3], loop.HIGH_BAND_LIMIT_KHZ)
        self.assertIsNone(observations[1][3])

        requests = [(0, 10_000, 10_000, 11_000, HIGH, 0)]
        records, _ = loop.track(35_000, 25, requests, observations)
        self.assertEqual(records[0][2], 'observed_outside')
        self.assertEqual(records[0][4:6], (1, 0))
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'trace.svg'
            loop.plot_trace(path, requests, observations, 0, 25)
            plot = path.read_text(encoding='utf-8')
            self.assertIn('stroke="#705d9a"', plot)

    def test_overlap_and_existing_target(self):
        rows = [(0, 10_000, 11_000, 12_000, HIGH, 0),
                (1, 35_000, 35_000, 36_000, LOW, 0),
                (2, 60_000, 0, 0, HIGH, -1),
                (3, 85_000, 85_000, 86_000, LOW, 0)]
        samples = [(10_000, 10_750, 0, LOW, 'usable'),
                   (12_000, 13_000, 0, HIGH, 'usable'),
                   (34_900, 35_100, 0, LOW, 'usable'),
                   (82_000, 83_000, 0, LOW, 'usable'),
                   (86_000, 87_000, 0, LOW, 'usable')]
        results, delivery = loop.track(100_000, 25, rows, samples)
        self.assertEqual([row[2] for row in results],
                         ['switch_observed', 'reached_start_uncertain', 'missed', 'already_in_band'])
        self.assertEqual(results[0][4:6], (1, 1))  # Crossing sample is excluded.
        self.assertEqual(results[0][-1], 1)
        self.assertEqual(results[1][4:6], (1, 1))  # A missed request did not close the interval.
        self.assertEqual(delivery['finished_by_next_slot'], 3)
        with TemporaryDirectory() as directory:
            path = Path(directory)
            loop.plot_comparison(path / 'comparison.svg', {(25, HIGH): Counter({'switch_observed': 1})})
            loop.plot_trace(path / 'trace.svg', rows, samples, 0, 25)
            for name in ('comparison.svg', 'trace.svg'):
                self.assertEqual(ElementTree.parse(path / name).getroot().tag.split('}')[-1], 'svg')


if __name__ == '__main__':
    unittest.main()

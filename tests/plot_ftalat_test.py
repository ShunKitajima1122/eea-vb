#!/usr/bin/env python3
"""Regression checks for histogram filter selection and long-delay retention."""
import importlib.util
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("plot_ftalat", Path(__file__).resolve().parents[1] / "plot_ftalat.py")
plot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plot)


class PlotInputTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "converted.csv"
        self.path.write_text(
            "trial,long_us,timestamp_us,short_us,raw_valid,author_filter,paper_next_filter\n"
            "0,487311,0,487304,1,1,1\n"
            "1,24,10,21,1,0,1\n"
            "2,0,10,0,0,0,0\n"
            "3,25,20,22,1,1,0\n"
            "4,26,30,23,1,0,1\n", encoding="utf-8")

    def test_filters_keep_long_delays_and_apply_existing_flags(self):
        for name, expected in (
            ("raw_valid", [487304, 21, 22, 23]),
            ("author_shift_minus_1", [487304, 22]),
            ("paper_invalid_and_next", [487304, 21, 23]),
        ):
            with self.subTest(filter=name):
                self.assertEqual(plot.read_samples(self.path, name, "short_us"), (expected, 5))

    def test_long_metric(self):
        self.assertEqual(plot.read_samples(self.path, "author_shift_minus_1", "long_us")[0], [487311, 25])

    def test_invalid_selected_row_fails(self):
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write("5,1,40,nan,1,1,1\n")
        with self.assertRaises(ValueError):
            plot.read_samples(self.path, "raw_valid", "short_us")

    def test_all_invalid_fails(self):
        self.path.write_text("trial,short_us,raw_valid,author_filter\n0,0,0,0\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            plot.read_samples(self.path, "author_shift_minus_1", "short_us")


if __name__ == "__main__":
    unittest.main()
